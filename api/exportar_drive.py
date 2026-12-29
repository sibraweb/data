# -*- coding: utf-8 -*-
"""Deja en Drive, como CSV, todo lo de CAMARCO y de INDEC para redeterminacion.

    py api/exportar_drive.py            # todo
    py api/exportar_drive.py --solo cac
    py api/exportar_drive.py --destino "C:\\tmp"

⚠ POR QUE CSV EN DRIVE Y NO SUPABASE. Juan, 13/09/2026: *«por ahora vamos a
poner todo esto de camarco y de indec en csv de drive; luego veremos que usamos
para supabase, en este caso no necesitamos la velocidad de calculo, necesitamos
tener disponible nomas y un manual de como usarlos»*. Va con la convencion de
la casa (bases/datos a H:\\My Drive\\web_sibra) y con la regla de que Supabase
no es para historicos.

⚠ LO QUE YA VIVE EN SUPABASE NO SE MUEVE. `series_valores`, `series_provisorios`
e `indec_op_*` siguen donde estan porque los consume el endpoint de
redeterminacion, que si necesita contestar rapido. Esto es una COPIA para tener
el dato a mano y poder abrirlo en una planilla; la fuente de verdad sigue siendo
la base. Si alguna vez divergen, manda la base.

⚠ SE REESCRIBE EL ARCHIVO ENTERO, no se agrega al final. Un CSV que se appendea
termina con el mismo periodo tres veces y nadie sabe cual vale.
"""
from __future__ import annotations
import os

import argparse
import csv
import datetime as _dt
import io
import json
import sys
from pathlib import Path

BASE = Path(__file__).parent
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(BASE.parent / "scrapers"))

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from dotenv import load_dotenv  # noqa: E402

load_dotenv(BASE.parent / ".env")

import db  # noqa: E402

# `RELEER=1` (o `--todo`): vuelve a abrir los PDF de CAMARCO aunque ya esten leidos.
RELEER = os.environ.get("INDICES_TODO") == "1"


def _leer_csv(ruta: Path) -> list[dict]:
    if not ruta.exists():
        return []
    try:
        with open(ruta, encoding="utf-8-sig", newline="") as fh:
            return list(csv.DictReader(fh, delimiter=";"))
    except Exception:
        return []


DESTINO = Path(os.path.join(os.environ.get("SIBRA_DRIVE", r"H:\My Drive"), r"web_sibra\indices"))


def _escribir(destino: Path, nombre: str, columnas: list[str],
              filas: list[dict]) -> Path:
    """Un CSV con BOM, para que Excel en castellano lo abra bien.

    ⚠ utf-8-sig y no utf-8: sin el BOM, Excel lee los acentos como mojibake y
    el archivo "esta mal" para quien lo abre, aunque el dato este perfecto.
    """
    destino.mkdir(parents=True, exist_ok=True)
    ruta = destino / nombre
    buf = io.StringIO(newline="")
    w = csv.DictWriter(buf, fieldnames=columnas, extrasaction="ignore",
                       delimiter=";")
    w.writeheader()
    w.writerows(filas)
    nuevo = buf.getvalue()
    # ⚠ SI NO CAMBIO, NO SE REESCRIBE (15/12/2026: «si la informacion no cambio, no la
    # releves»). Reescribir el mismo CSV todos los dias lo vuelve a subir a Drive y le
    # cambia la fecha, y quien lo mira cree que hay algo nuevo.
    try:
        if ruta.exists():
            with open(ruta, encoding="utf-8-sig", newline="") as fh:
                if fh.read() == nuevo:
                    print("   %-42s %6d filas · sin cambios, no se reescribe" % (nombre, len(filas)))
                    return ruta
    except Exception:
        pass
    with open(ruta, "w", encoding="utf-8-sig", newline="") as fh:
        fh.write(nuevo)
    print("   %-42s %6d filas" % (nombre, len(filas)))
    return ruta


# ── CAMARCO ─────────────────────────────────────────────────────────────────

