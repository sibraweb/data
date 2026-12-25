# -*- coding: utf-8 -*-
"""Sueldo promedio por sector, jubilación mínima y SMVM, de datos.gob.ar.

Juan, 24/12/2026: seguir, además de UOCRA y RIPTE, comercio y los demás
sectores, privados y públicos. Esta es la primera etapa; las escalas de
convenio de comercio y de casas particulares quedan para después.

LA FUENTE
---------
API pública de series de tiempo, sin clave:

    https://apis.datos.gob.ar/series/api/series/?ids=A,B&limit=1000

- `157.1_*` remuneración bruta promedio de los asalariados registrados
  privados, por rama (Secretaría de Trabajo), en pesos, desde 1995.
- `157.2_*` lo mismo SIN estacionalidad: sin el salto del aguinaldo de junio y
  diciembre. Es la que sirve para comparar meses entre sí.
- `58.1_MP_0_M_24` haber mínimo jubilatorio (ANSES), SIN el bono.
- `57.1_SMVMM_0_M_34` salario mínimo, vital y móvil mensual.

⚠ ES LO QUE SE PAGA EN PROMEDIO, NO EL BÁSICO DE CONVENIO: trae antigüedad,
horas extra y adicionales. No sirve para liquidar ni para pactar un contrato.

⚠ SALE CON UNOS SEIS MESES DE ATRASO, y la fuente revisa lo publicado (la serie
sin estacionalidad se recalcula entera). Acá NO se siguen esas revisiones: se
agrega el mes nuevo y lo cargado queda como está (Juan, 25/12/2026: «no pisemos
en actualizaciones, consume cómputo sin sentido»). La carga inicial es del
24/12/2026.

Fechas: los sectores van a fin de mes, como SALARIOS. La jubilación y el SMVM,
al día 1, que es desde cuándo rige el valor.
"""
from __future__ import annotations

import calendar

import requests

URL = "https://apis.datos.gob.ar/series/api/series/"
LIMITE = 1000            # el máximo de la API; la serie entera son ~380 meses

# columna nuestra -> código de la rama en el id de la API
SECTORES = {
    "TOTAL": ("TLTAL", 5),
    "COMERCIO": ("CRCIO_RNES", 21),
    "CONSTRUCCION": ("CTRUCCIION", 12),
    "INDUSTRIA": ("ISTRIASRAS", 25),
    "TRANSPORTE": ("TSPORTENES", 40),
    "HOTELES_RESTAURANTES": ("HLES_RETES", 20),
    "ENSENANZA": ("ENIANZANZA", 10),
    "SALUD": ("SICIOS_LUD", 24),
    "FINANCIERO": ("IRMEDIAERA", 25),
    "INMOBILIARIO_EMPRESAS": ("AVIDADELER", 48),
    "SERVICIOS_PERSONALES": ("OS_ACTILES", 55),
    "ELECTRICIDAD_GAS_AGUA": ("SNISTROGUA", 32),
    "AGRO": ("ACULTURURA", 39),
    "MINERIA_PETROLEO": ("EOTACIORAS", 26),
    "PESCA": ("PASCA", 5),
}
ID_HABER_MINIMO = "58.1_MP_0_M_24"
ID_SMVM = "57.1_SMVMM_0_M_34"


def _pedir(ids: list[str], desde: str | None = None) -> list[list]:
    """[[fecha, valor_id1, valor_id2, ...], ...] en el orden de `ids`."""
    params = {"ids": ",".join(ids), "limit": LIMITE, "format": "json"}
    if desde:
        params["start_date"] = desde
    r = requests.get(URL, params=params, timeout=60, headers={"User-Agent": "Mozilla/5.0"})
    r.raise_for_status()
    js = r.json()
    # ⚠ si la API devolviera otras series o en otro orden, los sueldos de un
    # sector quedarían con el nombre de otro y nada lo mostraría.
    vinieron = [m["field"]["id"] for m in js["meta"] if m.get("field")]
    if vinieron != ids:
        raise ValueError(f"datos.gob.ar devolvió otras series: {vinieron} en vez de {ids}")
    if js.get("count", 0) > LIMITE:
        raise ValueError(f"datos.gob.ar tiene {js['count']} meses y se pidieron {LIMITE}")
    return js["data"]


def _fin_de_mes(fecha: str) -> str:
    a, m = int(fecha[:4]), int(fecha[5:7])
    return f"{a}-{m:02d}-{calendar.monthrange(a, m)[1]:02d}"


def fetch_sectores(sin_estacionalidad: bool = True, desde: str | None = None) -> list[dict]:
    """[{"FECHA": fin de mes, "COMERCIO": pesos, ...}, ...]; sin `desde`, la serie entera."""
    grupo, letra = ("157.2", "S") if sin_estacionalidad else ("157.1", "C")
    ids = [f"{grupo}_{cod}_{letra}_0_0_{n}" for cod, n in SECTORES.values()]
    out = []
    for fila in _pedir(ids, desde):
        valores = {c: v for c, v in zip(SECTORES, fila[1:]) if v is not None}
        if valores:
            out.append({"FECHA": _fin_de_mes(fila[0]), **valores})
    return out


DESDE = "1995-01-01"     # antes de 1992 era otra moneda


def _simple(id_serie: str, desde: str | None) -> list[dict]:
    return [{"FECHA": f, "VALOR": v} for f, v in _pedir([id_serie], desde or DESDE) if v is not None]


def fetch_haber_minimo(desde: str | None = None) -> list[dict]:
    """Haber mínimo jubilatorio en pesos, sin bono."""
    return _simple(ID_HABER_MINIMO, desde)


def fetch_smvm(desde: str | None = None) -> list[dict]:
    """SMVM mes por mes. Completa los tramos que faltan en `smvm.py`."""
    return _simple(ID_SMVM, desde)


if __name__ == "__main__":
    for se in (True, False):
        s = fetch_sectores(se)
        print(f"sectores {'sin' if se else 'con'} estacionalidad: {len(s)} meses, último {s[-1]}")
    for nombre, fn in (("haber mínimo", fetch_haber_minimo), ("SMVM", fetch_smvm)):
        s = fn()
        print(f"{nombre}: {len(s)} meses, {s[0]} -> {s[-1]}")
