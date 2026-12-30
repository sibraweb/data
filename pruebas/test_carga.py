# -*- coding: utf-8 -*-
"""La primera carga y el refresco contra un Postgres DE PRUEBA, vacío y en esta PC.

    PRUEBA_PG=postgresql://postgres@127.0.0.1:55439/postgres  py pruebas/test_carga.py

Sin PRUEBA_PG se saltea. Solo acepta 127.0.0.1 y una base sin tablas nuestras: las crea y las
borra. No lee internet: usa series chicas inventadas.
"""
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RAIZ = Path(__file__).resolve().parent.parent
URL = os.environ.get("PRUEBA_PG", "")
if URL:
    if not re.fullmatch(r"postgresql://[^@/]*@127\.0\.0\.1:\d+/\w+(\?.*)?", URL):
        sys.exit("PRUEBA_PG tiene que ser un Postgres de esta PC (127.0.0.1)")
    os.environ.update(SUPABASE_DB_URL=URL, SIBRA_SCHEDULERS="off")      # antes de importar: pisa el .env
    sys.path[:0] = [str(RAIZ), str(RAIZ / "api")]
    import cargar_camarco_gasoil as C
    S, db = C.S, C.db
    assert os.environ["SUPABASE_DB_URL"] == URL
TABLAS = ("series_valores", "series_provisorios", "series_correcciones")


def sql(q, *a):
    with db._conectar() as cx, cx.cursor() as cur:
        cur.execute(q, a or None)
        return cur.fetchall() if cur.description else None


def lector(columnas, filas):
    return mock.Mock(COLUMNAS_SERIE=columnas, fetch=mock.Mock(side_effect=lambda **k: ([dict(f) for f in filas], ["m"])))


