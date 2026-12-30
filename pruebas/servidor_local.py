# -*- coding: utf-8 -*-
"""La app con datos de CSV, SIN BASE: para ver las pantallas sin tocar nada real.

    py pruebas/servidor_local.py [puerto]        # solo 127.0.0.1; por defecto 8199
    py pruebas/servidor_local.py 8199 --vacio    # como antes de la primera carga

Los CSV van en `datos/camarco_gasoil/` (carpeta ignorada por git: son de uso interno y
este repositorio es público). Cualquier intento de abrir la base o Sheets da error, y la
dirección de la base queda pisada ANTES de importar el server, que si no leería el `.env`.
"""
import calendar
import csv
import os
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
DATOS = RAIZ / "datos" / "camarco_gasoil"
sys.path[:0] = [str(RAIZ), str(RAIZ / "api")]


class SinBase(RuntimeError):
    pass


def _csv(nombre):
    with open(DATOS / nombre, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _fin(periodo):
    a, m = int(periodo[:4]), int(periodo[5:7])
    return f"{a}-{m:02d}-{calendar.monthrange(a, m)[1]:02d}"


def series() -> tuple[dict, dict]:
    """({serie: filas}, {serie: fechas provisorias}) con la misma forma que devuelve db.py."""
    from scrapers import camarco_insumos_viales as iv, gasoil_surtidor as ge
    insumos = iv.a_filas([{**r, "valor": float(r["valor"]), "provisorio": r["provisorio"] == "1"}
                          for r in _csv("camarco_insumos_viales.csv")])
    est = {e[7]: e[1] for e in ge.ESTACIONES} | {e[4]: e[1] for e in ge.ESTACIONES} | {e[0]: e[1] for e in ge.ESTACIONES}
    gas, prov = {}, set()
    for r in _csv("gasoil_ciudades.csv"):
        f = gas.setdefault(r["periodo"], {"FECHA": _fin(r["periodo"])})
        col = f"{r['ciudad'].upper()}_{r['grado']}"
        principal = next(e[1] for e in ge.ESTACIONES if e[2] == r["ciudad"] and e[3] == "principal")
        f[col] = float(r["precio"])
        f[f"{col}_ESTACION"] = principal if r["respaldo"] == "0" else est.get(r.get("estacion"), 3772)
        if r["provisorio"] == "1":
            prov.add(_fin(r["periodo"]))
    vial = _csv("ya_cargado_indicador_vial.csv")
    tna = _csv("ya_cargado_tna_certificados.csv")
    return {
        "CAMARCO_INSUMOS_VIALES": insumos,
        "GASOIL_SURTIDOR": [gas[p] for p in sorted(gas)],
        "CAC": [{"FECHA": _fin(r["periodo"]), "COSTO_CONSTRUCCION": float(r["costo"]), "MATERIALES": float(r["materiales"]),
                 "MANO_DE_OBRA": float(r["mano_de_obra"])} for r in _csv("ya_cargado_cac.csv")],
        "CAMARCO_VIAL": [{"FECHA": _fin(r["periodo"]), "SIN_GF": float(r["sin_gf"]), "CON_GF": float(r["con_gf"])} for r in vial],
        "CERT_BNA_TNA_GRANDES": [{"FECHA": r["fecha"], "VALOR": float(r["tna_grandes"])} for r in tna],
        "CERT_BNA_TNA_MIPYME": [{"FECHA": r["fecha"], "VALOR": float(r["tna_mipyme"])} for r in tna],
    }, {"CAMARCO_INSUMOS_VIALES": {f["FECHA"] for f in insumos if f["PROVISORIO"]}, "GASOIL_SURTIDOR": prov}


def preparar(datos: dict, provisorios: dict):
    """El módulo `server` con la base reemplazada por `datos`."""
    os.environ["SUPABASE_DB_URL"] = "postgresql://nadie@127.0.0.1:1/prueba-sin-base"
    os.environ["SIBRA_SCHEDULERS"] = "off"
    import server as S

    def prohibido(*a, **k):
        raise SinBase("servidor de prueba: no hay base")
    S.db._conectar = S.db._tomar = prohibido      # ni la conexión ni el juego de conexiones reusadas
    S.db._contadores = lambda: None                 # la huella del caché también consulta la base
    S.sheets.read_records = prohibido
    S.db.leer_serie_simple = S.db.leer_serie_ancha = lambda t: datos.get(t, [])
    S.db.meses_provisorios = lambda t: provisorios.get(t, set())
    S.db.ultima_fecha = lambda t: max((f["FECHA"] for f in datos.get(t, [])), default=None)
    return S


if __name__ == "__main__":
    datos, prov = series()
    if "--vacio" in sys.argv:
        for t in ("CAMARCO_INSUMOS_VIALES", "GASOIL_SURTIDOR"):
            datos.pop(t)
            prov.pop(t)
    puerto = next((int(a) for a in sys.argv[1:] if a.isdigit()), 8199)
    preparar(datos, prov).app.run(host="127.0.0.1", port=puerto)
