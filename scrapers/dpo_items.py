"""
DPO — planilla del «Departamento de Insumos y Costos» con el precio mes a mes de
cada CÓDIGO DE TRABAJO (3116 ladrillo hueco 18, 8009 puerta de aluminio, 7001
boca eléctrica...) y de cada insumo de referencia para presupuestos oficiales.

Es la serie con la que se redeterminan las obras de Corrientes cuyo pliego trae
la «Planilla itemizado con códigos para redeterminaciones de precios» (el Poder
Judicial de Goya, LPUB 08/2026): a cada ítem del presupuesto le asigna un código
de esta lista, y el coeficiente del ítem es precio(código, mes del salto) ÷
precio(código, mes base).

No se baja de ningún lado: Juan la pide a DPO y llega como .xls, siempre con el
mismo formato (Juan, 22/12/2026). La primera que tenemos llega a dic-2020:
`Materiales- costos - ind -  NOVIEMBRE - DICIEMBRE 2020.xls`.

Las hojas que se leen (las demás —índices de evolución, salarios UOCRA del mes—
se calculan de estas o ya están en otra fuente):

    «Precios de Items»   código en la col. B, trabajo en C, unidad en D y un
                         precio por mes desde la col. E; los meses son fechas de
                         Excel en la fila del encabezado (la 20 en la de 2020).
                         Los códigos terminados en 00 (1100, 3100...) son el
                         rubro: se guardan como rubro de los que siguen.
    «Mater...»           la de materiales («Mater para imprimir hasta 04-09» en
                         la de 2020): código en la col. A ('0003'), o en la B
                         para la mano de obra ('1a' oficial, '2a' ayudante).

⚠ «s/c» (sin cotización), «s/e» y la celda vacía se guardan como precio None con
la nota tal cual. No se rellena con el mes anterior: ese número define cuánta
plata se cobra. El 3319 (cielorraso de PVC) no existe antes de mar-2011 y el
3917 no tiene ningún mes con precio: el que redetermine con ellos se tiene que
enterar, no recibir un número inventado.

⚠ El encabezado de meses se busca (la fila con más fechas), no se fija en la
20: si DPO agrega una fila arriba, la fila fija leía basura sin avisar.
"""

from __future__ import annotations

import datetime as dt
import re

import xlrd

HOJA_ITEMS = "Precios de Items"
PREFIJO_MATERIALES = "Mater"

GRUPO_ITEMS = "DPO_ITEMS"
GRUPO_MATERIALES = "DPO_MATERIALES"

# Una fecha de Excel entre 1995 y 2060: lo que no cae acá no es un mes.
_FECHA_MIN, _FECHA_MAX = 34700.0, 58500.0


def _es_fecha(v) -> bool:
    return isinstance(v, float) and _FECHA_MIN < v < _FECHA_MAX


def _mes(v: float, datemode: int) -> str:
    d = xlrd.xldate_as_datetime(v, datemode)
    return dt.date(d.year, d.month, 1).isoformat()


def _texto(v) -> str:
    if isinstance(v, float):
        return str(int(v)) if v == int(v) else str(v)
    return re.sub(r"\s+", " ", str(v or "")).strip()


def _fila_de_meses(sh) -> tuple[int, list[tuple[int, str]]] | None:
    """La fila del encabezado es la que tiene más fechas. Devuelve (fila,
    [(columna, 'AAAA-MM-01')])."""
    mejor = None
    for r in range(min(sh.nrows, 60)):
        cols = [c for c, v in enumerate(sh.row_values(r)) if _es_fecha(v)]
        if len(cols) >= 3 and (mejor is None or len(cols) > len(mejor[1])):
            mejor = (r, cols)
    if mejor is None:
        return None
    return mejor[0], mejor[1]


def _valor(sh, r: int, c: int) -> tuple[float | None, str]:
    """(precio, nota). Solo una celda numérica es precio; «s/c», «s/e», vacía o
    error de Excel quedan en None con su nota."""
    t = sh.cell_type(r, c)
    v = sh.cell_value(r, c)
    if t == xlrd.XL_CELL_NUMBER:
        return float(v), ""
    if t == xlrd.XL_CELL_ERROR:
        return None, "error de planilla"
    return None, _texto(v)


