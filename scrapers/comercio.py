# -*- coding: utf-8 -*-
"""Empleados de comercio (CCT 130/75): escalas de las circulares de FAECYS.

Cada acuerdo sale como un PDF en faecys.org.ar, una página por categoría y un
renglón por mes: básico, sumas no remunerativas y total.

⚠ EL CONTROL ES DEL PROPIO PDF: básico + no remunerativos tiene que dar el total
del renglón. Si un renglón no cierra, no se guarda ninguno de esa circular.

⚠ SE GUARDAN DOS COLUMNAS POR CATEGORÍA: el básico y el total con las sumas no
remunerativas. Hace falta el total porque esas sumas pasan al básico de a
tramos: mirando solo el básico, ese traspaso parece un aumento.

⚠ UNA CIRCULAR NUEVA REEMPLAZA MESES DE LA ANTERIOR («reemplaza escala anterior
desde 10/2026»). Manda la más nueva. Los meses que todavía no rigen no se
devuelven: el próximo acuerdo los puede cambiar.
"""
from __future__ import annotations

import datetime as dt
import html
import io
import json
import re
from pathlib import Path

import pdfplumber
import requests

API = "https://www.faecys.org.ar/wp-json/wp/v2/posts"
HEADERS = {"User-Agent": "Mozilla/5.0"}
LEIDOS = Path(__file__).resolve().parent.parent / "datos" / "comercio_circulares_leidas.json"
DESDE = "2024-02-01"

CATEGORIAS = {"MAESTRANZA": "ABC", "ADMINISTRATIVO": "ABCDEF", "CAJEROS": "ABC", "PERSONAL AUXILIAR": "ABC",
              "AUXILIAR ESPECIALIZADO": "AB", "VENDEDORES": "ABCD"}
COLUMNAS = [f"{c.replace(' ', '_')}_{l}" for c, ls in CATEGORIAS.items() for l in ls]
HEADERS_SERIE = [x for c in COLUMNAS for x in (c, f"{c}_TOTAL")]
_ALIAS = {"CAJERO": "CAJEROS", "VENDEDOR": "VENDEDORES", "AUXILIAR": "PERSONAL AUXILIAR", "AUX. ESPECIALIZADO": "AUXILIAR ESPECIALIZADO"}

MESES = {m: i for i, m in enumerate("ene feb mar abr may jun jul ago sep oct nov dic".split(), 1)}
_MES = r"([A-ZÁÉÍÓÚ]+)\.?"
FILA = re.compile(rf"^{_MES}(?:\s*(?:\sA\s|-)\s*{_MES})?\s*/\s*(\d{{4}})\s+([\d.,\s]+)$", re.M)


def _num(t: str) -> int:
    return round(float(t.replace(".", "").replace(",", ".")))


def _categoria(texto: str) -> str | None:
    lineas = [l.strip().upper() for l in texto.splitlines()]
    for i, l in enumerate(lineas[:-1]):
        nombre = _ALIAS.get(l, l)
        if nombre in CATEGORIAS and lineas[i + 1] in CATEGORIAS[nombre]:
            return f"{nombre.replace(' ', '_')}_{lineas[i + 1]}"
        m = re.fullmatch(r"(.+?)\s+[\"“]?([A-F])[\"”]?", l)
        if m:
            nombre = _ALIAS.get(m.group(1), m.group(1))
            if nombre in CATEGORIAS and m.group(2) in CATEGORIAS[nombre]:
                return f"{nombre.replace(' ', '_')}_{m.group(2)}"
    return None


def leer_pdf(contenido: bytes) -> dict[str, dict]:
    """{'2026-10-01': {'MAESTRANZA_A': 1208674, 'MAESTRANZA_A_TOTAL': 1353674, ...}}"""
    meses: dict[str, dict] = {}
    vistas = set()
    with pdfplumber.open(io.BytesIO(contenido)) as pdf:
        for pag in pdf.pages:
            t = pag.extract_text() or ""
            if "REMUNERACIONES PARA EMPLEADOS DE COMERCIO" not in t:
                continue
            cat = _categoria(t)
            if not cat or cat in vistas:
                continue
            filas = 0
            for m1, m2, anio, nums in FILA.findall(t):
                a, b = MESES.get(m1[:3].lower()), MESES.get((m2 or m1)[:3].lower())
                v = [_num(x) for x in nums.split()]
                if not a or not b or len(v) < 3:
                    continue
                if abs(sum(v[:-1]) - v[-1]) > 3:      # cada columna viene redondeada
                    raise RuntimeError(f"comercio: {cat} {m1}/{anio} no cierra: {v}")
                for mes in range(a, b + 1):
                    meses.setdefault(f"{anio}-{mes:02d}-01", {}).update({cat: v[0], f"{cat}_TOTAL": v[-1]})
                filas += 1
            if filas:
                vistas.add(cat)
            if len(vistas) == len(COLUMNAS):
                break
    if not vistas:
        return {}                     # el acta sola, sin las escalas
    faltan = set(COLUMNAS) - vistas
    if faltan:
        raise RuntimeError(f"comercio: faltan categorías en la circular: {', '.join(sorted(faltan))}")
    # «SEPT.-NOV./2026» no se leía y el mes faltaba sin avisar.
    n = sorted(int(f[:4]) * 12 + int(f[5:7]) for f in meses)
    if n != list(range(n[0], n[0] + len(n))):
        raise RuntimeError(f"comercio: a la circular le faltan meses en el medio ({', '.join(sorted(meses))})")
    return meses


def _circulares() -> list[tuple[str, str]]:
    """[(fecha, url)] de las circulares de la rama general, de vieja a nueva.

    ⚠ No alcanza con buscar «escalas»: la de julio 2026 se titula «Circular
    Acuerdo Julio 2026» y las trae adentro."""
    out = set()
    for palabra in ("escalas", "acuerdo"):
        r = requests.get(API, params={"search": palabra, "per_page": 60, "after": f"{DESDE}T00:00:00",
                                      "_fields": "date,title,content"}, headers=HEADERS, timeout=40)
        r.raise_for_status()
        for x in json.loads(r.content.decode("utf-8-sig")):
            titulo = html.unescape(x["title"]["rendered"])
            for u in re.findall(r"https?://[^\"'\s&]+?\.pdf", html.unescape(x["content"]["rendered"]))[-1:]:
                if not re.search(r"(?i)cereal|tur[ií]s|call|contacto|homologaci", titulo + u):
                    out.add((x["date"][:10], u.split("file=")[-1]))
    return sorted(out)


def fetch(releer: bool = False) -> list[dict]:
    """Un renglón por mes ya vigente. Cada circular se baja y se lee una sola vez."""
    leidos = {}
    if LEIDOS.exists() and not releer:
        leidos = json.loads(LEIDOS.read_text(encoding="utf-8"))
    meses: dict[str, dict] = {}
    nuevos = 0
    for fecha, url in _circulares():
        if url not in leidos:
            r = requests.get(url, headers=HEADERS, timeout=60)
            r.raise_for_status()
            try:
                leidos[url] = leer_pdf(r.content)
            except RuntimeError as e:
                print(f"[comercio] {fecha} {url.rsplit('/', 1)[-1]}: {e}")
                leidos[url] = {}
            nuevos += 1
        meses.update(leidos[url])
    if nuevos:
        LEIDOS.parent.mkdir(exist_ok=True)
        LEIDOS.write_text(json.dumps(leidos, ensure_ascii=False), encoding="utf-8")
    hoy = dt.date.today().isoformat()
    return [{"FECHA": f, **meses[f]} for f in sorted(meses) if f <= hoy]
