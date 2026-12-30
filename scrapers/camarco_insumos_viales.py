# -*- coding: utf-8 -*-
"""CAMARCO: «Listado de precios básicos y mensuales para el cálculo del Indicador» (vial).

Es el PDF mensual «Evolucion-Precios-Insumos-Vial-<Mes>-<año>». Cada edición
repite los meses anteriores (la de septiembre de 2020 arranca en enero de 2012),
así que la serie se empalma sola: para cada mes vale la EDICIÓN MÁS NUEVA que lo
trae, que es la que ya pasó de provisorio (*) a definitivo.

Se lee por posición (cada número va a la columna del mes que tiene más cerca) y
no por orden: si a una fila le falta un mes, contar números la correría.

⚠ SOLO USO INTERNO. El 26/09/2026 Juan decidió que de CAMARCO se publica
únicamente el Indicador Vial, y el PDF prohíbe reproducirlo sin autorización.
Este repositorio es la página pública: los datos leídos nunca van acá.
"""
from __future__ import annotations

import calendar
import io
import json
import re
import unicodedata
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import red

API = "https://www.camarco.org.ar/wp-json/wp/v2/media"
MARCA = Path(__file__).resolve().parent.parent / "datos" / "camarco_insumos_viales_leidos.json"

MESES = {m: i for i, m in enumerate("ene feb mar abr may jun jul ago sep oct nov dic".split(), 1)} | {"set": 9}