def exportar_cargas(destino: Path) -> None:
    """El coeficiente sobre el jornal, item por item. Esto es el 2,15."""
    import camarco_cargas
    # Solo lo nuevo (15/12/2026): un resumen ya leido no se vuelve a bajar. Los que
    # estan en el CSV se conservan tal cual y se suman los nuevos. `RELEER=1` relee todo.
    col_res = ["grupo", "vigencia", "publicado", "coeficiente_pct", "factor",
               "art_cuota_pactada_pct", "art_cuota_mes", "suma_controlada", "fuente"]
    col_det = ["grupo", "vigencia", "publicado", "item", "concepto",
               "incidencia_pct", "clase", "fuente"]
    viejo_res = [] if RELEER else _leer_csv(destino / "camarco_cargas_sociales_coeficiente.csv")
    viejo_det = [] if RELEER else _leer_csv(destino / "camarco_cargas_sociales_items.csv")
    vistas_json = BASE.parent / "datos" / "camarco_cargas_vistas.json"
    vistas = set()
    if not RELEER:
        vistas = {f["fuente"] for f in viejo_res if f.get("fuente")}
        try:
            vistas |= set(json.loads(vistas_json.read_text(encoding="utf-8")))
        except Exception:
            pass
    saltar = set(vistas)
    pubs = camarco_cargas.fetch_cargas_sociales(saltar=saltar, vistas=vistas)
    try:
        vistas_json.parent.mkdir(parents=True, exist_ok=True)
        vistas_json.write_text(json.dumps(sorted(vistas), indent=1), encoding="utf-8")
    except Exception as e:
        print("   (no pude anotar los resumenes vistos: %s)" % e)
    if not pubs and viejo_res:
        print("   cargas sociales: sin datos nuevos (ningun resumen nuevo de CAMARCO; "
              "quedan los %d del CSV)" % len(viejo_res))
        return

    detalle, resumen = [], []
    for p in pubs:
        # control de suma, guardado EN EL CSV: si un dia el PDF cambia de
        # formato y se pierde un item, el archivo lo dice en vez de callarse
        sumandos = [i for i in p["ITEMS"] if i["CLASE"] == "sumando"]
        sub = next((i for i in p["ITEMS"] if i["CLASE"] == "subtotal"), None)
        cierra = ""
        if sub:
            antes = sum(i["INCIDENCIA"] for i in sumandos if i["LETRA"] < sub["LETRA"])
            despues = sum(i["INCIDENCIA"] for i in sumandos if i["LETRA"] > sub["LETRA"])
            ok_sub = abs(antes - sub["INCIDENCIA"]) <= 0.02
            ok_tot = abs(sub["INCIDENCIA"] + despues - p["COEFICIENTE"]) <= 0.02
            cierra = "SI" if (ok_sub and ok_tot) else "NO"
        resumen.append({
            "grupo": p["GRUPO"], "vigencia": p["VIGENCIA"],
            "publicado": p["PUBLICADO"], "coeficiente_pct": p["COEFICIENTE"],
            "factor": round(p["COEFICIENTE"] / 100.0, 6),
            "art_cuota_pactada_pct": p["ART_CUOTA_PACTADA"],
            "art_cuota_mes": p["ART_CUOTA_MES"],
            "suma_controlada": cierra, "fuente": p["FUENTE"],
        })
        for i in p["ITEMS"]:
            detalle.append({
                "grupo": p["GRUPO"], "vigencia": p["VIGENCIA"],
                "publicado": p["PUBLICADO"], "item": i["LETRA"],
                "concepto": i["CONCEPTO"], "incidencia_pct": i["INCIDENCIA"],
                "clase": i["CLASE"], "fuente": p["FUENTE"],
            })

    claves = {(f["grupo"], f["vigencia"]) for f in resumen}
    resumen += [f for f in viejo_res if (f.get("grupo"), f.get("vigencia")) not in claves]
    detalle += [f for f in viejo_det if (f.get("grupo"), f.get("vigencia")) not in claves]
    resumen.sort(key=lambda f: (str(f["grupo"]), str(f["vigencia"])))
    detalle.sort(key=lambda f: (str(f["grupo"]), str(f["vigencia"]), str(f["item"])))
    _escribir(destino, "camarco_cargas_sociales_coeficiente.csv", col_res, resumen)
    _escribir(destino, "camarco_cargas_sociales_items.csv", col_det, detalle)


