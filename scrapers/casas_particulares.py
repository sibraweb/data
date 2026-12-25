# -*- coding: utf-8 -*-
"""Personal de casas particulares: mínimos por hora y por mes, por categoría.

Los fija la Comisión Nacional de Trabajo en Casas Particulares en los anexos de
sus resoluciones. El Boletín Oficial no los publica en una dirección fija, así
que se leen de jorgevega.com.ar, que cuelga esos mismos PDF.

⚠ EL CONTROL: en todas las escalas «caseros», «cuidado de personas con retiro» y
«tareas generales sin retiro» valen lo mismo. Si no coinciden, se leyó mal y ese
mes no se guarda.

⚠ PUEDEN SALIR CON ERRORES Y CORREGIRSE: la Resolución 7/2026 rectificó
noviembre y diciembre de la 6/2026. Por eso el guardado corrige lo que difiere
dejando constancia.
"""
from __future__ import annotations

import datetime as dt
import io
import json
import re
from pathlib import Path
from urllib.parse import urljoin

import pdfplumber
import requests
from bs4 import BeautifulSoup

URL = "https://jorgevega.com.ar/laboral/2437-servicio-domestico-escalas-2026-agosto-diciembre.html"
HEADERS = {"User-Agent": "Mozilla/5.0"}
LEIDOS = Path(__file__).resolve().parent.parent / "datos" / "casas_particulares_leidos.json"

# columna -> (hora con retiro, hora sin, mes con, mes sin)
CATEGORIAS = ["SUPERVISOR", "ESPECIFICAS", "CASEROS", "CUIDADO", "GENERALES"]
CAMPOS = ["HORA_CON", "HORA_SIN", "MES_CON", "MES_SIN"]
COLUMNAS = [f"{c}_{k}" for c in CATEGORIAS for k in CAMPOS if c != "CASEROS" or k.endswith("SIN")]
MESES = {m: i for i, m in enumerate("ene feb mar abr may jun jul ago sep oct nov dic".split(), 1)}


def _fila(fecha: str, v: list[float]) -> dict:
    """`v`: 18 números, categoría por categoría en el orden de COLUMNAS."""
    f = dict(zip(COLUMNAS, v))
    for k in ("HORA", "MES"):
        if not f[f"CASEROS_{k}_SIN"] == f[f"CUIDADO_{k}_CON"] == f[f"GENERALES_{k}_SIN"]:
            raise ValueError(f"casas particulares {fecha}: las categorías iguales no coinciden")
    return {"FECHA": fecha, **f}


# Lo que no se puede leer solo. Las tablas de 2024 y enero 2025 están en la
# página como texto redondeado a pesos (mes con, mes sin, hora con, hora sin);
# nov-25 a ene-26 (Resolución 3/2025) son anexos escaneados, transcriptos el 25/12/2026.
_ESCANEADOS = {
    "2025-11-01": [3734.78, 4090.52, 465904.33, 518965.42, 3535.82, 3876.43, 432851.44, 481837.15, 3340.11, 422316.42,
                   3340.11, 3734.78, 422316.42, 470627.41, 3095.73, 3340.11, 379784.94, 422316.42],
    "2025-12-01": [3783.33, 4143.70, 471961.09, 525711.97, 3581.79, 3926.82, 438478.51, 488101.03, 3383.53, 427806.54,
                   3383.53, 3783.33, 427806.54, 476745.56, 3135.98, 3383.53, 384722.14, 427806.54],
    "2026-01-01": [3895.56, 4254.05, 485961.09, 539711.97, 3696.15, 4039.45, 452478.51, 502101.03, 3494.25, 441806.54,
                   3494.25, 3894.43, 441806.54, 490745.56, 3250.10, 3494.25, 398722.14, 441806.54],
}


def leer_pdf(contenido: bytes) -> dict | None:
    """El mes de un anexo, o None si no es una escala mensual legible."""
    with pdfplumber.open(io.BytesIO(contenido)) as pdf:
        t = pdf.pages[0].extract_text() or ""
    m = re.search(r"\b(ene|feb|mar|abr|may|jun|jul|ago|sep|oct|nov|dic)-(\d\d)\b", t)
    # Los de abr-jul 2026 parten el número: «$5 19.840,95» es 519.840,95.
    v = [float(re.sub(r"[.\s]", "", x).replace(",", ".")) for x in re.findall(r"\$\s*(\d(?: ?\d)?[\d.]*,\d\d)", t)][:18]
    if not m or len(v) < 18:
        return None
    return _fila(f"20{m.group(2)}-{MESES[m.group(1)]:02d}-01", v)


def _de_la_pagina(sopa: BeautifulSoup) -> list[dict]:
    """Las tablas de 2024 y enero 2025, que están como texto en la página."""
    for x in sopa(["script", "style"]):
        x.decompose()
    t = re.sub(r"\s*\n\s*", "\n", sopa.get_text("\n", strip=True))
    t = t[:t.find("Tareas por Categoría")]
    marca = re.compile(r"^(Ene|Feb|Mar|Abr|May|Jun|Jul|Ago|Sep|Oct|Nov|Dic)[a-z]*[ /](20\d\d)(?: \(.*)?$", re.M)
    cortes = list(marca.finditer(t))
    out = []
    for i, m in enumerate(cortes):
        tramo = t[m.end():cortes[i + 1].start() if i + 1 < len(cortes) else len(t)]
        n = [float(x.replace(".", "")) for x in re.findall(r"^(\d[\d.]*)$|^(\d[\d.]*) \(\*\)$", tramo, re.M) for x in x if x]
        if len(n) != 18:
            continue
        v, j = [], 0
        for c in CATEGORIAS:
            k = 2 if c == "CASEROS" else 4
            q = n[j:j + k]
            v += [q[1], q[0]] if k == 2 else [q[2], q[3], q[0], q[1]]
            j += k
        try:
            out.append(_fila(f"{m.group(2)}-{MESES[m.group(1).lower()]:02d}-01", v))
        except ValueError as e:
            print(f"[casas_particulares] {e}")
    return out


def fetch(releer: bool = False) -> list[dict]:
    """Un renglón por mes con escala ya vigente. Cada anexo se baja una sola vez."""
    r = requests.get(URL, headers=HEADERS, timeout=40)
    r.raise_for_status()
    sopa = BeautifulSoup(r.content, "html.parser")
    urls = list(dict.fromkeys(urljoin(URL, a["href"]) for a in sopa.find_all("a", href=True)
                              if re.search(r"/pdfs/domesticas/.+\.pdf$", a["href"])))
    leidos = {}
    if LEIDOS.exists() and not releer:
        leidos = json.loads(LEIDOS.read_text(encoding="utf-8"))
    nuevos = 0
    for u in urls:
        if u in leidos:
            continue
        p = requests.get(u, headers=HEADERS, timeout=40)
        p.raise_for_status()
        try:
            leidos[u] = leer_pdf(p.content)
        except ValueError as e:
            print(f"[casas_particulares] {u.rsplit('/', 2)[-2:]}: {e}")
            leidos[u] = None
        nuevos += 1
    if nuevos:
        LEIDOS.parent.mkdir(exist_ok=True)
        LEIDOS.write_text(json.dumps(leidos, ensure_ascii=False), encoding="utf-8")
    meses = {f["FECHA"]: f for f in _de_la_pagina(sopa)}
    meses.update({k: _fila(k, v) for k, v in _ESCANEADOS.items()})
    meses.update({f["FECHA"]: f for f in leidos.values() if f})
    hoy = dt.date.today().isoformat()
    return [meses[k] for k in sorted(meses) if k <= hoy]