def _leer_hoja(sh, datemode: int, grupo: str, codigo_de, avisos: list[str]) -> list[dict]:
    enc = _fila_de_meses(sh)
    if enc is None:
        avisos.append(f"{sh.name}: no encontré la fila de meses; no se leyó")
        return []
    fila_enc, cols = enc
    # ⚠ Un mes puede venir dos veces: en la de 2020, materiales trae dic-2012
    # en las col. 76 y 77, y la segunda corrige el gasoil (5,29 → 5,41). Vale la
    # columna de más a la derecha, que es la última que cargó DPO, y se avisa.
    por_mes: dict[str, int] = {}
    for c in cols:
        m = _mes(sh.cell_value(fila_enc, c), datemode)
        if m in por_mes:
            avisos.append(f"{sh.name}: el mes {m[:7]} viene dos veces "
                          f"(columnas {por_mes[m] + 1} y {c + 1}); vale la {c + 1}")
        por_mes[m] = c
    meses = sorted(((c, m) for m, c in por_mes.items()), key=lambda x: x[1])
    out: list[dict] = []
    rubro = ""
    for r in range(fila_enc + 1, sh.nrows):
        codigo, desc, unidad = codigo_de(sh, r)
        if not codigo:
            continue
        valores = [(m, *_valor(sh, r, c)) for c, m in meses]
        if not any(p is not None for _, p, _ in valores):
            # Fila sin un solo precio: si es un rubro (1100, 3100) queda como
            # rubro de los que siguen; si es un trabajo sin cotizar en toda la
            # planilla (el 3917), igual se guarda, todo en None.
            # En materiales, toda fila sin precios es un título («VIGUETAS Y
            # LADRILLOS»): no hay insumos sin cotizar en toda la planilla.
            if grupo == GRUPO_MATERIALES:
                continue
            if codigo.isdigit() and codigo.endswith("00"):
                rubro = desc
                continue
        for periodo, precio, nota in valores:
            out.append({
                "grupo": grupo, "codigo": codigo, "descripcion": desc,
                # El rubro solo se sabe en ítems (el código xx00). En materiales
                # los títulos no siguen una regla fija: mejor vacío que errado.
                "unidad": unidad, "rubro": rubro if grupo == GRUPO_ITEMS else "",
                "periodo": periodo,
                "precio": precio, "nota": nota if precio is None else "",
            })
    return out


def _codigo_item(sh, r):
    v = sh.cell_value(r, 1)
    if sh.cell_type(r, 1) != xlrd.XL_CELL_NUMBER or not 1000 <= v < 100000:
        return "", "", ""
    return _texto(v), _texto(sh.cell_value(r, 2)), _texto(sh.cell_value(r, 3))


def _codigo_material(sh, r):
    a, b = _texto(sh.cell_value(r, 0)), _texto(sh.cell_value(r, 1))
    desc = _texto(sh.cell_value(r, 2))
    if not desc:
        return "", "", ""
    # Materiales: '0003' en la A. Mano de obra: 'V' en la A y '1a' en la B.
    codigo = a if a.isdigit() else b
    if not codigo or codigo.upper() in {"COD.", "COD"}:
        return "", "", ""
    return codigo, desc, _texto(sh.cell_value(r, 3))


def leer(contenido: bytes) -> tuple[list[dict], list[str]]:
    """(filas, avisos): todas las filas (grupo, código, mes) de la planilla de
    DPO y lo raro que se encontró al leerla."""
    wb = xlrd.open_workbook(file_contents=contenido)
    filas: list[dict] = []
    avisos: list[str] = []
    nombres = wb.sheet_names()
    if HOJA_ITEMS in nombres:
        filas += _leer_hoja(wb.sheet_by_name(HOJA_ITEMS), wb.datemode,
                            GRUPO_ITEMS, _codigo_item, avisos)
    else:
        avisos.append(f"no está la hoja «{HOJA_ITEMS}»: cambió el formato")
    mat = next((n for n in nombres if n.startswith(PREFIJO_MATERIALES)), None)
    if mat:
        filas += _leer_hoja(wb.sheet_by_name(mat), wb.datemode,
                            GRUPO_MATERIALES, _codigo_material, avisos)
    else:
        avisos.append(f"no hay hoja que empiece con «{PREFIJO_MATERIALES}»: sin materiales")
    # ⚠ Un código repetido con dos trabajos distintos (en la de 2020, el
    # material 0769: «Contra vidrio de madera c/moldura» y «… cuadrado 10x10mm»)
    # no se puede usar: no hay forma de saber a cuál apunta un pliego. No se
    # carga ninguno de los dos, y se avisa.
    descs: dict[tuple, set] = {}
    for f in filas:
        descs.setdefault((f["grupo"], f["codigo"]), set()).add(f["descripcion"])
    repetidos = {k for k, v in descs.items() if len(v) > 1}
    for g, c in sorted(repetidos):
        avisos.append(f"{g} {c} aparece con dos trabajos distintos "
                      f"({' / '.join(sorted(descs[(g, c)]))}): no se carga")
    filas = [f for f in filas if (f["grupo"], f["codigo"]) not in repetidos]
    return filas, sorted(set(avisos))


def conceptos(filas: list[dict]) -> list[dict]:
    """Un renglón por (grupo, código) con su descripción, unidad y rubro."""
    unicos: dict[tuple, dict] = {}
    for f in filas:
        unicos[(f["grupo"], f["codigo"])] = {
            k: f[k] for k in ("grupo", "codigo", "descripcion", "unidad", "rubro")}
    return list(unicos.values())
