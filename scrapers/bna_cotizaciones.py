# -*- coding: utf-8 -*-
"""Dólar del Banco de la Nación: BILLETE y DIVISA, con histórico desde 2003.

Juan, 05/12/2026: *«vamos a poner una subpestaña en índices que sea dólar
oficial, ponemos el A3500 y los dólares del Nación, un histórico que se pueda
comparar la evolución»*.

QUÉ ES CADA UNO
---------------
- **Billete**: el precio del efectivo en la ventanilla del Nación.
- **Divisa**: el precio de la transferencia (comercio exterior, pago a un
  proveedor de afuera). Es el que corresponde para valuar un equipo importado
  (ver `sibra-obra-repo/MDs/EQUIPOS__COSTO_HORA.md`).
- El **A3500** no es del Nación: es la referencia del BCRA (Comunicación
  A 3500) y sale de `scrapers/bcra.py` (variable 5).

⚠ «OFICIAL» DE LA HOJA DOLAR NO ES EL NACIÓN. Viene de dolarapi.com y, hacia
atrás, de argentinadatos.com: es un promedio de bancos. Contra el CSV del
Nación, de 2020 a 2026, difiere en 447 de 1.665 días (62,98 contra 63,00, por
ejemplo). Por eso el Nación va en columnas propias (BNA_BILLETE_*, BNA_DIVISA_*)
y no pisa ni completa la columna OFICIAL: son dos series distintas.

LA FUENTE
---------
La página «Cotizaciones históricas» del Nación descarga un CSV:

    GET /Cotizador/DescargarPorFecha?id=billetes&idMonedaDescarga=22
        &fechaDesde=dd/mm/aaaa&fechaHasta=dd/mm/aaaa
    GET /Cotizador/DescargarPorFecha?id=monedas&idMonedaDescarga=55 ...

`billetes` = billete (dólar = 22); `monedas` = divisa (dólar = 55). El número
de la moneda CAMBIA de una a otra: con 22 en `monedas` el CSV vuelve vacío y
sin error. Se piden con la cookie de la página (sin el token del formulario
también contesta, pero se manda la cookie por las dudas).

Formato: `Moneda;Fecha cotizacion;Compra;Venta;` con fecha d/m/aaaa y coma
decimal. Una fila por día hábil: el cierre, no las cotizaciones del día.
"""
from __future__ import annotations

import csv
import datetime as dt
import io

import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

BASE = "https://www.bna.com.ar/Cotizador"
UA = {"User-Agent": "Mozilla/5.0"}

# tipo -> (id de la página, id del dólar en esa página, prefijo de columna)
TIPOS = {
    "billete": ("billetes", 22, "BNA_BILLETE"),
    "divisa": ("monedas", 55, "BNA_DIVISA"),
}


def _num(s: str) -> float | None:
    s = (s or "").strip().replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def fetch(tipo: str, desde: dt.date, hasta: dt.date | None = None) -> list[dict]:
    """[{"fecha": "YYYY-MM-DD", "compra": float, "venta": float}, ...]

    Pide de a cinco años: el CSV entero de 2003 a hoy pasa los 200 KB y el
    sitio a veces corta las respuestas largas.
    """
    pagina, id_moneda, _ = TIPOS[tipo]
    hasta = hasta or dt.date.today()
    s = requests.Session()
    s.headers.update(UA)
    s.get(f"{BASE}/HistoricoPrincipales", params={"id": pagina}, timeout=30, verify=False)

    out: dict[str, dict] = {}
    ini = desde
    while ini <= hasta:
        fin = min(hasta, dt.date(ini.year + 5, 1, 1) - dt.timedelta(days=1))
        r = s.get(f"{BASE}/DescargarPorFecha", timeout=60, verify=False, params={
            "id": pagina, "idMonedaDescarga": id_moneda,
            "fechaDesde": ini.strftime("%d/%m/%Y"), "fechaHasta": fin.strftime("%d/%m/%Y"),
        })
        r.raise_for_status()
        if "csv" not in r.headers.get("Content-Type", ""):
            raise RuntimeError(f"BNA {tipo}: no devolvió CSV ({r.headers.get('Content-Type')})")
        for fila in csv.reader(io.StringIO(r.content.decode("latin-1")), delimiter=";"):
            if len(fila) < 4 or fila[0].strip() == "Moneda":
                continue
            try:
                fecha = dt.datetime.strptime(fila[1].strip(), "%d/%m/%Y").date().isoformat()
            except ValueError:
                continue
            compra, venta = _num(fila[2]), _num(fila[3])
            if venta is None:
                continue
            out[fecha] = {"fecha": fecha, "compra": compra, "venta": venta}
        ini = fin + dt.timedelta(days=1)
    return [out[k] for k in sorted(out)]


def filas_anchas(desde: dt.date, hasta: dt.date | None = None) -> tuple[list[str], list[dict]]:
    """Billete y divisa juntos, en el formato de la hoja DOLAR:
    ([headers], [{"FECHA":.., "BNA_BILLETE_COMPRA":.., ...}, ...])."""
    filas: dict[str, dict] = {}
    headers: list[str] = []
    for tipo, (_, _, pref) in TIPOS.items():
        headers += [f"{pref}_COMPRA", f"{pref}_VENTA"]
        for x in fetch(tipo, desde, hasta):
            f = filas.setdefault(x["fecha"], {"FECHA": x["fecha"]})
            f[f"{pref}_COMPRA"] = x["compra"]
            f[f"{pref}_VENTA"] = x["venta"]
    return headers, [filas[k] for k in sorted(filas)]
