# -*- coding: utf-8 -*-
"""py pruebas/test_camarco_gasoil.py

Los lectores de insumos viales y gasoil. Sin internet y sin base. La clase `Datos` controla
lo leído de verdad y necesita `datos/camarco_gasoil/`, que no está en git: si falta, se saltea.
"""
import datetime as dt
import sys
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
from scrapers import camarco_insumos_viales as iv  # noqa: E402
from scrapers import gasoil_surtidor as ge  # noqa: E402

DATOS = RAIZ / "datos" / "camarco_gasoil"
D = lambda s: dt.datetime.strptime(s, "%Y-%m-%d")  # noqa: E731


class Promedio(unittest.TestCase):
    def test_pondera_por_dias(self):
        # 10 días a 100 y 20 a 130 en abril
        m = ge.mensual({D("2026-04-01"): 100.0, D("2026-04-11"): 130.0, D("2026-05-03"): 140.0})
        self.assertEqual([(x["periodo"], x["precio"]) for x in m], [("2026-04", 120.0)])

    def test_mes_incompleto_no_sale(self):
        self.assertEqual(ge.mensual({D("2026-04-02"): 100.0, D("2026-04-20"): 110.0}), [])

    def test_ultimo_dia_alcanza(self):
        m = ge.mensual({D("2026-04-01"): 100.0, D("2026-04-30"): 130.0})
        self.assertEqual(m[0]["precio"], 101.0)
        self.assertEqual(m[0]["provisorio"], 0)

    def test_dos_cargas_el_mismo_dia_vale_la_ultima(self):
        ev = {D("2026-04-01"): 50.0, D("2026-04-01") + dt.timedelta(hours=9): 100.0, D("2026-05-01"): 100.0}
        self.assertEqual(ge.mensual(ev)[0]["precio"], 100.0)

    def test_confirmacion_del_vigente(self):
        ev = {D("2026-10-01"): 100.0}
        corte = dt.date(2026, 12, 16)
        self.assertIsNone(ge.confirmado_hasta(ev, ev, corte))                              # 76 días sin cargar
        self.assertEqual(ge.confirmado_hasta(ev, ev, corte, dt.date(2026, 10, 26)), corte)  # cargó el otro grado
        self.assertIsNone(ge.confirmado_hasta(ev, {D("2026-10-05"): 120.0}, corte, corte))  # no es la misma carga
        m = ge.mensual(ev, corte)
        self.assertEqual([(x["periodo"], x["provisorio"]) for x in m], [("2026-10", 1), ("2026-11", 1)])


class Atipicos(unittest.TestCase):
    def test_ceros(self):
        ok, mal = ge.sacar_atipicos({D("2026-01-01"): 0.0, D("2026-01-02"): 100.0})
        self.assertEqual((list(ok.values()), len(mal)), ([100.0], 1))

    def test_pico_aislado(self):
        ok, mal = ge.sacar_atipicos({D("2025-03-01"): 1643.0, D("2025-04-02"): 669.0, D("2025-04-03"): 1669.0})
        self.assertEqual(len(ok), 2)
        self.assertIn("pico", mal[0]["motivo"])

    def test_suba_que_se_sostiene_queda(self):
        ev = {D("2023-12-01"): 430.0, D("2023-12-13"): 700.0, D("2023-12-20"): 720.0}
        self.assertEqual(ge.sacar_atipicos(ev), (ev, []))


