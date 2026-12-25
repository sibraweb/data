# -*- coding: utf-8 -*-
"""Carga el histórico de precios de DPO en Supabase (tablas de schema_dpo.sql).

    py api/cargar_dpo.py archivo.xls --solo-leer      # no escribe: dice qué traería
    py api/cargar_dpo.py archivo.xls                  # carga (foto = hoy)
    py api/cargar_dpo.py archivo.xls --foto=2026-12-22
    py api/cargar_dpo.py archivo.xls --aceptar=3114,0769   # ver «descripción cambiada»
    py api/cargar_dpo.py archivo.xls --codigos=3116,8009   # muestra la serie de esos códigos

La planilla no se baja: Juan la pide a DPO (Juan, 22/12/2026: «el formato es
este»). Cada planilla nueva trae toda la historia otra vez, así que la carga
deja la base igual a la última planilla escribiendo solo lo que cambió, y
guarda en `dpo_revisiones` lo que DPO corrigió hacia atrás.

⚠ DESCRIPCIÓN CAMBIADA = no se carga ese código. Si DPO reusó un número para
otro trabajo (el 3114 pasa de «Bloques de cemento» a «Tabique de Durlock»),
pisar la serie vieja mezclaría dos trabajos en una misma redeterminación. El
código queda como estaba y se avisa; se carga solo si se lo nombra en
--aceptar después de mirarlo. Un cambio de espacios o mayúsculas no cuenta.

⚠ Las planillas se cargan en orden: el delta se calcula contra la última foto
anterior. Si ya hay una foto posterior, avisa y no escribe nada.
"""
import datetime as dt
import sys
import unicodedata
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

BASE = Path(__file__).parent
RAIZ = BASE.parent
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(RAIZ / "scrapers"))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(RAIZ / ".env")

import dpo_items  # noqa: E402

TOL = 1e-9


def _norm(t: str) -> str:
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode()
    return " ".join(t.lower().split())