def exportar_cac(destino: Path) -> None:
    """El indicador CAC con la marca de provisorio de CAMARCO."""
    valores = db.leer_serie_ancha("CAC")
    flags = {}
    try:
        with db._conectar() as cx, cx.cursor() as cur:
            cur.execute("""
                SELECT DISTINCT ON (fecha) fecha, provisorio, foto
                  FROM series_provisorios WHERE serie = 'CAC'
                 ORDER BY fecha, foto DESC""")
            flags = {r["fecha"].isoformat(): r for r in cur.fetchall()}
    except Exception as e:
        print("   (sin flags de provisorio: %s)" % e)

    filas = []
    for v in valores:
        f = v.get("FECHA")
        fl = flags.get(f)
        filas.append({
            "fecha": f,
            "costo_construccion": v.get("COSTO_CONSTRUCCION"),
            "materiales": v.get("MATERIALES"),
            "mano_de_obra": v.get("MANO_DE_OBRA"),
            # ⚠ VACIO NO ES "DEFINITIVO": es que no lo sabemos para ese mes
            "provisorio": ("" if fl is None
                           else ("SI" if fl["provisorio"] else "NO")),
            "flag_leido_el": fl["foto"].isoformat() if fl else "",
        })
    _escribir(destino, "camarco_cac.csv",
              ["fecha", "costo_construccion", "materiales", "mano_de_obra",
               "provisorio", "flag_leido_el"], filas)


def exportar_acuerdos(destino: Path, con_pdf: int = 12) -> None:
    """Los acuerdos salariales con su fecha de publicacion y de firma."""
    import camarco_laboral
    # La fecha de suscripcion sale del PDF del acuerdo, que no cambia: la que ya esta
    # en el CSV se reusa y el PDF no se vuelve a abrir (15/12/2026).
    conocidas = {} if RELEER else {
        f["link"]: f["fecha_suscripcion"]
        for f in _leer_csv(destino / "camarco_acuerdos_salariales.csv")
        if f.get("link") and f.get("fecha_suscripcion")}
    acs = camarco_laboral.fetch_acuerdos(paginas=4, con_pdf=con_pdf, conocidas=conocidas)
    filas = [{
        "fecha_publicacion": a["FECHA_PUBLICACION"],
        "fecha_suscripcion": a["FECHA_SUSCRIPCION"] or "",
        "tipo": a["TIPO"],
        "convenios": ",".join(a["CONVENIOS"]),
        "periodos_que_rige": ",".join(a["PERIODOS"]),
        "titulo": a["TITULO"],
        "link": a["LINK"],
        "pdfs": " | ".join(a["PDFS"]),
    } for a in acs]
    _escribir(destino, "camarco_acuerdos_salariales.csv",
              ["fecha_publicacion", "fecha_suscripcion", "tipo", "convenios",
               "periodos_que_rige", "titulo", "link", "pdfs"], filas)


def exportar_uocra(destino: Path) -> None:
    """Los jornales UOCRA y los conceptos adicionales (aportes, seguro)."""
    filas = []
    for v in db.leer_serie_ancha("UOCRA"):
        fila = {"fecha": v.get("FECHA")}
        for k, x in v.items():
            if k != "FECHA":
                fila[k.lower()] = x
        filas.append(fila)
    cols = ["fecha"] + sorted({k for f in filas for k in f if k != "fecha"})
    _escribir(destino, "uocra_jornales.csv", cols, filas)

    ad = [{
        "concepto_num": a.get("CONCEPTO_NUM"), "titulo": a.get("TITULO"),
        "valor": a.get("VALOR"), "unidad": a.get("UNIDAD"),
        "desde": a.get("DESDE"), "hasta": a.get("HASTA"),
        "acuerdo_ref": a.get("ACUERDO_REF"), "texto": a.get("TEXTO"),
    } for a in db.leer_uocra_adicionales()]
    _escribir(destino, "uocra_adicionales.csv",
              ["concepto_num", "titulo", "valor", "unidad", "desde", "hasta",
               "acuerdo_ref", "texto"], ad)