@unittest.skipUnless(URL, "sin PRUEBA_PG")
class Carga(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if any(sql("SELECT to_regclass(%s) AS t", f"public.{t}")[0]["t"] for t in TABLAS):
            raise RuntimeError("la base de prueba ya tiene estas tablas: usar una vacía")
        for a in ("schema_supabase.sql", "schema_series_provisorios.sql", "schema_series_correcciones.sql"):
            t = (RAIZ / a).read_text(encoding="utf-8")
            for q in re.findall(r"CREATE TABLE IF NOT EXISTS series_\w+ \(.*?\n\);", t, re.S):
                sql(q)

    @classmethod
    def tearDownClass(cls):
        for t in TABLAS:
            sql(f"DROP TABLE IF EXISTS {t}")

    def setUp(self):
        for t in TABLAS:
            sql(f"TRUNCATE {t}")
        db._CACHE.clear()
        sql("INSERT INTO series_valores (serie, columna, fecha, valor) VALUES ('CAC','X','2026-11-30',1)")   # ajena
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.ins = [{"FECHA": "2026-10-31", "PROVISORIO": False, "A": 4.404, "B": 10.0},
                    {"FECHA": "2026-11-30", "PROVISORIO": True, "A": 1992.783, "B": 470155635.0}]
        self.gas = [{"FECHA": "2026-11-30", "PROVISORIO": True, "C": 2489.0}]
        self.li, self.lg = lector(["A", "B"], self.ins), lector(["C", "D"], self.gas)
        for p in (mock.patch.object(C, "RESPALDOS", Path(self.dir.name)),
                  mock.patch.dict(C.SERIES, camarco_insumos_viales=("CAMARCO_INSUMOS_VIALES", self.li),
                                  gasoil_surtidor=("GASOIL_SURTIDOR", self.lg))):
            p.start()
            self.addCleanup(p.stop)

    def acta(self):
        return json.loads(next(Path(self.dir.name).glob("*/conteos.json")).read_text(encoding="utf-8"))

    def test_carga_limpia(self):
        self.assertEqual(C.main(["--aplicar"]), 0)
        a = self.acta()
        self.assertEqual(sum(n for t in a["antes"].values() for n in t.values()), 0)
        self.assertEqual(a["despues"], a["esperado"])
        self.assertEqual(a["despues"]["series_valores"], {"CAMARCO_INSUMOS_VIALES": 4, "GASOIL_SURTIDOR": 1})
        self.assertEqual(float(sql("SELECT valor FROM series_valores WHERE columna='A' AND fecha='2026-10-31'")[0]["valor"]), 4.404)
        self.assertEqual(list(Path(self.dir.name).glob("*/*.gz")), [])       # nada que respaldar
        self.li.anotar.assert_called_once()

    def test_sin_aplicar_no_toca_la_base(self):
        with mock.patch.object(db, "_conectar", side_effect=AssertionError("tocó la base")):
            self.assertEqual(C.main([]), 0)

    def test_si_ya_hay_filas_respalda_esas_y_para(self):
        import gzip
        sql("INSERT INTO series_valores (serie, columna, fecha, valor) VALUES ('GASOIL_SURTIDOR','C','2026-11-30',7)")
        self.assertEqual(C.main(["--aplicar"]), 1)
        self.li.fetch.assert_not_called()
        self.assertEqual(sql("SELECT count(*) AS n FROM series_valores")[0]["n"], 2)
        archivos = list(Path(self.dir.name).glob("*/*.gz"))
        self.assertEqual([p.name for p in archivos], ["series_valores.csv.gz"])
        texto = gzip.open(archivos[0], "rt", encoding="utf-8").read()
        self.assertIn("GASOIL_SURTIDOR", texto)
        self.assertNotIn("CAC", texto)

    def test_refresco_corrige_agrega_y_no_baja_la_serie(self):
        C.main(["--aplicar"])
        sql("UPDATE series_provisorios SET foto = foto - 1")      # la carga fue ayer
        self.ins[1].update(A=2000.0, PROVISORIO=False)
        self.ins.append({"FECHA": "2026-12-31", "PROVISORIO": True, "A": 2100.0, "B": 5.0})
        with mock.patch.object(db, "leer_serie_ancha", side_effect=AssertionError("bajó la serie entera")):
            S._refrescar_interna("CAMARCO_INSUMOS_VIALES", self.li, "f")
        c = sql("SELECT valor_anterior, valor_nuevo FROM series_correcciones")
        self.assertEqual([(float(x["valor_anterior"]), float(x["valor_nuevo"])) for x in c], [(1992.783, 2000.0)])
        self.assertEqual(sql("SELECT count(*) AS n FROM series_valores WHERE serie='CAMARCO_INSUMOS_VIALES'")[0]["n"], 6)
        self.assertEqual(db.meses_provisorios("CAMARCO_INSUMOS_VIALES"), {"2026-12-31"})

    def test_da_lo_mismo_que_las_funciones_de_siempre(self):
        sql("INSERT INTO series_valores (serie, columna, fecha, valor) SELECT s, c, f::date, v FROM (VALUES "
            "('A','2026-10-31',4.41),('A','2026-11-30',1992.8)) x(c,f,v), (VALUES ('V1'),('V2')) y(s)")
        sql("INSERT INTO series_provisorios SELECT s, '2026-11-30', '2026-12-01', false FROM (VALUES ('V1'),('V2')) y(s)")
        r = [(valores(s, self.ins, ["A", "B"], "f"), provisorios(s, self.ins)) for s, valores, provisorios in (
            ("V1", db.corregir_valores_ancha, db.guardar_provisorios), ("V2", db.sincronizar_ancha, db.sincronizar_provisorios))]
        self.assertEqual(r[0], r[1])
        for t, orden in (("series_valores", "columna, fecha"), ("series_provisorios", "fecha, foto"), ("series_correcciones", "columna, fecha")):
            q = [[{k: v for k, v in f.items() if k not in ("id", "serie") and not hasattr(v, "hour")}
                  for f in sql(f"SELECT * FROM {t} WHERE serie=%s ORDER BY {orden}", s)] for s in ("V1", "V2")]
            self.assertEqual(q[0], q[1], t)


if __name__ == "__main__":
    unittest.main()
