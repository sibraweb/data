# -*- coding: utf-8 -*-
"""CAMARCO / Indicador Vial — costo de una obra vial tipo, dic-01 = 100.

Hasta el 25/12/2026 se cargaba a mano desde un CSV y había quedado en agosto.
CAMARCO sube un PDF por mes; la biblioteca de medios de su WordPress lo lista
sin login, igual que las cargas sociales (ver camarco_cargas.py).

Cada PDF trae los últimos dos años y pico, con y sin gastos financieros. Los
tres meses más nuevos vienen con (*): son provisorios.

⚠ El certificado de camarco.org.ar no valida en esta máquina: `verify=False`,
misma decisión que en los demás scrapers de CAMARCO.
"""
from __future__ import annotations

import calendar
import io
import re

import pdfplumber
import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

API = "https://www.camarco.org.ar/wp-json/wp/v2/media"
HEADERS = {"User-Agent": "Mozilla/5.0"}
MESES = {m: i for i, m in enumerate(
    "ene feb mar abr may jun jul ago sep oct nov dic".split(), 1)}
MESES["set"] = 9

# «Ago-26(*) 397.833,8 3,4% 25,0% 402.281,3 3,6% 24,9%»
_NUM = r"(\d{1,3}(?:\.\d{3})*,\d+)"
_PCT = r"-?\d+(?:,\d+)?\s*%"
FILA = re.compile(rf"^\s*([A-Za-z]{{3}})[a-z]*\.?\s*[-–' ]\s*(\d{{2}})\s*(\(\*\)|\*)?\s*{_NUM}\s+"
                  rf"{_PCT}\s+{_PCT}\s+{_NUM}\s+{_PCT}\s+{_PCT}", re.M)


def _num(t: str) -> float:
    return float(t.replace(".", "").replace(",", "."))


def ultimo_pdf() -> str:
    r = requests.get(API, params={"search": "Evolucion Indicador Vial", "per_page": 20,
                                  "orderby": "date", "order": "desc"},
                     headers=HEADERS, verify=False, timeout=40)
    r.raise_for_status()
    for x in r.json():
        u = x.get("source_url", "")
        # el «2002-2025-Base-100» es el histórico, no el del mes
        if re.search(r"/Evolucion-Indicador-Vial-[A-Z][a-z]+-\d{2,4}(-\d+)?\.pdf$", u):
            return u
    raise RuntimeError("CAMARCO: no encontré el PDF mensual del indicador vial")


def leer(texto: str) -> list[dict]:
    """Las filas de la tabla, en el orden del PDF.

    ⚠ EL AÑO PUEDE VENIR MAL ESCRITO. La edición de noviembre 2026 dice «Oct-27»
    y «Nov-27» después de «Sep-26». La tabla es mensual y corrida: si el mes es
    el que sigue y solo el año no cierra, vale el que sigue, y se avisa. Que el
    último mes sea el de la edición se controla aparte, en `fetch`.
    """
    out, previo = [], None
    for mes, anio, prov, sin_gf, con_gf in FILA.findall(texto):
        m = MESES.get(mes.lower())
        if not m:
            continue
        a = 2000 + int(anio)
        if previo:
            sig = (previo[0] + previo[1] // 12, previo[1] % 12 + 1)
            if m == sig[1] and a != sig[0]:
                print(f"[camarco_vial] el PDF dice {mes}-{anio}; por el orden es {sig[1]:02d}/{sig[0]}")
                a = sig[0]
        previo = (a, m)
        out.append({"FECHA": f"{a}-{m:02d}-{calendar.monthrange(a, m)[1]:02d}",
                    "SIN_GF": _num(sin_gf), "CON_GF": _num(con_gf), "PROVISORIO": bool(prov)})
    return out


def _mes_de_edicion(texto: str) -> str | None:
    """«Edición N°302 correspondiente al mes de Noviembre de 2026» -> '2026-11'."""
    m = re.search(r"correspondiente\s*al\s*mes\s*de\s*([A-Za-z]+)\s*de\s*(\d{4})", texto)
    n = m and MESES.get(m.group(1).lower()[:3])
    return f"{m.group(2)}-{n:02d}" if n else None


def fetch(url: str | None = None) -> list[dict]:
    r = requests.get(url or ultimo_pdf(), headers=HEADERS, verify=False, timeout=60)
    r.raise_for_status()
    with pdfplumber.open(io.BytesIO(r.content)) as pdf:
        texto = "\n".join(p.extract_text() or "" for p in pdf.pages)
    filas = leer(texto)
    # ⚠ un mes que falta en el medio es una fila que no se pudo leer
    meses = [int(f["FECHA"][:4]) * 12 + int(f["FECHA"][5:7]) for f in filas]
    if len(filas) < 12 or meses != list(range(meses[0], meses[0] + len(meses))):
        raise RuntimeError(f"CAMARCO vial: el PDF se leyó incompleto ({len(filas)} meses)")
    edicion = _mes_de_edicion(texto)
    if edicion != filas[-1]["FECHA"][:7]:
        raise RuntimeError(f"CAMARCO vial: la edición es {edicion} y la última fila {filas[-1]['FECHA'][:7]}")
    return filas


if __name__ == "__main__":
    for f in fetch()[-6:]:
        print(f)
