# -*- coding: utf-8 -*-
"""Primera carga de CAMARCO_INSUMOS_VIALES y GASOIL_SURTIDOR (las dos, SOLO USO INTERNO).

    py cargar_camarco_gasoil.py              # lee las fuentes y dice qué cargaría. NO escribe.
    py cargar_camarco_gasoil.py --aplicar    # respalda y carga. Solo con el OK de Juan.
    ... gasoil_surtidor                      # una sola de las dos

Lee las ediciones de CAMARCO desde 2020 (unos 90 PDF: varios minutos) y el tramo de
cada estación en el histórico de Energía. Con --aplicar, antes de escribir deja en
`datos/respaldos/` las tres tablas que toca. Después de esta carga, las dos series
siguen solas con las demás fuentes (`server._refrescar_interna`).

Para deshacerla: borrar esas dos series de series_valores, series_provisorios y
series_correcciones. No existían antes, así que no se pierde nada.
"""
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
TABLAS = ("series_valores", "series_provisorios", "series_correcciones")


def contar(filas, columnas):
    """(valores, meses provisorios)"""
    return sum(f.get(c) is not None for f in filas for c in columnas), sum(f["PROVISORIO"] for f in filas)


def respaldar(destino: Path) -> None:
    destino.mkdir(parents=True)
    with db._conectar() as cx, cx.cursor() as cur:
        cur.execute("SET TRANSACTION READ ONLY")
        for t in TABLAS:
            cur.execute(f"SELECT count(*) AS n FROM public.{t}")
            n = cur.fetchone()["n"]
            with gzip.open(destino / f"{t}.csv.gz", "wb") as f, cur.copy(f"COPY public.{t} TO STDOUT (FORMAT csv, HEADER)") as c:
                for trozo in c:
                    f.write(trozo)
            print(f"  respaldo de {t}: {n} filas")
    print(f"  en {destino}")


def main() -> int:
    aplicar = "--aplicar" in sys.argv
    pedidas = [a for a in sys.argv[1:] if not a.startswith("-")] or list(SERIES)
    if set(pedidas) - set(SERIES):
        print("no conozco esa serie. Hay:", ", ".join(SERIES))
        return 1
    leidas = []
    for nombre in pedidas:
        tab, lector = SERIES[nombre]
        print(f"── {tab}: leyendo la fuente entera…")
        filas, marca = lector.fetch(releer=True)
        n, prov = contar(filas, lector.COLUMNAS_SERIE)
        print(f"  {len(filas)} meses ({filas[0]['FECHA'][:7]} a {filas[-1]['FECHA'][:7]}), {n} valores en "
              f"{len(lector.COLUMNAS_SERIE)} columnas, {prov} meses provisorios")
        leidas.append((tab, lector, filas, marca))
    if not aplicar:
        print("\nNo se escribió nada. Para cargar, con el OK de Juan: --aplicar")
        return 0
    respaldar(BASE.parent / "datos" / "respaldos" / f"{dt.datetime.now():%Y-%m-%d_%H%M%S}_pre-camarco-gasoil")
    for tab, lector, filas, marca in leidas:
        S._guardar_interna(tab, lector.COLUMNAS_SERIE, filas, S.FUENTE_INTERNA[tab])
        lector.anotar(marca)
    return 0


if __name__ == "__main__":
    sys.exit(main())
