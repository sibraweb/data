# -*- coding: utf-8 -*-
"""Carga UNA VEZ el histórico del dólar oficial: A3500 y Banco Nación.

Juan, 05/12/2026: *«una subpestaña en índices que sea dólar oficial, ponemos
el A3500 y los dólares del Nación, un histórico que se pueda comparar la
evolución»*.

    A3500 (BCRA, variable 5)        desde 2002-03-04
    BNA billete y divisa (CSV)      desde 2003-01-02

Va a la hoja DOLAR, columnas A3500, BNA_BILLETE_COMPRA/VENTA y
BNA_DIVISA_COMPRA/VENTA. Después de esta carga, el job
`refrescar_dolar_oficial` del server suma los días nuevos.

⚠ NO PISA NADA: `ON CONFLICT DO NOTHING`. Correrlo dos veces es inofensivo,
y no toca las columnas que ya existían (OFICIAL, MAYORISTA…).

Uso
---
    py api/cargar_dolar_oficial_historico.py            # dice qué traería
    py api/cargar_dolar_oficial_historico.py --aplicar
"""
from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")
load_dotenv()

DESDE = dt.date(2002, 1, 1)


def main() -> int:
    from scrapers import bcra, bna_cotizaciones
    if "--aplicar" in sys.argv:
        import server
        n = server.refrescar_dolar_oficial(DESDE)
        print(f"Listo: {n} valores nuevos en DOLAR.")
        return 0
    a = bcra.fetch_a3500(DESDE.isoformat())
    print(f"A3500: {len(a)} días, {min(x['fecha'] for x in a)} a {max(x['fecha'] for x in a)}")
    for tipo in bna_cotizaciones.TIPOS:
        b = bna_cotizaciones.fetch(tipo, DESDE)
        print(f"BNA {tipo}: {len(b)} días, {b[0]['fecha']} a {b[-1]['fecha']} · último {b[-1]}")
    print("Para guardar: --aplicar")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