def exportar_conceptos_931(destino: Path) -> None:
    """La tabla oficial de conceptos del Libro de Sueldos Digital (el F.931).

    Es la tabla contra la que valida ARCA, asi que armar un recibo se vuelve un
    mapeo contra esto en vez de una reconstruccion a partir de blogs.
    """
    import arca_conceptos_sueldo
    cs = arca_conceptos_sueldo.fetch_conceptos()
    _escribir(destino, "arca_conceptos_sueldo_931.csv",
              ["codigo", "codigo_hasta", "descripcion", "tipo", "uso_libre",
               "relevante_construccion"], cs)


def exportar_topes(destino: Path) -> None:
    """Los topes de la base imponible y el SMVM, de la fuente oficial de ARCA.

    ⚠ ESTE ES EL UNICO EXPORT QUE ACUMULA EN VEZ DE REESCRIBIR. La pagina de
    ARCA publica solo los tres meses que la version del aplicativo trae; el
    historico no esta en ningun lado. Si se reescribiera entero como los demas,
    cada corrida borraria los meses anteriores y nunca se podria reproducir una
    liquidacion vieja. Se mergea por `vigencia_desde` y el valor nuevo gana.

    ⚠ Y SI LA PAGINA NO CONTESTA NO SE TOCA EL ARCHIVO: un CSV de topes vacio
    es peor que uno desactualizado, porque el desactualizado al menos dice de
    cuando es.
    """
    import arca_topes
    d = arca_topes.fetch_topes()
    res = ",".join(d["resoluciones"])

    def merge(nombre, cols, clave, nuevas):
        viejas = {}
        ruta = destino / nombre
        if ruta.exists():
            with open(ruta, encoding="utf-8-sig", newline="") as fh:
                for f in csv.DictReader(fh, delimiter=";"):
                    viejas[f[clave]] = f
        for f in nuevas:
            v = viejas.get(f[clave])
            # mismo valor que ya estaba: queda la fila vieja (y su `leido_el`), asi el
            # archivo no cambia todos los dias por la fecha de lectura (15/12/2026)
            if v and all(str(v.get(c, "")) == str(f.get(c, "")) for c in cols if c != "leido_el"):
                continue
            viejas[f[clave]] = f
        filas = [viejas[k] for k in sorted(viejas)]
        _escribir(destino, nombre, cols, filas)

    merge("arca_bases_imponibles.csv",
          ["vigencia_desde", "minima", "maxima", "resoluciones", "leido_el"],
          "vigencia_desde",
          [{"vigencia_desde": b["vigencia_desde"], "minima": b["minima"],
            "maxima": b["maxima"], "resoluciones": res,
            "leido_el": _dt.date.today().isoformat()} for b in d["bases"]])

    merge("arca_smvm.csv",
          ["desde", "hasta", "monto", "resoluciones", "leido_el"], "desde",
          [{"desde": x["desde"], "hasta": x["hasta"], "monto": x["monto"],
            "resoluciones": res, "leido_el": _dt.date.today().isoformat()}
           for x in d["smvm"]])
    print("   (version %s · resoluciones %s)" % (d["url"].split("/")[-1], res))


# ── INDEC ───────────────────────────────────────────────────────────────────