# clave del renglón (sin tildes ni signos) -> (columna, nombre, unidad, grupo)
# Las unidades son las de la edición de 09/2020, la última que las imprime.
INSUMOS = [
    (r"^DOLAR", "DOLAR", "Dólar", "$/US$", "Referencias"),
    (r"^CARGADORFRONTAL", "CARGADOR_FRONTAL", "Cargador frontal Caterpillar 938G", "$/un", "Equipo pesado"),
    (r"^MOTONIVELADORA", "MOTONIVELADORA", "Motoniveladora Caterpillar 140 H", "$/un", "Equipo pesado"),
    (r"^COMPACTADOR", "COMPACTADOR", "Compactador Caterpillar CB 534C", "$/un", "Equipo pesado"),
    (r"^TOPADORA", "TOPADORA", "Topadora Caterpillar D6 M", "$/un", "Equipo pesado"),
    (r"^TERMINADORA", "TERMINADORA_ASFALTICA", "Terminadora asfáltica Ciber A 115CR", "$/media un", "Equipo pesado"),
    (r"^PLANTAASFALTICA", "PLANTA_ASFALTICA", "Planta asfáltica Ciber UAOM 16P", "$/media un", "Equipo pesado"),
    (r"^TOTALEQUIPOPESADO", "TOTAL_EQUIPO_PESADO", "Total equipo pesado", "$", "Equipo pesado"),
    (r"^REGADOR", "REGADOR_ASFALTO", "Regador de asfalto Fracchia DA-60", "$/un", "Equipo liviano"),
    (r"^SELLADO", "SELLADO_JUNTAS", "Sellado de juntas y fisuras A.P.C.", "$/un", "Equipo liviano"),
    (r"^BARREDORA", "BARREDORA_SOPLADORA", "Barredora sopladora Fracchia B 524", "$/un", "Equipo liviano"),
    (r"^PICKUP", "PICKUP", "Pick-up Toyota Hilux 4x2 cabina simple", "$/2 un", "Equipo liviano"),
    (r"^TOTALEQUIPOLIVIANO", "TOTAL_EQUIPO_LIVIANO", "Total equipo liviano", "$", "Equipo liviano"),
    (r"^GASOIL", "GAS_OIL", "Gas oil", "$/l", "Combustible y mano de obra"),
    (r"^OFICIAL", "OFICIAL", "Oficial (jornal básico)", "$/h", "Combustible y mano de obra"),
    (r"^CARGASSOCIALES", "CARGAS_SOCIALES", "Cargas sociales", "%", "Combustible y mano de obra"),
    (r"^CEMENTOASFALTICO", "CEMENTO_ASFALTICO", "Cemento asfáltico 70-100, La Plata", "$/t", "Materiales"),
    (r"^EMULSIONRAPIDA", "EMULSION_RAPIDA", "Emulsión rápida", "$/t", "Materiales"),
    (r"^EMULSIONLENTA", "EMULSION_LENTA", "Emulsión lenta", "$/t", "Materiales"),
    (r"^CEMENTOPORTLAND.*OLAVARRIA", "CEMENTO_OLAVARRIA", "Cemento portland a granel, Olavarría", "$/t", "Materiales"),
    (r"^CEMENTOPORTLAND.*CORDOBA", "CEMENTO_CORDOBA", "Cemento portland a granel, Córdoba", "$/t", "Materiales"),
    (r"^ACEROESPECIAL", "ACERO_ADN420", "Acero ADN 420, 10 mm", "$/t", "Materiales"),
    (r"^ARENAPUERTOB(S|UENOS)", "ARENA_BSAS", "Arena, puerto Buenos Aires", "$/m³", "Materiales"),
    (r"^ARENAPUERTOBARRANQUERAS", "ARENA_BARRANQUERAS", "Arena, puerto Barranqueras", "$/m³", "Materiales"),
    (r"^AGREGADOPETREO.*OLAVARRIA", "PETREO_OLAVARRIA", "Agregado pétreo 6-20 mm, Olavarría", "$/t", "Materiales"),
    (r"^AGREGADOPETREO.*CORDOBA", "PETREO_CORDOBA", "Agregado pétreo 10-30 mm, Córdoba", "$/t", "Materiales"),
    (r"^POSTES", "POSTES_TORNIQUETEROS", "Postes torniqueteros en Bs. As.", "$/un", "Materiales"),
    (r"^CANOACERO", "CANO_GALVANIZADO", "Caño de acero galvanizado MP68 0,80 m", "$/m", "Materiales"),
    (r"^DEFENSAGALV", "DEFENSA_GALVANIZADA", "Defensa galvanizada 7,62 m", "$/m", "Materiales"),
    (r"^CAMION", "CAMION_SCANIA", "Camión Scania con semi", "$/un", "Transporte"),
    (r"^CAMARASYCUBIERTAS", "CUBIERTAS", "Cámaras y cubiertas", "$/un", "Transporte"),
    (r"^PINTURAREFLECTANTE", "PINTURA_REFLECTANTE", "Pintura reflectante", "$/kg", "Materiales"),
    (r"^IMPUESTOALCHEQUE", "IMPUESTO_CHEQUE", "Impuesto al cheque", "%", "Alícuotas y costo financiero"),
    (r"^INGRESOSBRUTOS", "INGRESOS_BRUTOS", "Ingresos brutos", "%", "Alícuotas y costo financiero"),
    (r"^IVA", "IVA", "IVA", "%", "Alícuotas y costo financiero"),
    (r"^(TASA|BADLAR|TAMAR)", "COSTO_FINANCIERO", "Tasa del costo financiero", "% TNA", "Alícuotas y costo financiero"),
]
_RX = [(re.compile(rx), col) for rx, col, *_ in INSUMOS]
COLUMNAS = [i[1] for i in INSUMOS]
# Renglones del PDF que no se guardan: el dólar es el A3500, el oficial es UOCRA y las
# cargas son el coeficiente de CAMARCO (ya tienen su serie); los otros son alícuotas o sumas.
NO_SE_GUARDAN = {"DOLAR", "OFICIAL", "CARGAS_SOCIALES", "IVA", "INGRESOS_BRUTOS", "IMPUESTO_CHEQUE",
                 "TOTAL_EQUIPO_PESADO", "TOTAL_EQUIPO_LIVIANO"}
