import os
import json
import time
import base64
from datetime import datetime, timezone, timedelta
import requests

OWNER = "JSegovia-Traiding-Bot"
REPOS = [
    {"repo": "B08-PULLBACK-15M",  "nombre": "BOT 08 V1 (15m)",    "cap_ini": 60.00},
    {"repo": "B08-WEEKEND-15M",   "nombre": "BOT 08 WKND (15m)",  "cap_ini": 60.00},
    {"repo": "B07-CAJA-15M",      "nombre": "BOT 07 CAJA (15m)",  "cap_ini": 60.00},
    {"repo": "B01-ABSORSION-15M", "nombre": "BOT 01 SMC (15m)",   "cap_ini": 59.74},
    {"repo": "B09-LONG-4H",       "nombre": "BOT 09 LONG (4H)",   "cap_ini": 60.00},
    {"repo": "B09-DONCHIAN-4HV2", "nombre": "BOT 09 V2 L+S (4H)", "cap_ini": 60.00},
    {"repo": "B10-SWEEP-4H",      "nombre": "BOT 10 SWEEP (4H)",  "cap_ini": 60.00},
]

PROTO = "https" + ":" + "//"
INICIO_FORWARD = datetime(2026, 12, 15, tzinfo=timezone.utc)
FIN_FORWARD = datetime(2027, 3, 15, tzinfo=timezone.utc)
UMBRAL_TRADES = 15


def leer_estado_repo(repo_name, token):
    host_api = "api" + "." + "github.com"
    url = PROTO + "/".join([host_api, "repos", OWNER, repo_name, "contents", "estado_bot.json"])
    headers = {
        "Authorization": "Bearer " + token,
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28"
    }
    try:
        r = requests.get(url, headers=headers, timeout=20)
        if r.status_code != 200:
            return None, f"HTTP_{r.status_code}"
        data = r.json()
        contenido_b64 = data.get("content", "")
        raw = base64.b64decode(contenido_b64).decode("utf-8")
        return json.loads(raw), "OK"
    except Exception as e:
        return None, str(e)


def calcular_metricas_bot(st, cap_ini):
    balance = float(st.get("balance", cap_ini))
    pnl_neto = round(balance - cap_ini, 2)
    ret_pct = round((pnl_neto / cap_ini) * 100.0, 2) if cap_ini > 0 else 0.0

    historial = st.get("historial", [])
    if not isinstance(historial, list):
        historial = []

    n_trades = len(historial)
    ganancias = 0.0
    perdidas = 0.0
    ganadores = 0

    for t in historial:
        pyg = float(t.get("PyG", 0.0))
        if pyg > 0:
            ganancias += pyg
            ganadores += 1
        elif pyg < 0:
            perdidas += abs(pyg)

    win_rate = round((ganadores / n_trades) * 100.0, 1) if n_trades > 0 else 0.0
    if perdidas > 0:
        pf = round(ganancias / perdidas, 2)
    elif ganancias > 0:
        pf = 99.99
    else:
        pf = 0.00

    posiciones = st.get("posiciones", {})
    if not isinstance(posiciones, dict):
        posiciones = {}

    ultimas_velas = st.get("ultimas_velas", {})
    max_ms = 0
    if isinstance(ultimas_velas, dict) and ultimas_velas:
        for v in ultimas_velas.values():
            try:
                val = int(v)
                if val > max_ms:
                    max_ms = val
            except Exception:
                pass

    return {
        "balance": balance,
        "pnl_neto": pnl_neto,
        "ret_pct": ret_pct,
        "n_trades": n_trades,
        "win_rate": win_rate,
        "pf": pf,
        "posiciones": posiciones,
        "max_ms": max_ms
    }


def enviar_telegram(msg):
    tk = os.getenv("TELEGRAM_TOKEN", "").strip()
    cid = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not tk or not cid:
        print("Faltan credenciales de Telegram.")
        return
    url = PROTO + "/".join(["api.telegram.org", "bot" + tk, "sendMessage"])
    for intento in range(3):
        try:
            r = requests.post(url, json={"chat_id": cid, "text": msg, "parse_mode": "HTML"}, timeout=20)
            print("Telegram HTTP:", r.status_code)
            if r.status_code != 200:
                print("Detalle Telegram:", r.text)
            break
        except Exception as e:
            print(f"Error enviando Telegram (intento {intento + 1}):", e)
            time.sleep(2)


