# -*- coding: utf-8 -*-
"""Job `dpo_correo`: la planilla de DPO que llega o se reenvía a web.sibra@gmail.com
entra sola a la serie (Juan, 24/12/2026: «o envío a web.sibra; nos mandan al
email»).

    py api/dpo_correo.py                 # lee la casilla y carga
    py api/dpo_correo.py --simulado      # lee la casilla, dice qué cargaría, no escribe nada
    py api/dpo_correo.py --dias=120      # ventana de búsqueda (por defecto 60 días)
    py api/dpo_correo.py --prueba=archivo.xls [--simulado]
                                         # sin Gmail: hace de cuenta que llegó ese
                                         # adjunto dos veces (para probar la carga
                                         # y que no se duplique)

Gmail: el mismo token que Obra usa para los mails de proveedores
(C:\\SIBRA\\google\\token.pickle, app de web.sibra, scope gmail.modify; lo
renueva `sibra-obra-repo/api/reauth_google.py`). Si falta o no tiene Gmail, el
job lo dice y no hace nada.

Qué toma: todo adjunto .xls de los últimos N días (no importa quién lo mande:
DPO directo o reenviado por cualquiera de la oficina). Se reconoce por adentro
—la hoja «Precios de Items»—, no por el nombre ni el asunto. Un .xls que no es
de DPO se anota como visto y no se vuelve a bajar.

⚠ Por correo entran SOLO LOS MESES NUEVOS. Lo que la planilla corrige hacia
atrás queda retenido y se avisa: a la casilla le puede escribir cualquiera, y un
precio viejo cambiado mueve redeterminaciones firmadas. Eso se carga desde la
ventana del Buscador, mirándolo. Tampoco entra un código que cambió de trabajo.

⚠ Leído o no leído no dice nada (la regla de los mails de proveedores, Juan
10/11/2026): manda el registro propio (`correo_vistos.json` al lado de las
planillas). No se marca ni se mueve nada en Gmail.
"""
from __future__ import annotations

import base64
import datetime as dt
import json
import os
import pickle
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

BASE = Path(__file__).parent
sys.path.insert(0, str(BASE))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(BASE.parent / ".env")

import dpo_planillas  # noqa: E402

GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.modify"
EXTENSIONES = (".xls",)


def _token_path() -> Path:
    return Path(os.environ.get("SIBRA_GOOGLE_TOKEN", str(
        Path(os.environ.get("SIBRA_RUNTIME", r"C:\SIBRA")) / "google" / "token.pickle")))


def gmail():
    """El servicio de Gmail de web.sibra, o RuntimeError con lo que falta autorizar."""
    from google.auth.transport.requests import Request
    from googleapiclient.discovery import build

    p = _token_path()
    if not p.exists():
        raise RuntimeError(f"no está el token de Google ({p}): correr "
                           "sibra-obra-repo/api/reauth_google.py con web.sibra@gmail.com")
    with open(p, "rb") as f:
        creds = pickle.load(f)
    if creds.scopes and GMAIL_SCOPE not in creds.scopes:
        raise RuntimeError("el token de Google no tiene permiso de Gmail: correr "
                           "sibra-obra-repo/api/reauth_google.py con web.sibra@gmail.com")
    if not creds.valid:
        if not (creds.expired and creds.refresh_token):
            raise RuntimeError("el token de Google venció: correr sibra-obra-repo/api/reauth_google.py")
        # Se refresca en memoria y no se reescribe el archivo: lo comparten Obra,
        # Índices y el ERP, y cada uno lo refresca solo.
        creds.refresh(Request())
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def _vistos_path() -> Path:
    return dpo_planillas.CARPETA / "correo_vistos.json"


def _vistos() -> dict:
    try:
        return json.loads(_vistos_path().read_text(encoding="utf-8"))
    except Exception:
        return {}


