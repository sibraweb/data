# -*- coding: utf-8 -*-
"""Inflación de Estados Unidos: CPI-U, todos los ítems, sin desestacionalizar.

Juan, 05/12/2026: *«dividir por dólar y por inflación de USA»*. Un precio en
dólares de hace cinco años no vale lo mismo que uno de hoy: el dólar también
pierde poder de compra. Para comparar en «dólares constantes» hace falta el
CPI.

LA FUENTE
---------
API pública del BLS (Bureau of Labor Statistics), serie `CUUR0000SA0`:

    POST https://api.bls.gov/publicAPI/v2/timeseries/data/
         {"seriesid": ["CUUR0000SA0"], "startyear": "2016", "endyear": "2025"}

- Sin clave: **10 años por pedido** y 25 pedidos por día. El histórico desde
  1996 son tres pedidos; la actualización diaria, uno.
- «Sin desestacionalizar» (CUUR, no CUSR) porque es el que se usa para ajustar
  precios: es el índice que se publica y no se revisa.
- ⚠ OCTUBRE DE 2025 NO EXISTE: viene «-» con la nota «Data unavailable due to
  the 2025 lapse in appropriations» (el cierre del gobierno). Se salta; el
  cruce por mes toma el dato anterior.
- FRED (fredgraph.csv) da la misma serie pero no contestó desde acá
  (05/12/2026, más de 2 minutos colgado).

Fecha: el último día del mes, igual que INFLACION_INDEC, para que los cruces
mensuales caigan en el mismo mes.
"""
from __future__ import annotations

import calendar
import datetime as dt

import requests

URL = "https://api.bls.gov/publicAPI/v2/timeseries/data/"
SERIE = "CUUR0000SA0"


def fetch(desde_anio: int = 1996, hasta_anio: int | None = None) -> list[dict]:
    """[{"fecha": "YYYY-MM-DD" (fin de mes), "valor": float}, ...] ordenado."""
    hasta_anio = hasta_anio or dt.date.today().year
    out: dict[str, float] = {}
    ini = desde_anio
    while ini <= hasta_anio:
        fin = min(hasta_anio, ini + 9)
        r = requests.post(URL, json={"seriesid": [SERIE], "startyear": str(ini), "endyear": str(fin)}, timeout=60)
        r.raise_for_status()
        js = r.json()
        if js.get("status") != "REQUEST_SUCCEEDED":
            raise RuntimeError(f"BLS: {js.get('status')} {js.get('message')}")
        for serie in js["Results"]["series"]:
            for d in serie["data"]:
                per = d.get("period", "")
                if not per.startswith("M") or per == "M13":   # M13 = promedio anual
                    continue
                try:
                    valor = float(d["value"])
                except (TypeError, ValueError):
                    continue
                anio, mes = int(d["year"]), int(per[1:])
                fecha = dt.date(anio, mes, calendar.monthrange(anio, mes)[1]).isoformat()
                out[fecha] = valor
        ini = fin + 1
    return [{"fecha": k, "valor": out[k]} for k in sorted(out)]