def ejecutar_auditoria():
    gh_token = os.getenv("GH_PAT_READ", "").strip()
    if not gh_token:
        print("ERROR CRITICO: Falta GH_PAT_READ.")
        return

    ahora_utc = datetime.now(timezone.utc)
    ahora_vet = ahora_utc - timedelta(hours=4)
    dias_transcurridos = max(0, (ahora_utc - INICIO_FORWARD).days)
    dias_restantes = max(0, (FIN_FORWARD - ahora_utc).days)
    en_hito_2 = dias_transcurridos > 45

    cap_total_ini = 0.0
    bal_total_act = 0.0
    trades_totales = 0
    activos_abiertos = {}
    lineas_bots = []
    alertas = []
    resumen_json = {
        "fecha_vet": ahora_vet.strftime("%Y-%m-%d %H:%M"),
        "dia_forward": dias_transcurridos,
        "motores": {}
    }

    for item in REPOS:
        repo = item["repo"]
        nombre = item["nombre"]
        cap_ini = item["cap_ini"]
        cap_total_ini += cap_ini

        st, estado_http = leer_estado_repo(repo, gh_token)
        if st is None:
            bal_total_act += cap_ini
            lineas_bots.append(f"- <b>{nombre}</b>: ERROR LECTURA (<code>{estado_http}</code>)")
            alertas.append(f"Fallo lectura API en <code>{repo}</code> ({estado_http})")
            continue

        m = calcular_metricas_bot(st, cap_ini)
        bal_total_act += m["balance"]
        trades_totales += m["n_trades"]

        estado_vela = "OK"
        if m["max_ms"] > 0:
            dt_vela = datetime.fromtimestamp(m["max_ms"] / 1000.0, tz=timezone.utc)
            horas_sin_vela = (ahora_utc - dt_vela).total_seconds() / 3600.0
            if horas_sin_vela > 26.0:
                estado_vela = f"ATRASO {int(horas_sin_vela)}h"
                alertas.append(f"<code>{nombre}</code> sin vela nueva hace {int(horas_sin_vela)}h")
        else:
            estado_vela = "SIN_VELAS"

        marca_pf = ""
        if m["n_trades"] >= UMBRAL_TRADES:
            if not en_hito_2 and m["pf"] < 0.85:
                marca_pf = " [ALERTA H1]"
                alertas.append(f"<code>{nombre}</code> PF={m['pf']:.2f} &lt; 0.85 con {m['n_trades']} trades")
            elif en_hito_2 and m["pf"] < 1.00:
                marca_pf = " [RETIRO H2]"
                alertas.append(f"<code>{nombre}</code> PF={m['pf']:.2f} &lt; 1.00 en Hito 2")
            elif m["pf"] >= 1.10:
                marca_pf = " [APROBADO]"

        n_pos = len(m["posiciones"])
        for sym, info_p in m["posiciones"].items():
            lado = info_p.get("dir", "?") if isinstance(info_p, dict) else "?"
            activos_abiertos.setdefault(sym, []).append(f"{nombre} ({lado})")

        lineas_bots.append(
            f"- <b>{nombre}</b>: <code>${m['balance']:.2f}</code> (<code>{m['pnl_neto']:+.2f}</code>) | "
            f"Tr: <code>{m['n_trades']}/{UMBRAL_TRADES}</code> | PF: <code>{m['pf']:.2f}</code>{marca_pf} | "
            f"Pos: <code>{n_pos}</code> | <code>{estado_vela}</code>"
        )
        resumen_json["motores"][repo] = m

    for sym, lista_motores in activos_abiertos.items():
        if len(lista_motores) >= 2:
            detalle = ", ".join(lista_motores)
            alertas.append(f"SOLAPAMIENTO en <b>{sym}</b>: {detalle}")

    pnl_lab = round(bal_total_act - cap_total_ini, 2)
    ret_lab = round((pnl_lab / cap_total_ini) * 100.0, 2) if cap_total_ini > 0 else 0.0
    hito_texto = "HITO 1 (Dia 45)" if not en_hito_2 else "HITO 2 (Dia 90)"

    encabezado = (
        f"<b>REPORTE SUPERVISOR LAB V2.2</b>\n"
        f"Fecha VET: <code>{ahora_vet.strftime('%Y-%m-%d %H:%M')}</code>\n"
        f"Forward: <b>Dia {dias_transcurridos}/90</b> (Faltan <code>{dias_restantes}d</code> | {hito_texto})\n"
        f"----------------------------------------\n"
        f"<b>Balance Lab:</b> <code>${bal_total_act:.2f}</code> / <code>${cap_total_ini:.2f}</code>\n"
        f"<b>PnL Consolidado:</b> <code>${pnl_lab:+.2f}</code> (<code>{ret_lab:+.2f}%</code>)\n"
        f"<b>Trades Totales:</b> <code>{trades_totales}</code> | <b>Posiciones Abiertas:</b> <code>{sum(len(v) for v in activos_abiertos.values())}</code>\n"
        f"----------------------------------------\n"
        f"<b>DETALLE POR MOTOR:</b>\n" + "\n".join(lineas_bots)
    )

    if alertas:
        bloque_alertas = "\n----------------------------------------\n<b>ALERTAS ACTIVAS:</b>\n" + "\n".join([f"- {a}" for a in alertas])
    else:
        bloque_alertas = "\n----------------------------------------\n<b>ESTADO:</b> Sin alertas criticas ni solapamientos."

    mensaje_final = encabezado + bloque_alertas

    with open("reporte_supervisor.json", "w") as f:
        json.dump(resumen_json, f, indent=2)

    print(mensaje_final)
    enviar_telegram(mensaje_final)


if __name__ == "__main__":
    ejecutar_auditoria()