COLUMNAS_SERIE = [c for c in COLUMNAS if c not in NO_SE_GUARDAN]
CATALOGO = [{"columna": c, "nombre": n, "unidad": u, "grupo": g} for _, c, n, u, g in INSUMOS
            if c not in NO_SE_GUARDAN]
_NUM = re.compile(r"^-?\d[\d.,]*%?\*?$")  # «900000*»: el asterisco es una llamada a nota
_MES = re.compile(r"^(ene|feb|mar|abr|may|jun|jul|ago|sep|set|oct|nov|dic)[a-z]*\.?-(\d{2}|\d{4})(\(?\*\)?)?$", re.I)


def limpiar(t: str) -> str:
    t = unicodedata.normalize("NFD", t.upper()).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Z]", "", t)


def numero(t: str) -> float:
    """Decimal con coma, miles con punto: «1.427,769» -> 1427.769."""
    t = t.rstrip("*").rstrip("%")
    if not re.fullmatch(r"-?(\d{1,3}(\.\d{3})+|\d+)(,\d+)?", t):
        raise ValueError(f"número con formato raro: {t!r}")
    return float(t.replace(".", "").replace(",", "."))


def renglones(palabras: list[tuple], tol: float = 3.0) -> list[list[tuple]]:
    """Agrupa palabras (x0, y0, x1, y1, texto) por altura, de arriba abajo."""
    filas: list[list[tuple]] = []
    for p in sorted(palabras, key=lambda p: ((p[1] + p[3]) / 2, p[0])):
        cy = (p[1] + p[3]) / 2
        if filas and abs(cy - filas[-1][0]) <= tol:
            filas[-1][1].append(p)
        else:
            filas.append([cy, [p]])
    return [sorted(f[1], key=lambda p: p[0]) for f in filas]


