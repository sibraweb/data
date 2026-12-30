# -*- coding: utf-8 -*-
"""py pruebas/test_solo_interno.py

Los insumos viales de CAMARCO y el gasoil son SOLO DE USO INTERNO (Juan, 26/09 y 26/12/2026).
Falla si alguna de las dos series llega a la página publicada, al resumen público o a un
exporte. También controla que el refresco no escriba con la serie vacía. Sin base.
"""
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "pruebas"))
import servidor_local  # noqa: E402

INSUMOS = [{"FECHA": "2026-10-31", "GAS_OIL": 1900.0}, {"FECHA": "2026-11-30", "GAS_OIL": 1992.783}]
GASOIL = [{"FECHA": "2026-11-30", "CORRIENTES_G2": 2500.0, "CORRIENTES_G2_ESTACION": 4107.0}]
DATOS = {"CAMARCO_INSUMOS_VIALES": INSUMOS, "GASOIL_SURTIDOR": GASOIL}
S = servidor_local.preparar(DATOS, {"CAMARCO_INSUMOS_VIALES": {"2026-11-30"}})
RASTRO = re.compile(r"CAMARCO_INSUMOS_VIALES|GASOIL_SURTIDOR|camarco_insumos_viales|gasoil_surtidor|api/interno")
leer = lambda ruta: (RAIZ / ruta).read_text(encoding="utf-8")  # noqa: E731


class NadaPublico(unittest.TestCase):
    def test_estan_declaradas_internas(self):
        self.assertEqual(S.SERIES_INTERNAS, {"CAMARCO_INSUMOS_VIALES", "GASOIL_SURTIDOR"})

    def test_fuera_del_resumen_publico(self):
        self.assertFalse(RASTRO.search(repr(S.RESUMEN_SERIES)))

    def test_fuera_de_lo_que_se_publica_y_exporta(self):
        archivos = [p for p in (RAIZ / "publico").iterdir() if p.is_file()]
        archivos += [RAIZ / "api/export_data.py", RAIZ / "api/exportar_drive.py", RAIZ / "shared/sibra-indices-api.js"]
        for p in archivos:
            with self.subTest(archivo=p.name):
                self.assertFalse(RASTRO.search(p.read_text(encoding="utf-8", errors="replace")))

    def test_nada_de_datos_en_git(self):
        import subprocess
        r = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=RAIZ, capture_output=True, text=True, check=True)
        malos = [f for f in r.stdout.splitlines() if re.search(r"(camarco_insumos|gasoil).*\.(csv|json|pdf)$", f, re.I)]
        self.assertEqual(malos, [])


class PaginaPublicada(unittest.TestCase):
    H = leer("index.html")

    def test_las_dos_ventanas_son_internas(self):
        for v in ("camarco", "gasoil"):
            self.assertRegex(self.H, rf"\{{ id: '{v}',[^}}]*soloInterno: true \}}")

    def test_se_sacan_antes_de_dibujar(self):
        arr = self.H[self.H.index("if (MODO_SB) {\n    quitarInternas();"):]
        self.assertLess(arr.index("quitarInternas()"), arr.index("init()"))

    def test_no_se_ofrecen_en_comparar_ni_ajustar(self):
        for nombre in ("CATALOGO", "INDICES_AJUSTE"):
            m = re.search(rf"const {nombre}\b.*?\n\];", self.H, re.S)
            self.assertIsNotNone(m, nombre)
            self.assertFalse(RASTRO.search(m.group(0)), nombre)


class Refresco(unittest.TestCase):
    def correr(self, serie_vacia, filas):
        lector = mock.Mock(COLUMNAS_SERIE=["GAS_OIL"])
        lector.fetch.return_value = (filas, ["m"])
        with mock.patch.object(S.db, "ultima_fecha", lambda t: None if serie_vacia else "2026-10-31"), \
             mock.patch.object(S.db, "corregir_valores_ancha", return_value={"nuevos": 1, "corregidos": 0, "iguales": 0}) as c, \
             mock.patch.object(S.db, "guardar_provisorios", return_value={"nuevos": 1, "cambios": 0}):
            S._refrescar_interna("CAMARCO_INSUMOS_VIALES", lector, "x")
        return lector, c

    def test_la_primera_carga_no_sale_sola(self):
        lector, corregir = self.correr(True, INSUMOS)
        lector.fetch.assert_not_called()
        corregir.assert_not_called()

    def test_guarda_y_despues_anota(self):
        lector, corregir = self.correr(False, INSUMOS)
        corregir.assert_called_once()
        lector.anotar.assert_called_once_with(["m"])

    def test_sin_novedad_no_escribe(self):
        lector, corregir = self.correr(False, [])
        corregir.assert_not_called()
        lector.anotar.assert_not_called()

    def test_si_la_base_falla_no_anota(self):
        lector = mock.Mock(COLUMNAS_SERIE=["GAS_OIL"])
        lector.fetch.return_value = (INSUMOS, ["m"])
        with self.assertRaises(servidor_local.SinBase):
            S._refrescar_interna("CAMARCO_INSUMOS_VIALES", lector, "x")
        lector.anotar.assert_not_called()

    def test_solo_lo_interno_no_republica_el_resumen(self):
        for nuevas, publica in (({"GASOIL_SURTIDOR"}, False), ({"GASOIL_SURTIDOR", "CAC"}, True)):
            with mock.patch.object(S, "SERIES_CON_NUEVOS", nuevas), \
                 mock.patch.object(S.db, "upsert_resumen_publico", return_value=0) as up:
                try:
                    S.publicar_resumen()
                except servidor_local.SinBase:
                    pass
                self.assertEqual(up.called, publica)

    def test_fuentes_antes_de_publicar(self):
        f = list(S.FUENTES_MANUALES)
        for n in ("camarco_insumos_viales", "gasoil_surtidor"):
            self.assertLess(f.index(n), f.index("publicar_resumen"))
            self.assertIn(n, S._SERIE_DE_FUENTE)


class Rutas(unittest.TestCase):
    def test_responden(self):
        c = S.app.test_client()
        d = c.get("/api/interno/camarco").get_json()
        go = next(i for i in d["insumos"] if i["columna"] == "GAS_OIL")
        self.assertEqual([p["provisorio"] for p in go["puntos"]], [False, True])
        g = c.get("/api/interno/gasoil").get_json()
        self.assertEqual(g["series"]["G2"]["Corrientes"][0]["estacion"], 4107)
        self.assertEqual(g["series"]["G3"]["CABA"], [])

    def test_vacias_no_fallan(self):
        with mock.patch.object(S.db, "leer_serie_ancha", lambda t: []), mock.patch.object(S.db, "leer_serie_simple", lambda t: []):
            for r in ("camarco", "gasoil"):
                self.assertEqual(S.app.test_client().get(f"/api/interno/{r}").status_code, 200)


if __name__ == "__main__":
    unittest.main()