def _igual(a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    # Relativa: la base guarda 15 cifras y un precio de $ 2.064.466,1053080715
    # vuelve como ...10530807. Con tolerancia absoluta, la misma planilla
    # cargada dos veces daba «29 corregidos por DPO» que no existían.
    a, b = float(a), float(b)
    return abs(a - b) <= TOL * max(1.0, abs(a), abs(b))


def resumen(filas: list[dict]) -> list[str]:
    out = []
    for g in (dpo_items.GRUPO_ITEMS, dpo_items.GRUPO_MATERIALES):
        fg = [f for f in filas if f["grupo"] == g]
        if not fg:
            out.append(f"{g}: nada")
            continue
        per = sorted({f["periodo"] for f in fg})
        cods = {f["codigo"] for f in fg}
        sin = sum(1 for f in fg if f["precio"] is None)
        ult = [f for f in fg if f["periodo"] == per[-1]]
        con_ult = sum(1 for f in ult if f["precio"] is not None)
        out.append(f"{g}: {len(cods)} códigos · {per[0][:7]} → {per[-1][:7]} "
                   f"({len(per)} meses) · {len(fg)} valores, {sin} sin precio · "
                   f"último mes con precio en {con_ult} de {len(ult)}")
    return out


def descripciones_cambiadas(cur, conceptos: list[dict]) -> list[dict]:
    cur.execute("SELECT grupo, codigo, descripcion FROM dpo_conceptos")
    previo = {(r["grupo"], r["codigo"]): r["descripcion"] for r in cur.fetchall()}
    out = []
    for c in conceptos:
        ant = previo.get((c["grupo"], c["codigo"]))
        if ant is not None and _norm(ant) != _norm(c["descripcion"]):
            out.append({**c, "antes": ant})
    return out


def conceptos_a_escribir(cur, conceptos: list[dict]) -> list[dict]:
    """Solo los códigos nuevos o con descripción, unidad o rubro distintos: la
    misma planilla cargada dos veces no toca nada (ni la foto)."""
    cur.execute("SELECT grupo, codigo, descripcion, unidad, rubro FROM dpo_conceptos")
    previo = {(r["grupo"], r["codigo"]): (r["descripcion"], r["unidad"] or "", r["rubro"] or "")
              for r in cur.fetchall()}
    return [c for c in conceptos
            if previo.get((c["grupo"], c["codigo"])) != (c["descripcion"], c["unidad"] or "", c["rubro"] or "")]


def guardar(filas: list[dict], foto: str, aceptar: set[str], escribir: bool = True,
            solo_nuevos: bool = False) -> dict:
    """Deja la base igual a la planilla escribiendo solo lo que cambió.

    `escribir=False` = SIMULADO: lee la base, cuenta lo que entraría y no
    escribe nada (la ventana lo muestra antes de confirmar; el job de correo
    lo usa con --simulado).
    `solo_nuevos=True` = solo entran los meses que la base no tiene; lo que la
    planilla corrige hacia atrás queda RETENIDO y se avisa. Lo usa el correo:
    a la casilla le puede escribir cualquiera, y un precio viejo cambiado
    mueve redeterminaciones ya firmadas. Eso se carga desde la ventana, con
    una persona mirándolo (25/12/2026)."""
    import db  # se importa acá: --solo-leer no necesita la base ni el .env

    conceptos = dpo_items.conceptos(filas)
    with db._conectar() as cx, cx.cursor() as cur:
        cur.execute("SELECT max(foto) f FROM dpo_revisiones")
        ultima = cur.fetchone()["f"]
        if ultima and ultima.isoformat() > foto:
            return {"error": f"ya hay una planilla con foto {ultima} posterior a {foto}: "
                             "se cargan en orden; no se escribió nada"}

        cambiadas = descripciones_cambiadas(cur, conceptos)
        bloqueados = {(c["grupo"], c["codigo"]) for c in cambiadas if c["codigo"] not in aceptar}
        filas = [f for f in filas if (f["grupo"], f["codigo"]) not in bloqueados]
        conceptos = [c for c in conceptos if (c["grupo"], c["codigo"]) not in bloqueados]

        # De a páginas: leer las 266.000 filas en un solo SELECT cortaba la
        # conexión SSL (medido el 22/12/2026, en la segunda carga de la de 2020).
        actual, ultima_clave = {}, ("", "", dt.date(1900, 1, 1))
        while True:
            cur.execute(
                """SELECT grupo, codigo, periodo, precio, nota FROM dpo_valores
                    WHERE (grupo, codigo, periodo) > (%s, %s, %s)
                    ORDER BY grupo, codigo, periodo LIMIT 20000""", ultima_clave)
            pagina = cur.fetchall()
            if not pagina:
                break
            for r in pagina:
                actual[(r["grupo"], r["codigo"], r["periodo"].isoformat())] = (r["precio"], r["nota"])
            u = pagina[-1]
            ultima_clave = (u["grupo"], u["codigo"], u["periodo"])
        nuevos, corregidos, retenidos, a_escribir = 0, 0, 0, []
        meses_nuevos: set[str] = set()
        for f in filas:
            clave = (f["grupo"], f["codigo"], f["periodo"])
            prev = actual.get(clave)
            if prev is None:
                nuevos += 1
                meses_nuevos.add(f["periodo"][:7])
            elif _igual(prev[0], f["precio"]) and prev[1] == f["nota"]:
                continue
            elif solo_nuevos:
                retenidos += 1
                continue
            else:
                corregidos += 1
            a_escribir.append({**f, "foto": foto})

        conceptos = conceptos_a_escribir(cur, conceptos)
        resultado = {"nuevos": nuevos, "corregidos": corregidos, "retenidos": retenidos,
                     "meses_nuevos": sorted(meses_nuevos), "conceptos": len(conceptos),
                     "cambiadas": cambiadas, "bloqueados": sorted(bloqueados),
                     "simulado": not escribir}
        if not escribir:
            cx.rollback()
            return resultado
        for c in conceptos:
            c["foto"] = foto
        cur.executemany(
            """INSERT INTO dpo_conceptos (grupo, codigo, descripcion, unidad, rubro, foto)
               VALUES (%(grupo)s, %(codigo)s, %(descripcion)s, %(unidad)s, %(rubro)s, %(foto)s)
               ON CONFLICT (grupo, codigo) DO UPDATE SET
                   descripcion = EXCLUDED.descripcion, unidad = EXCLUDED.unidad,
                   rubro = EXCLUDED.rubro, foto = EXCLUDED.foto""",
            conceptos,
        )
        # De a lotes: un executemany de cientos de miles de filas corta la
        # conexión SSL (lo mismo que en cargar_indec_op.py).
        for i in range(0, len(a_escribir), 5000):
            lote = a_escribir[i:i + 5000]
            cur.executemany(
                """INSERT INTO dpo_revisiones (grupo, codigo, periodo, foto, precio, nota)
                   VALUES (%(grupo)s, %(codigo)s, %(periodo)s, %(foto)s, %(precio)s, %(nota)s)
                   ON CONFLICT DO NOTHING""", lote)
            cur.executemany(
                """INSERT INTO dpo_valores (grupo, codigo, periodo, precio, nota, foto)
                   VALUES (%(grupo)s, %(codigo)s, %(periodo)s, %(precio)s, %(nota)s, %(foto)s)
                   ON CONFLICT (grupo, codigo, periodo) DO UPDATE SET
                       precio = EXCLUDED.precio, nota = EXCLUDED.nota, foto = EXCLUDED.foto""",
                lote)
            cx.commit()
        cx.commit()
    return resultado


def main() -> int:
    args = sys.argv[1:]
    solo_leer = "--solo-leer" in args
    foto = next((a.split("=", 1)[1] for a in args if a.startswith("--foto=")),
                dt.date.today().isoformat())
    aceptar = set(next((a.split("=", 1)[1] for a in args if a.startswith("--aceptar=")), "").split(",")) - {""}
    ver = [c for c in next((a.split("=", 1)[1] for a in args if a.startswith("--codigos=")), "").split(",") if c]
    archivo = next((a for a in args if not a.startswith("--")), None)
    if not archivo:
        print(__doc__)
        return 2

    filas, avisos = dpo_items.leer(Path(archivo).read_bytes())
    if not filas:
        print("ERROR: la planilla no devolvió ninguna fila — cambió el formato")
        for a in avisos:
            print("  ⚠", a)
        return 1
    for linea in resumen(filas):
        print(linea)
    for a in avisos:
        print("  ⚠", a)
    for c in ver:
        serie = [f for f in filas if f["codigo"] == c]
        if not serie:
            print(f"\n{c}: no está en la planilla")
            continue
        print(f"\n{c} · {serie[0]['descripcion']} ({serie[0]['unidad']})")
        for f in serie[-6:]:
            print(f"   {f['periodo'][:7]}  {f['precio'] if f['precio'] is not None else '— ' + f['nota']}")

    if solo_leer:
        print("\n--solo-leer: no se escribió nada")
        return 0

    r = guardar(filas, foto, aceptar)
    if "error" in r:
        print("⚠", r["error"])
        return 1
    for c in r["cambiadas"]:
        estado = "cargado (--aceptar)" if c["codigo"] in aceptar else "NO se cargó"
        print(f"⚠ {c['grupo']} {c['codigo']}: la descripción cambió "
              f"«{c['antes']}» → «{c['descripcion']}» — {estado}")
    print(f"\nfoto {foto}: {r['nuevos']} valores nuevos · {r['corregidos']} corregidos por DPO · "
          f"{r['conceptos']} códigos")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