def leer_pagina(palabras: list[tuple], avisos: list[str]) -> list[dict]:
    out, cols = [], []
    for fila in renglones(palabras):
        meses = [(p, _MES.match(p[4])) for p in fila]
        meses = [(p, m) for p, m in meses if m]
        if len(meses) >= 2 or (meses and any(p[4].upper() == "DETALLE" for p in fila)):
            cols = []
            for p, m in meses:
                a = int(m.group(2)) % 100 + 2000
                # el (*) puede venir pegado o como palabra aparte, a la derecha
                prov = bool(m.group(3)) or any("*" in q[4] and 0 <= q[0] - p[2] < 12 for q in fila)
                cols.append([(p[0] + p[2]) / 2, a, MESES[m.group(1).lower()], prov])
            for ant, c in zip(cols, cols[1:]):
                sig = (ant[1] + ant[2] // 12, ant[2] % 12 + 1)
                if (c[1], c[2]) != sig:
                    if c[2] != sig[1]:
                        raise ValueError(f"columnas de meses no corridas: {ant[1:3]} -> {c[1:3]}")
                    avisos.append(f"el PDF dice {c[2]:02d}/{c[1]}; por el orden es {sig[1]:02d}/{sig[0]}")
                    c[1] = sig[0]
            continue
        if not cols:
            continue
        # la edición de enero trae una sola columna: 90 pt es el ancho de las demás
        ancho = min((b[0] - a[0] for a, b in zip(cols, cols[1:])), default=90.0)
        izq = cols[0][0] - ancho / 2
        texto = limpiar("".join(p[4] for p in fila if (p[0] + p[2]) / 2 < izq))
        col = next((c for rx, c in _RX if rx.match(texto)), None)
        if not col:
            continue
        for p in fila:
            cx = (p[0] + p[2]) / 2
            if cx < izq or not _NUM.match(p[4]):
                continue
            c = min(cols, key=lambda c: abs(c[0] - cx))
            if abs(c[0] - cx) > ancho / 2:
                avisos.append(f"{col}: {p[4]} no cae en ninguna columna")
                continue
            try:
                v = numero(p[4])
            except ValueError as e:
                avisos.append(f"{col} {c[2]:02d}/{c[1]}: {e}")
                continue
            out.append({"periodo": f"{c[1]}-{c[2]:02d}", "columna": col, "valor": v, "provisorio": c[3]})
    return out


def unir_pegados(palabras: list[tuple], hueco: float = 1.0) -> list[tuple]:
    """pdfplumber parte algunos números en dos («1» y «.408,97») aunque se toquen. Se unen
    solo pedazos de número del mismo renglón sin espacio entre medio."""
    out: list[tuple] = []
    for fila in renglones(palabras):
        nueva: list[tuple] = []
        for p in fila:
            a = nueva[-1] if nueva else None
            if a and abs(p[0] - a[2]) < hueco and re.fullmatch(r"-?[\d.,]+", a[4]) and re.fullmatch(r"[\d.,]+%?\*?", p[4]):
                nueva[-1] = (a[0], min(a[1], p[1]), p[2], max(a[3], p[3]), a[4] + p[4])
            else:
                nueva.append(p)
        out += nueva
    return out


def leer_pdf(contenido: bytes, nombre: str = "PDF") -> tuple[list[dict], list[str]]:
    import pdfplumber
    avisos: list[str] = []
    datos: list[dict] = []
    with pdfplumber.open(io.BytesIO(contenido)) as d:
        for pag in d.pages:
            datos += leer_pagina(unir_pegados([(w["x0"], w["top"], w["x1"], w["bottom"], w["text"])
                                               for w in pag.extract_words()]), avisos)
    vistos: dict = {}
    for x in datos:
        k = (x["periodo"], x["columna"])
        if k in vistos and vistos[k] != x["valor"]:
            raise ValueError(f"{nombre}: {k} aparece dos veces con valores distintos")
        vistos[k] = x["valor"]
    return datos, avisos


def empalmar(ediciones: list[tuple[str, str, list[dict]]]) -> tuple[list[dict], list[dict]]:
    """`ediciones`: (publicado, url, datos). Vale la edición más nueva; lo que cambió queda anotado.

    El orden es por ÚLTIMO MES de la edición y recién después por fecha de subida: el
    31/03/2025 CAMARCO volvió a subir la de enero después de la de febrero, y por
    fecha sola la vieja le pisaba los valores corregidos a la nueva.
    """
    final: dict = {}
    cambios = []
    for pub, url, datos in sorted(ediciones, key=lambda e: (max((d["periodo"] for d in e[2]), default=""), e[0])):
        for x in datos:
            k = (x["periodo"], x["columna"])
            v = final.get(k)
            if v and abs(v["valor"] - x["valor"]) > 0.0051 + 1e-6 * abs(x["valor"]):
                cambios.append({"periodo": k[0], "columna": k[1], "antes": v["valor"], "despues": x["valor"],
                                "era_provisorio": int(v["provisorio"]), "edicion_antes": v["fuente"].split("/")[-1],
                                "edicion_despues": url.split("/")[-1]})
            final[k] = {**x, "publicado": pub[:10], "fuente": url}
    orden = {c: i for i, c in enumerate(COLUMNAS)}
    return sorted(final.values(), key=lambda x: (orden[x["columna"]], x["periodo"])), cambios


def listar() -> list[dict]:
    """[{publicado, url}] de todas las ediciones, de la más nueva a la más vieja."""
    out, pagina = [], 1
    while True:
        q = urllib.parse.urlencode({"search": "Insumos Vial", "per_page": 100, "page": pagina, "orderby": "date",
                                    "order": "desc", "_fields": "date,source_url"})
        L = json.loads(red.bajar(f"{API}?{q}"))
        out += [{"publicado": x["date"], "url": x["source_url"]} for x in L
                if re.fullmatch(r"https://www\.camarco\.org\.ar/wp-content/uploads/\d{4}/\d{2}/"
                                r"Evolucion-Precios-Insumos-Vial-[\w-]+\.pdf", x["source_url"])]
        if len(L) < 100:
            return out
        pagina += 1


def a_filas(celdas: list[dict]) -> list[dict]:
    """Una fila por mes (fecha = último día), solo con las columnas que se guardan.
    Un mes es provisorio si CAMARCO marcó con (*) cualquiera de sus renglones."""
    meses: dict[str, dict] = {}
    for x in celdas:
        if x["columna"] in NO_SE_GUARDAN:
            continue
        a, m = int(x["periodo"][:4]), int(x["periodo"][5:])
        f = meses.setdefault(x["periodo"], {"FECHA": f"{a}-{m:02d}-{calendar.monthrange(a, m)[1]:02d}", "PROVISORIO": False})
        f[x["columna"]] = x["valor"]
        f["PROVISORIO"] = f["PROVISORIO"] or bool(x["provisorio"])
    return [meses[k] for k in sorted(meses)]


def controlar(filas: list[dict]) -> None:
    """Un renglón o un mes que falta es un PDF que no se pudo leer: no se guarda nada."""
    n = [int(f["FECHA"][:4]) * 12 + int(f["FECHA"][5:7]) for f in filas]
    if not n or n != list(range(n[0], n[0] + len(n))):
        raise RuntimeError("CAMARCO insumos viales: faltan meses en el medio o no se leyó ninguno")
    for f in filas:
        faltan = [c for c in COLUMNAS_SERIE if f.get(c) is None]
        if faltan:
            raise RuntimeError(f"CAMARCO insumos viales: a {f['FECHA'][:7]} le faltan {', '.join(faltan)}")


def recientes(ediciones: list[tuple[str, str, list[dict]]], meses: int = 3) -> list[tuple[str, str, list[dict]]]:
    """Las ediciones cuyo último mes está a no más de `meses` del más nuevo. Si CAMARCO vuelve a
    subir una vieja, acá se descarta: si no, le pisaría a la base valores ya corregidos."""
    ult = lambda e: max((int(d["periodo"][:4]) * 12 + int(d["periodo"][5:]) for d in e[2]), default=0)  # noqa: E731
    tope = max(map(ult, ediciones), default=0)
    return [e for e in ediciones if tope - ult(e) <= meses]


def fetch(releer: bool = False, ultimas: int = 6, forzar: bool = False) -> tuple[list[dict], list[str]]:
    """(filas, marca). Sin `releer` lee las últimas ediciones, y nada si ya se leyeron.
    La marca se anota con `anotar` DESPUÉS de guardar: si la base falla, se vuelve a leer."""
    L = listar()
    if not L:
        raise RuntimeError("CAMARCO insumos viales: la biblioteca de medios no devolvió ninguna edición")
    if not releer:
        L = L[:ultimas]
    marca = [x["url"] for x in L[:ultimas]]
    if not (releer or forzar) and MARCA.exists() and json.loads(MARCA.read_text(encoding="utf-8")) == marca:
        return [], marca

    def una(x):
        nombre = x["url"].rsplit("/", 1)[-1]
        datos, avisos = leer_pdf(red.bajar(x["url"]), nombre)
        for a in avisos:
            print(f"[camarco_insumos_viales] {nombre}: {a}")
        return x["publicado"], x["url"], datos
    with ThreadPoolExecutor(6) as p:
        ed = list(p.map(una, L))
    celdas, _ = empalmar(ed if releer else recientes(ed))
    filas = a_filas(celdas)
    controlar(filas)
    return filas, marca


def anotar(marca: list[str]) -> None:
    MARCA.parent.mkdir(exist_ok=True)
    MARCA.write_text(json.dumps(marca, indent=1), encoding="utf-8")


if __name__ == "__main__":      # py -m scrapers.camarco_insumos_viales  (solo lee y muestra)
    for f in fetch(releer=True)[0][-3:]:
        print(f["FECHA"], "provisorio" if f["PROVISORIO"] else "definitivo", f["GAS_OIL"])