def exportar_indec(destino: Path) -> None:
    """Los 436 indices por insumo, sus valores y el historial de revisiones."""
    consultas = [
        ("indec_op_conceptos.csv",
         ["grupo", "codigo", "origen", "cuadro", "descripcion", "publicacion",
          "clasificacion", "nivel"],
         "SELECT grupo, codigo, origen, cuadro, descripcion, publicacion, "
         "clasificacion, nivel FROM indec_op_conceptos "
         "ORDER BY grupo, codigo, origen, cuadro"),
        ("indec_op_valores.csv",
         ["grupo", "codigo", "origen", "cuadro", "periodo", "indice", "provisorio"],
         "SELECT grupo, codigo, origen, cuadro, periodo, indice, provisorio "
         "FROM indec_op_valores ORDER BY periodo, grupo, codigo"),
        ("indec_op_revisiones.csv",
         ["grupo", "codigo", "origen", "cuadro", "periodo", "foto", "indice",
          "provisorio"],
         "SELECT grupo, codigo, origen, cuadro, periodo, foto, indice, provisorio "
         "FROM indec_op_revisiones ORDER BY periodo, foto, grupo, codigo"),
    ]
    # Auditoría de la base, 29/12/2026 (MESA_DBA § 2.10): las tres tablas se bajaban enteras en cada corrida (~120 mil
    # filas) para ver que el CSV no cambió. Ahora se mira antes la huella de cada tabla (sus contadores de escritura en
    # pg_stat_user_tables, una fila) contra la que quedó anotada al lado del CSV la última vez: si es la misma y el
    # CSV está, no se baja nada. Si cambió (o no hay nota), se exporta como siempre y se anota la huella nueva.
    import json as _json
    nota = destino / ".huellas_indec.json"
    try:
        anotadas = _json.loads(nota.read_text(encoding="utf-8")) if nota.exists() else {}
    except Exception:
        anotadas = {}
    huellas = {}
    try:
        with db._conectar() as cx, cx.cursor() as cur:
            cur.execute("SELECT s.relname AS t, s.n_tup_ins || ':' || s.n_tup_upd || ':' || s.n_tup_del || ':' || "
                        "s.n_live_tup AS h FROM pg_stat_user_tables s WHERE s.schemaname = 'public' AND "
                        "s.relname IN ('indec_op_conceptos', 'indec_op_valores', 'indec_op_revisiones')")
            huellas = {r["t"]: r["h"] for r in cur.fetchall()}
    except Exception as e:
        print("   (sin huella de las tablas del INDEC: se exporta todo; %s)" % type(e).__name__)
    for nombre, cols, sql in consultas:
        tabla = nombre[:-4]
        h = huellas.get(tabla)
        if h and anotadas.get(tabla) == h and (destino / nombre).exists():
            print("   %-42s sin cambios en la base, no se baja" % nombre)
            continue
        with db._conectar() as cx, cx.cursor() as cur:
            cur.execute(sql)
            filas = [{c: (v.isoformat() if hasattr(v, "isoformat") else v)
                      for c, v in r.items()} for r in cur.fetchall()]
        _escribir(destino, nombre, cols, filas)
        if h:
            anotadas[tabla] = h
    if huellas:
        try:
            destino.mkdir(parents=True, exist_ok=True)
            nota.write_text(_json.dumps(anotadas), encoding="utf-8")
        except Exception:
            pass


TAREAS = {
    "cargas": exportar_cargas,
    "topes": exportar_topes,
    "conceptos931": exportar_conceptos_931,
    "cac": exportar_cac,
    "acuerdos": exportar_acuerdos,
    "uocra": exportar_uocra,
    "indec": exportar_indec,
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--destino", default=str(DESTINO))
    ap.add_argument("--solo", choices=sorted(TAREAS), action="append")
    args = ap.parse_args()

    destino = Path(args.destino)
    cuales = args.solo or sorted(TAREAS)
    print("destino: %s" % destino)
    for nombre in cuales:
        print("\n== %s ==" % nombre)
        try:
            TAREAS[nombre](destino)
        except Exception as e:
            # ⚠ una tarea que falla NO frena las otras: si CAMARCO no contesta,
            # los CSV de INDEC igual se escriben y el aviso queda a la vista.
            print("   FALLO: %s: %s" % (type(e).__name__, e))
    print("\nlisto. El manual de como usarlos: MANUAL_REDETERMINACION_Y_MANO_DE_OBRA.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
