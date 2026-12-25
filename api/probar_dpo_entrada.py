# -*- coding: utf-8 -*-
"""Prueba de las dos entradas de la planilla de DPO (ventana y correo).

    py api/probar_dpo_entrada.py "ruta\\a\\la planilla de DPO.xls"

No deja nada en la base ni en C:\\SIBRA: el registro de planillas va a una
carpeta temporal y la escritura real se hace dentro de una transacción que se
deshace al final. No lee Gmail (el job corre con --prueba).

1. Ventana (server.py, cliente de prueba de Flask): Revisar → simulada; Cargar
   → cargada; subirla otra vez → «ya se cargó».
2. Job de correo con --prueba --simulado: el mismo adjunto en dos correos se
   lee una vez.
3. Escritura real en transacción: un mes nuevo sintético (el último × 1,05)
   queda en dpo_valores con su mes; cargar la misma planilla otra vez escribe 0.
"""
import io
import os
import subprocess
import sys
import tempfile
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

BASE = Path(__file__).parent
TMP = Path(tempfile.mkdtemp(prefix="dpo_prueba_"))
os.environ["SIBRA_DPO_DIR"] = str(TMP)
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(BASE.parent / "scrapers"))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(BASE.parent / ".env")

fallas = []


def ok(cond, texto):
    print(("  ✓ " if cond else "  ✗ ") + texto)
    if not cond:
        fallas.append(texto)


def main(archivo: Path) -> int:
    contenido = archivo.read_bytes()

    print("1. Ventana")
    import server
    c = server.app.test_client()
    r = c.post("/api/obra-publica/dpo/revisar",
               data={"archivo": (io.BytesIO(contenido), archivo.name), "foto": "2026-12-25"},
               content_type="multipart/form-data").get_json()
    ok(r["estado"] == "simulada", f"Revisar: {r['estado']} · {r.get('nuevos')} nuevos, "
                                  f"{r.get('corregidos')} corregidos · {r.get('mensaje', '')}")
    r2 = c.post("/api/obra-publica/dpo/cargar", json={"sha": r["sha"], "foto": r.get("foto")}).get_json()
    ok(r2["estado"] == "cargada", f"Cargar: {r2['estado']} · {r2.get('nuevos')} nuevos")
    r3 = c.post("/api/obra-publica/dpo/revisar",
                data={"archivo": (io.BytesIO(contenido), "otro nombre.xls")},
                content_type="multipart/form-data").get_json()
    ok(r3["estado"] == "ya_cargada", f"Subirla otra vez (otro nombre): {r3['estado']}")
    malo = c.post("/api/obra-publica/dpo/revisar",
                  data={"archivo": (io.BytesIO(b"no soy un excel"), "x.xls")},
                  content_type="multipart/form-data")
    ok(malo.status_code == 400, f"Un archivo que no es la planilla: {malo.get_json()['mensaje'][:70]}")

    print("2. Job de correo (--prueba --simulado, carpeta vacía)")
    import shutil
    shutil.rmtree(TMP)
    p = subprocess.run([sys.executable, str(BASE / "dpo_correo.py"), f"--prueba={archivo}", "--simulado"],
                       capture_output=True, text=True, encoding="utf-8", env=os.environ)
    print("    " + p.stdout.strip().replace("\n", "\n    "))
    ok("SIMULADO" in p.stdout and "no se carga dos veces" in p.stdout,
       "simulada una vez, el segundo correo con el mismo archivo no se lee")

    print("3. Escritura real dentro de una transacción que se deshace")
    import cargar_dpo
    import db
    import dpo_items
    filas, _ = dpo_items.leer(contenido)
    ultimo = max(f["periodo"] for f in filas)
    a, m = int(ultimo[:4]), int(ultimo[5:7])
    nuevo = f"{a + (m == 12)}-{m % 12 + 1:02d}-01"
    extra = [dict(f, periodo=nuevo, precio=f["precio"] * 1.05 if f["precio"] is not None else None)
             for f in filas if f["periodo"] == ultimo]

    real = db._conectar()

    class _SinCommit:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def commit(self):
            pass

        def rollback(self):
            pass

        def cursor(self):
            return real.cursor()

    original = db._conectar
    db._conectar = lambda: _SinCommit()
    try:
        r4 = cargar_dpo.guardar(filas + extra, "2026-12-25", set())
        ok(r4["nuevos"] == len(extra) and r4["meses_nuevos"] == [nuevo[:7]],
           f"mes nuevo {nuevo[:7]}: {r4['nuevos']} valores nuevos")
        with real.cursor() as cur:
            cur.execute("SELECT precio FROM dpo_valores WHERE grupo='DPO_ITEMS' AND codigo='3116' AND periodo=%s",
                        (nuevo,))
            fila = cur.fetchone()
            esperado = next((f["precio"] for f in extra if f["codigo"] == "3116"), None)
            ok(fila is not None and esperado is not None and abs(float(fila["precio"]) - esperado) < 1e-6,
               f"3116 en {nuevo[:7]}: {fila and fila['precio']} (esperado {esperado})")
            cur.execute("SELECT count(*) n FROM dpo_valores WHERE periodo=%s", (nuevo,))
            n1 = cur.fetchone()["n"]
        r5 = cargar_dpo.guardar(filas + extra, "2026-12-26", set())
        with real.cursor() as cur:
            cur.execute("SELECT count(*) n FROM dpo_valores WHERE periodo=%s", (nuevo,))
            n2 = cur.fetchone()["n"]
        ok(r5["nuevos"] == 0 and r5["corregidos"] == 0 and n1 == n2,
           f"la misma planilla otra vez: {r5['nuevos']} nuevos, {r5['corregidos']} corregidos, "
           f"{n2} filas del mes (antes {n1})")
    finally:
        db._conectar = original
        real.rollback()
        real.close()
    with original() as cx, cx.cursor() as cur:
        cur.execute("SELECT count(*) n FROM dpo_valores WHERE periodo=%s", (nuevo,))
        ok(cur.fetchone()["n"] == 0, f"después del rollback la base no tiene {nuevo[:7]}")

    print("\n" + ("TODO BIEN" if not fallas else f"{len(fallas)} FALLAS"))
    return 1 if fallas else 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        raise SystemExit(2)
    raise SystemExit(main(Path(sys.argv[1])))