class Archivo(unittest.TestCase):
    def test_clave_de_orden(self):
        self.assertEqual(ge.nz("Estación Lima S.R.L."), "ESTACIONLIMASRL")

    def test_biseccion(self):
        emp = sorted((f"EMPRESA {i:05d}" for i in range(8000)), key=ge.nz)
        lin = [f'{i},"{e}","CALLE, {i}",L,P,1,Gas Oil Grado 2,2,Diurno,1.0,01/01/2020 00:00,4,X'.encode()
               for i, e in enumerate(emp)]
        b = b"\n".join(lin)
        for busco in (0, 1, 3999, 7990, 7999):
            a = ge.bisecar(lambda x, y: b[x:y + 1], len(b), ge.nz(emp[busco]), paso=3000, muestra=600)
            pos = b.index(f'"{emp[busco]}"'.encode())
            self.assertLessEqual(a, pos)
            self.assertLess(pos - a, 7000)

    def test_numeros_municipales(self):
        self.assertEqual([ge.numero_muni(x) for x in ("17,90", "1565,28", "1.565,28", "NULL", "")],
                         [17.9, 1565.28, 1565.28, None, None])

    def test_fechas(self):
        self.assertEqual(ge.fecha_hora("23/11/2020 00:00"), dt.datetime(2020, 11, 23))
        self.assertEqual(ge.fecha_hora("2026-11-02 13:23:00").day, 2)


def pal(x, y, t, ancho=30):
    return (x, y, x + ancho, y + 8, t)


class PdfVial(unittest.TestCase):
    CAB = [pal(20, 10, "DETALLE")] + [pal(200 + 60 * i, 10, m) for i, m in enumerate(("ene-26", "feb-26", "mar-26"))]

    def test_fila_con_hueco_no_se_corre(self):
        d = iv.leer_pagina(self.CAB + [pal(20, 30, "GAS"), pal(52, 30, "OIL"), pal(200, 30, "1.427,769"),
                                       pal(320, 30, "1.792,259")], [])
        self.assertEqual([(x["periodo"], x["valor"]) for x in d], [("2026-01", 1427.769), ("2026-03", 1792.259)])

    def test_provisorio_y_nota(self):
        cab = [pal(20, 10, "DETALLE"), pal(200, 10, "oct-26"), pal(232, 10, "(*)", 8), pal(260, 10, "nov-26")]
        d = iv.leer_pagina(cab + [pal(20, 30, "GAS"), pal(52, 30, "OIL"), pal(200, 30, "900000*"), pal(260, 30, "5,1")], [])
        self.assertEqual([(x["valor"], x["provisorio"]) for x in d], [(900000.0, True), (5.1, False)])

    def test_anio_mal_escrito(self):
        av = []
        cab = [pal(200, 10, "dic-26"), pal(260, 10, "ene-26")]
        d = iv.leer_pagina(cab + [pal(20, 30, "IVA"), pal(200, 30, "21,00%"), pal(260, 30, "21,00%")], av)
        self.assertEqual([x["periodo"] for x in d], ["2026-12", "2027-01"])
        self.assertEqual(len(av), 1)

    def test_meses_salteados_es_error(self):
        with self.assertRaises(ValueError):
            iv.leer_pagina([pal(200, 10, "ene-26"), pal(260, 10, "mar-26")], [])

    def test_empalme_por_edicion_y_no_por_fecha(self):
        x = lambda p, v: {"periodo": p, "columna": "GAS_OIL", "valor": v, "provisorio": False}  # noqa: E731
        f, c = iv.empalmar([("2025-03-31T10", "u/ene-resubida", [x("2025-01", 1.0)]),
                            ("2025-03-31T09", "u/feb", [x("2025-01", 2.0), x("2025-02", 3.0)])])
        self.assertEqual([v["valor"] for v in f], [2.0, 3.0])
        self.assertEqual(len(c), 1)

    def test_numero_raro(self):
        self.assertEqual(iv.numero("1037370,00"), 1037370.0)
        with self.assertRaises(ValueError):
            iv.numero("1.23.456")

    def test_numero_partido_por_pdfplumber(self):
        f = [(10, 5, 13, 10, "1"), (13.1, 5, 40, 10, ".408,9662"), (60, 5, 80, 10, "21,5")]
        self.assertEqual([x[4] for x in iv.unir_pegados(f)], ["1.408,9662", "21,5"])

    def test_edicion_vieja_resubida_se_descarta(self):
        e = lambda f, p: (f, f"u/{p}", [{"periodo": p}])  # noqa: E731
        ed = [e("2026-12-02", "2021-03"), e("2026-12-01", "2026-11"), e("2026-11-01", "2026-10")]
        self.assertEqual([x[2][0]["periodo"] for x in iv.recientes(ed)], ["2026-11", "2026-10"])

    def test_renglon_que_falta_frena(self):
        fila = {"FECHA": "2026-11-30", "PROVISORIO": False} | {c: 1.0 for c in iv.COLUMNAS_SERIE}
        iv.controlar([fila])
        del fila["GAS_OIL"]
        with self.assertRaises(RuntimeError):
            iv.controlar([fila])


