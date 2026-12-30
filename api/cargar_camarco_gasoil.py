# -*- coding: utf-8 -*-
"""Primera carga de CAMARCO_INSUMOS_VIALES y GASOIL_SURTIDOR (las dos, SOLO USO INTERNO).

    py cargar_camarco_gasoil.py              # lee las fuentes y dice qué cargaría. NO escribe.
    py cargar_camarco_gasoil.py --aplicar    # respalda y carga. Solo con el OK de Juan.
    ... gasoil_surtidor                      # una sola de las dos

Lee las ediciones de CAMARCO desde 2020 (unos 90 PDF: varios minutos) y el tramo de
cada estación en el histórico de Energía.

Con --aplicar, ANTES de leer las fuentes cuenta en la base las filas de estas dos series.
Son nuevas, así que tiene que dar cero: si hay alguna, respalda SOLO esas filas y para sin
escribir. No baja ninguna tabla entera (Juan, 29/12/2026: «nada tiene que bajar más de lo
necesario»): con la base en cero no hay nada que respaldar. Los conteos de antes y después
quedan en `datos/respaldos/<fecha>_camarco-gasoil/conteos.json`.

Después de esta carga, las dos series siguen con las demás fuentes (`server._refrescar_interna`).
Para deshacerla: borrar esas dos series de las tres tablas. No existían antes, así que no
se pierde nada.
"""
import json
import datetime as dt
import gzip
import sys
from pathlib import Path

BASE = Path(__file__).parent
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(BASE.parent))
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

import server as S                                   # noqa: E402  (carga el .env)

db = S.db
SERIES = {"camarco_insumos_viales": ("CAMARCO_INSUMOS_VIALES", S.camarco_insumos_viales),
          "gasoil_surtidor": ("GASOIL_SURTIDOR", S.gasoil_surtidor)}
RESPALDOS = BASE.parent / "datos" / "respaldos"
TABLAS = ("series_valores", "series_provisorios", "series_correcciones")


def contar(filas, columnas):
    """(valores, meses provisorios)"""
    return sum(f.get(c) is not None for f in filas for c in columnas), sum(f["PROVISORIO"] for f in filas)


def contar_en_base(tabs) -> dict:
    """{tabla: {serie: filas}}. Baja seis números, no filas."""
    out = {}
    with db._conectar() as cx, cx.cursor() as cur:
        cur.execute("SET TRANSACTION READ ONLY")
        for t in TABLAS:
            cur.execute(f"SELECT serie, count(*) AS n FROM public.{t} WHERE serie = ANY(%s) GROUP BY serie", (list(tabs),))
            hay = {r["serie"]: r["n"] for r in cur.fetchall()}
            out[t] = {s: hay.get(s, 0) for s in tabs}
    return out


def respaldar(destino: Path, conteos: dict) -> None:
    """Solo las filas de estas series, y solo de las tablas donde hay alguna."""
    with db._conectar() as cx, cx.cursor() as cur:
        cur.execute("SET TRANSACTION READ ONLY")
        for t, n in conteos.items():
            if not any(n.values()):
                continue
            with gzip.open(destino / f"{t}.csv.gz", "wb") as f, cur.copy(
                    f"COPY (SELECT * FROM public.{t} WHERE serie = ANY(%s)) TO STDOUT (FORMAT csv, HEADER)", (list(n),)) as c:
                for trozo in c:
                    f.write(trozo)
            print(f"  respaldo de {t}: {sum(n.values())} filas")


def main(args=None) -> int:
    args = sys.argv[1:] if args is None else args
    aplicar = "--aplicar" in args
    pedidas = [a for a in args if not a.startswith("-")] or list(SERIES)
    if set(pedidas) - set(SERIES):
        print("no conozco esa serie. Hay:", ", ".join(SERIES))
        return 1
    tabs = [SERIES[n][0] for n in pedidas]
    acta = None
    if aplicar:
        destino = RESPALDOS / f"{dt.datetime.now():%Y-%m-%d_%H%M%S}_camarco-gasoil"
        destino.mkdir(parents=True)
        acta = {"antes": contar_en_base(tabs)}
        guardar = lambda: (destino / "conteos.json").write_text(json.dumps(acta, indent=1), encoding="utf-8")  # noqa: E731
        guardar()
        print("filas en la base antes:", acta["antes"])
        if any(n for t in acta["antes"].values() for n in t.values()):
            respaldar(destino, acta["antes"])
            print(f"\nPARÉ: ya hay filas de estas series y no se escribió nada. Quedaron respaldadas en {destino}.\n"
                  "Los valores de cada serie entran todos o ninguno: si una carga se cortó, cargar la que falta por su nombre.")
            return 1
    leidas = []
    for nombre in pedidas:
        tab, lector = SERIES[nombre]
        print(f"── {tab}: leyendo la fuente entera…")
        filas, marca = lector.fetch(releer=True)
        n, prov = contar(filas, lector.COLUMNAS_SERIE)
        print(f"  {len(filas)} meses ({filas[0]['FECHA'][:7]} a {filas[-1]['FECHA'][:7]}), {n} valores en "
              f"{len(lector.COLUMNAS_SERIE)} columnas, {prov} meses provisorios")
        leidas.append((tab, lector, filas, marca, n))
    if not aplicar:
        print("\nNo se escribió nada. Para cargar, con el OK de Juan: --aplicar")
        return 0
    for tab, lector, filas, marca, _ in leidas:
        S._guardar_interna(tab, lector.COLUMNAS_SERIE, filas, S.FUENTE_INTERNA[tab])
        lector.anotar(marca)
    acta["despues"] = contar_en_base(tabs)
    acta["esperado"] = {"series_valores": {x[0]: x[4] for x in leidas}, "series_provisorios": {x[0]: len(x[2]) for x in leidas},
                        "series_correcciones": {x[0]: 0 for x in leidas}}
    guardar()
    print("filas en la base después:", acta["despues"], f"\n  acta en {destino}")
    if acta["despues"] != acta["esperado"]:
        print("⚠ NO COINCIDE con lo esperado:", acta["esperado"])
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