def _guardar_vistos(v: dict) -> None:
    dpo_planillas.CARPETA.mkdir(parents=True, exist_ok=True)
    tmp = _vistos_path().with_suffix(".tmp")
    tmp.write_text(json.dumps(v, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(_vistos_path())


def adjuntos_de_la_casilla(svc, dias: int, vistos: dict):
    """(msg_id, clave, nombre, fecha 'AAAA-MM-DD', remitente, bytes) de cada .xls
    nuevo. La clave es msg_id/nombre: lo que ya se vio no se vuelve a bajar."""
    q = f"has:attachment filename:xls newer_than:{dias}d"
    token = None
    while True:
        resp = svc.users().messages().list(userId="me", q=q, maxResults=100,
                                           pageToken=token).execute()
        for m in resp.get("messages", []):
            msg = svc.users().messages().get(userId="me", id=m["id"], format="full").execute()
            hdr = {h["name"].lower(): h["value"] for h in msg.get("payload", {}).get("headers", [])}
            fecha = dt.datetime.fromtimestamp(int(msg.get("internalDate", 0)) / 1000).date().isoformat()

            def _partes(ps):
                for p in ps or []:
                    yield p
                    yield from _partes(p.get("parts"))

            for p in _partes(msg.get("payload", {}).get("parts")):
                nombre = p.get("filename") or ""
                att = (p.get("body") or {}).get("attachmentId")
                if not att or not nombre.lower().endswith(EXTENSIONES):
                    continue
                clave = f"{m['id']}/{nombre}"
                if clave in vistos:
                    continue
                data = svc.users().messages().attachments().get(
                    userId="me", messageId=m["id"], id=att).execute()["data"]
                yield m["id"], clave, nombre, fecha, hdr.get("from", ""), base64.urlsafe_b64decode(data)
        token = resp.get("nextPageToken")
        if not token:
            break


def _prueba(archivo: Path):
    """Sin Gmail: el mismo adjunto en dos correos distintos (DPO lo manda y
    alguien lo reenvía)."""
    contenido = archivo.read_bytes()
    hoy = dt.date.today().isoformat()
    for i in (1, 2):
        yield f"prueba-{i}", f"prueba-{i}/{archivo.name}", archivo.name, hoy, "prueba", contenido


def main() -> int:
    args = sys.argv[1:]
    simulado = "--simulado" in args
    dias = int(next((a.split("=", 1)[1] for a in args if a.startswith("--dias=")), "60"))
    prueba = next((a.split("=", 1)[1] for a in args if a.startswith("--prueba=")), None)

    vistos = {} if prueba else _vistos()
    if prueba:
        origen = _prueba(Path(prueba))
    else:
        try:
            origen = adjuntos_de_la_casilla(gmail(), dias, vistos)
        except RuntimeError as e:
            print(f"⚠ FALTA AUTORIZAR: {e}")
            return 1

    vistos_en_corrida: dict[str, str] = {}   # sha → clave: el mismo archivo dos veces en esta corrida
    hubo, errores = 0, 0
    for msg_id, clave, nombre, fecha, remitente, contenido in origen:
        h = dpo_planillas.sha(contenido)
        if h in vistos_en_corrida:
            print(f"· {nombre} ({remitente}, {fecha}): es el mismo archivo que {vistos_en_corrida[h]}: no se carga dos veces")
            vistos[clave] = {"estado": "repetida", "sha": h}
            continue
        vistos_en_corrida[h] = clave
        r = dpo_planillas.procesar(contenido, nombre, origen="correo", foto=fecha,
                                   escribir=not simulado, solo_nuevos=True,
                                   extra={"msg_id": msg_id, "remitente": remitente})
        if r["estado"] == "error" and "Precios de Items" in r.get("mensaje", ""):
            # Un .xls cualquiera (una lista de precios, un presupuesto): no es de DPO.
            print(f"· {nombre} ({remitente}, {fecha}): no es la planilla de DPO")
            vistos[clave] = {"estado": "no_es_dpo"}
            continue
        hubo += 1
        errores += r["estado"] == "error"
        print(("⚠ " if r["estado"] == "error" else "✓ ") + dpo_planillas.texto(r)
              + f" · {remitente}, {fecha}")
        # Un error de base o de orden de fotos se reintenta mañana: no se anota como visto.
        if r["estado"] != "error" or "base" not in r.get("mensaje", ""):
            vistos[clave] = {"estado": r["estado"], "sha": h}
    if not simulado and not prueba:
        _guardar_vistos(vistos)
    if not hubo:
        print(f"No llegó ninguna planilla de DPO nueva en los últimos {dias} días.")
    return 1 if errores else 0


if __name__ == "__main__":
    raise SystemExit(main())