class Ciudad(unittest.TestCase):
    def test_respaldo_no_reescala_ni_estira(self):
        s = ge.elegir([(1, {"2026-01": 100.0, "2026-02": 110.0}), (2, {"2025-12": 90.0, "2026-02": 200.0, "2026-03": 210.0})])
        self.assertEqual(s, {"2026-01": (100.0, 1), "2026-02": (110.0, 1), "2026-03": (210.0, 2)})

    def test_cambio_de_estacion_o_mes_faltante_corta(self):
        filas = [{"FECHA": f, "X": v, "X_ESTACION": e} for f, v, e in (
            ("2025-12-31", 100.0, 1), ("2026-01-31", 105.0, 1), ("2026-02-28", 200.0, 2), ("2026-04-30", 210.0, 2))]
        p = ge.puntos(filas, "X", {"2026-04-30"})
        self.assertEqual([x["variacion"] for x in p], [None, 5.0, None, None])
        self.assertEqual([x["tramo"] for x in p], [1, 1, 2, 3])
        self.assertEqual([x["indice"] for x in p], [100.0, 105.0, 100.0, 100.0])
        self.assertEqual([x["provisorio"] for x in p], [False, False, False, True])

    def test_formosa_enero_2021(self):
        # las cinco cargas de Alabert, rutas 11 y 81: (4x67,24 + 7x69,79 + 4x70,45 + 9x74,67 + 7x75,83) / 31
        ev = {D("2021-01-01"): 67.24, D("2021-01-05"): 69.79, D("2021-01-12"): 70.45, D("2021-01-16"): 74.67,
              D("2021-01-25"): 75.83, D("2021-02-01"): 76.0}
        self.assertEqual(ge.mensual(ev)[0]["precio"], 72.33)


@unittest.skipUnless(DATOS.exists(), "sin datos/camarco_gasoil")
class Datos(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        E = DATOS / "energia"
        leer = lambda n: (E / f"{n}.csv").read_text("utf8", "replace").lstrip("\ufeff")  # noqa: E731
        cls.filas = ge.armar({e[0]: leer(e[0]) for e in ge.ESTACIONES}, leer("vigente"), leer("municipal"), dt.date(2026, 12, 16))
        cls.g = {f["FECHA"][:7]: f for f in cls.filas}

    def test_valores_de_control(self):
        for ciudad, vs in {"CORRIENTES": (56.92, 72.43, 2404.50), "RESISTENCIA": (57.26, 72.49, 2363.20),
                           "POSADAS": (58.66, 69.50, 2427.80), "FORMOSA": (56.63, 72.33, 2399.30),
                           "CABA": (53.25, 68.65, 2229.00)}.items():
            for p, v in zip(("2020-08", "2021-01", "2026-09"), vs):
                with self.subTest(ciudad=ciudad, periodo=p):
                    self.assertEqual(self.g[p][f"{ciudad}_G2"], v)

    def test_formosa_es_una_sola_estacion(self):
        self.assertEqual({f["FORMOSA_G2_ESTACION"] for f in self.filas if "FORMOSA_G2" in f}, {3464})
        self.assertEqual(ge.FUENTES[3464]["bandera"], "Axion")

    def test_un_pdf_entero(self):
        d, avisos = iv.leer_pdf((DATOS / "pdf" / "2026-12_Noviembre-2026.pdf").read_bytes())
        self.assertEqual({x["columna"] for x in d}, set(iv.COLUMNAS))
        g = {x["periodo"]: (x["valor"], x["provisorio"]) for x in d if x["columna"] == "GAS_OIL"}
        self.assertEqual((g["2026-09"], g["2026-11"]), ((1861.798, True), (1992.783, True)))


if __name__ == "__main__":
    unittest.main()
