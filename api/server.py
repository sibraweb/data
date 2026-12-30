"""
Indices - API Server (Flask)

Mismo patrón que sibra-obra-repo/api/server.py: Flask + gspread (OAuth
desktop) + caché en memoria 90s + APScheduler para refrescar las fuentes
automáticas. Sirve también el frontend estático (index.html).

Fuentes, agrupadas por cadencia real (no por cómo las publica cada
organismo — varias de estas se "publican" a diario pero en el fondo
dependen de un único dato mensual, ver notas de cada grupo):

  DIARIO (mercado — cambian de verdad día a día):
    DOLAR, CAUCION, RIESGO_PAIS, MERVAL, BADLAR, TAMAR, BAIBAR, DEPOSITOS_30D,
    USO_JUSTICIA, TM20, ADELANTOS_GRANDES,
    ADELANTOS_CTA_CTE, PRESTAMOS_PERSONALES, TIM

  MENSUAL, ~día 18 (derivan todas de un único dato mensual — IPC o RIPTE —
  aunque el BCRA las publique "a diario" por interpolación; pedirlas más
  seguido no trae información nueva, y el día 18 da margen a que INDEC ya
  haya publicado el IPC del mes, que suele salir ~14-15):
    CER, UVA, UVI, ICL, INFLACION_INDEC

  SEMANAL (se publican de forma irregular — hay que "pescarlas" sin
  castigar el sitio de origen con requests):
    RIPTE, REM, UOCRA, CAC

  MATERIALES       -> COTIZACIONES de sibra-obra-repo (Sheet ya existente),
                       filtrado por ID_PROVEEDOR — no se reingesta nada,
                       ese pipeline (mail -> parser -> Sheet) ya corre en Obra.
"""

from __future__ import annotations

import datetime as dt
import csv
import os
import sys
from pathlib import Path

from apscheduler.schedulers.background import BackgroundScheduler
from dotenv import load_dotenv
from flask import Flask, jsonify, request, send_from_directory

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cargar_indec_op
import db
import descuento_certificados as dcert
import sheets
from ajuste import ajustar
from proyeccion import estimar_modelo, proyectar
from rem_estimaciones import construir_curva_mensual, resumen_por_anio
from rem_historial import CANTIDAD as REM_HISTORIAL_N, armar_publicacion, fechas_publicaciones
from resumen import resumen_serie
from resumen import variacion as calcular_variacion
from scrapers import (apymeco, argentinadatos, bcra, bcra_rem, bna_cotizaciones, camarco, camarco_insumos_viales, camarco_vial, casas_particulares, cauciones, comercio, cpi_usa,
                      dolares, gasoil_surtidor, icc, indec_obra_publica, investing, mav, ripte,
                      salarios, salarios_sector, smvm, tim, uocra, yahoo)

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent
app = Flask(__name__, static_folder=None)
# Sin CORS (29/12/2026, especialista): todo entra por la puerta (/_indices) o por 127.0.0.1 desde Obra y los jobs. Con
# CORS abierto, una página cualquiera abierta en la dedicada podía pegarle al 8100 y refrescar o cargar.
HOSTS_OK = {"127.0.0.1", "localhost"}


@app.before_request
def _solo_de_esta_pc():
    host = (request.host or "").rsplit(":", 1)[0].strip("[]").lower()
    if host not in HOSTS_OK:                       # DNS rebinding: otro nombre que apunta a 127.0.0.1
        return jsonify({"detail": "Host no permitido."}), 403
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        # lo legítimo: la página por la puerta (mismo sitio, la puerta ya controló CSRF) u Obra y los jobs (sin Origin).
        # Una página de otro sitio abierta en la dedicada manda «cross-site», y el navegador no deja cambiarlo.
        sitio = request.headers.get("Sec-Fetch-Site", "")
        if sitio in ("cross-site", "same-site") or (request.headers.get("Origin") and sitio != "same-origin"):
            return jsonify({"detail": "Pedido de otro sitio."}), 403


# Respuestas grandes comprimidas (09/12/2026, «fijémonos qué pasa con las consultas»): /api/series/dolar son
# 2,2 MB de JSON (8.014 fechas desde 2002) y viajaban tal cual por Tailscale. Con gzip pesan mucho menos; el
# navegador lo descomprime solo, así que la pantalla recibe exactamente lo mismo.
@app.after_request
def _comprimir(resp):
    try:
        if (resp.direct_passthrough or resp.status_code != 200 or "Content-Encoding" in resp.headers
                or "gzip" not in (request.headers.get("Accept-Encoding") or "").lower()
                or not (resp.mimetype or "").startswith(("application/json", "text/"))):
            return resp
        datos = resp.get_data()
        if len(datos) < 64 * 1024:
            return resp
        import gzip
        resp.set_data(gzip.compress(datos, compresslevel=5))
        resp.headers["Content-Encoding"] = "gzip"
        resp.headers["Vary"] = ", ".join(x for x in (resp.headers.get("Vary"), "Accept-Encoding") if x)
    except Exception as e:   # si algo falla, sale sin comprimir
        print(f"[gzip] {e}", flush=True)
    return resp

# ── Config de series propias (viven en SIBRATECH_INDICES) ──────────────────
SERIES = {
    "cer":  {"tab": "CER",  "fecha_col": "FECHA", "valor_col": "VALOR"},
    "uva":  {"tab": "UVA",  "fecha_col": "FECHA", "valor_col": "VALOR"},
    "uvi":  {"tab": "UVI",  "fecha_col": "FECHA", "valor_col": "VALOR"},
    "icl":  {"tab": "ICL",  "fecha_col": "FECHA", "valor_col": "VALOR"},
    "inflacion_indec": {"tab": "INFLACION_INDEC", "fecha_col": "FECHA", "valor_col": "VALOR"},
    "badlar": {"tab": "BADLAR", "fecha_col": "FECHA", "valor_col": "VALOR"},
    "tamar": {"tab": "TAMAR", "fecha_col": "FECHA", "valor_col": "VALOR"},
    "uso_justicia": {"tab": "USO_JUSTICIA", "fecha_col": "FECHA", "valor_col": "VALOR"},
    # Financiamiento (Juan, 2026-10-16): descubierto del BNA y descuento de certificados.
    "bna_tasas": {"tab": "BNA_TASAS", "fecha_col": "FECHA", "valor_col": "DESCUBIERTO_NO_SOLICITADO"},
    "cert_bna_tna_grandes": {"tab": "CERT_BNA_TNA_GRANDES", "fecha_col": "FECHA", "valor_col": "VALOR"},
    "cert_bna_tna_mipyme": {"tab": "CERT_BNA_TNA_MIPYME", "fecha_col": "FECHA", "valor_col": "VALOR"},
    "tm20": {"tab": "TM20", "fecha_col": "FECHA", "valor_col": "VALOR"},
    "adelantos_grandes": {"tab": "ADELANTOS_GRANDES", "fecha_col": "FECHA", "valor_col": "VALOR"},
    "baibar": {"tab": "BAIBAR", "fecha_col": "FECHA", "valor_col": "VALOR"},
    "depositos_30d": {"tab": "DEPOSITOS_30D", "fecha_col": "FECHA", "valor_col": "VALOR"},
    "adelantos_cta_cte": {"tab": "ADELANTOS_CTA_CTE", "fecha_col": "FECHA", "valor_col": "VALOR"},
    "prestamos_personales": {"tab": "PRESTAMOS_PERSONALES", "fecha_col": "FECHA", "valor_col": "VALOR"},
    "tim": {"tab": "TIM", "fecha_col": "FECHA", "valor_col": "VALOR"},
    "riesgo_pais": {"tab": "RIESGO_PAIS", "fecha_col": "FECHA", "valor_col": "VALOR"},
    "merval": {"tab": "MERVAL", "fecha_col": "FECHA", "valor_col": "VALOR"},
    "ripte": {"tab": "RIPTE", "fecha_col": "FECHA", "valor_col": "RIPTE"},
    "uocra": {"tab": "UOCRA", "fecha_col": "FECHA", "valor_col": "OFICIAL"},
    "apymeco": {"tab": "APYMECO", "fecha_col": "FECHA", "valor_col": "INDICE_GENERAL"},
    "cac": {"tab": "CAC", "fecha_col": "FECHA", "valor_col": "COSTO_CONSTRUCCION"},
    "salarios": {"tab": "SALARIOS", "fecha_col": "FECHA", "valor_col": "INDICE_TOTAL"},
    "icc_caba": {"tab": "ICC_CABA", "fecha_col": "FECHA", "valor_col": "GENERAL"},
    "icc_buenos_aires": {"tab": "ICC_BUENOS_AIRES", "fecha_col": "FECHA", "valor_col": "GENERAL"},
    "icc_cordoba": {"tab": "ICC_CORDOBA", "fecha_col": "FECHA", "valor_col": "GENERAL"},
    "icc_santa_fe": {"tab": "ICC_SANTA_FE", "fecha_col": "FECHA", "valor_col": "GENERAL"},
    # Inflación de EE.UU. (CPI-U, BLS), para ajustar por dólar Y por la
    # pérdida de poder de compra del dólar. Juan, 05/12/2026.
    "cpi_usa": {"tab": "CPI_USA", "fecha_col": "FECHA", "valor_col": "VALOR"},
    # Sueldos (Juan, 24/12/2026): ver scrapers/salarios_sector.py.
    "smvm": {"tab": "SMVM", "fecha_col": "FECHA", "valor_col": "VALOR"},
    "haber_minimo": {"tab": "HABER_MINIMO", "fecha_col": "FECHA", "valor_col": "VALOR"},
    "comercio": {"tab": "COMERCIO", "fecha_col": "FECHA", "valor_col": "ADMINISTRATIVO_A_TOTAL"},
    "casas_particulares": {"tab": "CASAS_PARTICULARES", "fecha_col": "FECHA", "valor_col": "GENERALES_MES_CON"},
    "salario_sector": {"tab": "SALARIO_SECTOR", "fecha_col": "FECHA", "valor_col": "TOTAL"},
}

# Series BCRA simples ("fecha"/"valor") que se vuelcan 1:1 a su propia hoja,
# agrupadas por cadencia real (ver docstring del módulo).
SERIES_BCRA_DIARIAS = [
    ("BADLAR", bcra.fetch_badlar), ("TAMAR", bcra.fetch_tamar), ("BAIBAR", bcra.fetch_baibar),
    ("DEPOSITOS_30D", bcra.fetch_depositos_30d), ("ADELANTOS_CTA_CTE", bcra.fetch_adelantos_cta_cte),
    ("PRESTAMOS_PERSONALES", bcra.fetch_prestamos_personales),
    # Las tres de MORA (Juan, 2026-09-10). ⚠ USO_JUSTICIA es un INDICE
    # acumulado como el CER, NO una TNA: al 10/09 vale 26.984,26.
    ("USO_JUSTICIA", bcra.fetch_uso_justicia),
    ("TM20", bcra.fetch_tm20),
    ("ADELANTOS_GRANDES", bcra.fetch_adelantos_grandes),
]
SERIES_BCRA_MENSUALES = [
    ("CER", bcra.fetch_cer), ("UVA", bcra.fetch_uva), ("UVI", bcra.fetch_uvi),
    ("ICL", bcra.fetch_icl), ("INFLACION_INDEC", bcra.fetch_inflacion_mensual),
]

# Familias para las que tiene sentido ofrecer una proyección (relación
# histórica con CER/dólar + curva de previsión del REM)
PROYECTABLES = {"uocra", "apymeco", "ripte"}

DOLAR_TAB = "DOLAR"

# ⚠⚠ LA NORMA: `dolar_x` A SECAS ES LA PUNTA **VENDEDORA**.
#
# Juan, 2026-09-09: *«en el caso de MEP o CCL no sé si tenemos anotada una
# norma de si tomar comprador o vendedor»*. Estaba aplicada en dos archivos
# (acá y en `shared/sibra-indices-api.js`) y escrita en ninguno, que es como
# una convención se pierde: el día que alguien agrega una serie elige la otra
# punta sin saber que había un criterio.
#
# **Se toma VENTA porque casi todo lo que hacemos con el dólar es COMPRARLO**:
# ajustar un precio, presupuestar un insumo importado, ver cuánto cuesta
# hacerse de divisas. Ese es el precio al que la operación sale.
#
# ⚠ Y hay un caso donde NO corresponde: **valuar dólares que ya tenemos**. Ahí
# lo realizable es lo que nos pagarían, o sea la punta COMPRADORA. Por eso los
# alias `_compra` existen y son explícitos: el que valuá una tenencia tiene que
# pedirla, no recibirla por descuido.
#
# La diferencia no es decorativa: al 2026-09-09 el MEP compra 1.522,80 y vende
# 1.530,40 — medio punto, que sobre una tenencia en dólares es plata.
DOLAR_COLUMNAS = {
    # la punta vendedora, que es la norma
    "dolar_oficial": "OFICIAL_VENTA",
    "dolar_blue": "BLUE_VENTA",
    "dolar_mep": "MEP_VENTA",
    "dolar_ccl": "CCL_VENTA",
    "dolar_mayorista": "MAYORISTA_VENTA",
    "dolar_cripto": "CRIPTO_VENTA",
    "dolar_tarjeta": "TARJETA_VENTA",
    # la compradora, para valuar lo que ya se tiene. Hay que pedirla.
    "dolar_oficial_compra": "OFICIAL_COMPRA",
    "dolar_blue_compra": "BLUE_COMPRA",
    "dolar_mep_compra": "MEP_COMPRA",
    "dolar_ccl_compra": "CCL_COMPRA",
    "dolar_mayorista_compra": "MAYORISTA_COMPRA",
    "dolar_cripto_compra": "CRIPTO_COMPRA",
    "dolar_tarjeta_compra": "TARJETA_COMPRA",
    # Dólar oficial (Juan, 05/12/2026): el A3500 del BCRA y el billete y la
    # divisa del Banco Nación. Ver scrapers/bna_cotizaciones.py: «oficial» de
    # arriba es un promedio de bancos y NO es el Nación; «mayorista» de arriba
    # NO es el A3500. El A3500 es un solo valor (referencia), sin puntas.
    "dolar_a3500": "A3500",
    "dolar_bna_billete": "BNA_BILLETE_VENTA",
    "dolar_bna_divisa": "BNA_DIVISA_VENTA",
    "dolar_bna_billete_compra": "BNA_BILLETE_COMPRA",
    "dolar_bna_divisa_compra": "BNA_DIVISA_COMPRA",
}

# Cauciones en pesos (BYMA, tasa TNA %) — curva completa en vivo la sigue
# dando financiamiento.py (Vinculacion bancos, puerto 8300); acá se persiste
# el histórico de 4 plazos de referencia para poder graficarlo, mismo patrón
# que DOLAR (ver scrapers/cauciones.py).
CAUCION_TAB = "CAUCION"

# Familias con más de una columna elegible dentro de la misma hoja (ej.
# "construccion:MATERIALES" o "cac:MANO_DE_OBRA") — se suman a SERIES, que
# solo permite una columna fija por familia.
BNA_TASAS_COLUMNAS_LISTA = ("DESCUBIERTO_NO_SOLICITADO", "DESCUBIERTO_SOLICITADO",
                            "DESCUBIERTO_HIPOTECARIA", "ADELANTOS_ACUERDO", "CARTERA_GENERAL",
                            "PF30_SUCURSAL", "PF30_ELECTRONICO", "PF30_EMPRESAS")
SERIES_MULTI_COLUMNA = {
    "apymeco": {"tab": "APYMECO", "fecha_col": "FECHA",
                      "columnas": ["INDICE_GENERAL", "MATERIALES", "MANO_DE_OBRA", "PROVISIONES"]},
    "cac": {"tab": "CAC", "fecha_col": "FECHA",
            "columnas": ["COSTO_CONSTRUCCION", "MATERIALES", "MANO_DE_OBRA"]},
    # Indicador Vial de CAMARCO (obra vial tipo, dic-01 = 100), sin y con
    # gastos financieros. Juan, 2026-10-01: «en camarco súmame el índice vial».
    # Se lee sola del PDF mensual (scrapers/camarco_vial.py).
    # Tasas activas del Banco de la Nación (relevadas a diario, ver refrescar_bna_tasas).
    "bna_tasas": {"tab": "BNA_TASAS", "fecha_col": "FECHA",
                  "columnas": list(BNA_TASAS_COLUMNAS_LISTA)},
    # Escalas de convenio (25/12/2026): básico y total con no remunerativo.
    "comercio": {"tab": "COMERCIO", "fecha_col": "FECHA", "columnas": comercio.HEADERS_SERIE},
    "casas_particulares": {"tab": "CASAS_PARTICULARES", "fecha_col": "FECHA", "columnas": casas_particulares.COLUMNAS},
    "camarco_vial": {"tab": "CAMARCO_VIAL", "fecha_col": "FECHA",
                     "columnas": ["SIN_GF", "CON_GF"]},
    # ⚠ SOLO USO INTERNO, las dos (ver SERIES_INTERNAS).
    "camarco_insumos_viales": {"tab": "CAMARCO_INSUMOS_VIALES", "fecha_col": "FECHA",
                               "columnas": camarco_insumos_viales.COLUMNAS_SERIE},
    "gasoil_surtidor": {"tab": "GASOIL_SURTIDOR", "fecha_col": "FECHA",
                        "columnas": gasoil_surtidor.COLUMNAS_PRECIO},
    # "uocra:OFICIAL", "uocra:SERENO", etc. — para la calculadora de mano de
    # obra / redeterminación, que necesita el básico de CUALQUIER categoría
    # (no solo "Oficial", que es la única que vive en SERIES).
    "uocra": {"tab": "UOCRA", "fecha_col": "FECHA",
              "columnas": ["OFICIAL_ESPECIALIZADO", "OFICIAL", "MEDIO_OFICIAL", "AYUDANTE", "SERENO"]},
    "salarios": {"tab": "SALARIOS", "fecha_col": "FECHA",
                 "columnas": ["PRIVADO_REGISTRADO", "PUBLICO", "TOTAL_REGISTRADO", "NO_REGISTRADO", "INDICE_TOTAL"]},
    # Sueldo promedio por sector: sin estacionalidad, y el bruto tal como se
    # pagó (con el aguinaldo en junio y diciembre).
    "salario_sector": {"tab": "SALARIO_SECTOR", "fecha_col": "FECHA",
                       "columnas": list(salarios_sector.SECTORES)},
    "salario_sector_bruto": {"tab": "SALARIO_SECTOR_BRUTO", "fecha_col": "FECHA",
                             "columnas": list(salarios_sector.SECTORES)},
    "icc_caba": {"tab": "ICC_CABA", "fecha_col": "FECHA",
                 "columnas": ["GENERAL", "MATERIALES", "MANO_DE_OBRA", "GASTOS"]},
    "icc_buenos_aires": {"tab": "ICC_BUENOS_AIRES", "fecha_col": "FECHA",
                          "columnas": ["GENERAL", "MATERIALES", "MANO_DE_OBRA", "GASTOS"]},
    "icc_cordoba": {"tab": "ICC_CORDOBA", "fecha_col": "FECHA",
                    "columnas": ["GENERAL", "MATERIALES", "MANO_DE_OBRA", "GASTOS"]},
    "icc_santa_fe": {"tab": "ICC_SANTA_FE", "fecha_col": "FECHA",
                     "columnas": ["GENERAL", "MATERIALES", "MANO_DE_OBRA", "GASTOS"]},
    "caucion": {"tab": "CAUCION", "fecha_col": "FECHA",
                "columnas": ["TASA_1D", "TASA_7D", "TASA_14D", "TASA_30D"]},
    # Cheques/echeqs y pagarés de MAV: TNA de la punta corta de la curva, por
    # segmento y moneda. Pedido de Juan (2026-08-09): tenerlos siempre a la
    # vista, en pesos y en dólares. ⚠ **Cheques en dólares no existe en MAV**
    # (ver scrapers/mav.py), por eso la familia `cheques` solo tiene pesos.
    "cheques": {"tab": "CHEQUES", "fecha_col": "FECHA",
                "columnas": ["AVALADO_CORTO", "GARANTIZADO_CORTO", "NO_GARANTIZADO_CORTO"]},
    "pagares": {"tab": "PAGARES", "fecha_col": "FECHA",
                "columnas": ["AVALADO_CORTO", "GARANTIZADO_CORTO", "NO_GARANTIZADO_CORTO",
                             "AVALADO_CORTO_USD", "GARANTIZADO_CORTO_USD", "NO_GARANTIZADO_CORTO_USD",
                             "AVALADO_CORTO_DL", "GARANTIZADO_CORTO_DL", "NO_GARANTIZADO_CORTO_DL"]},
}

# Series que NO salen del servidor interno: ni en la página publicada, ni en el resumen
# público, ni en los exportes. De CAMARCO se publica únicamente el Indicador Vial (Juan,
# 26/09/2026); los insumos viales y el gasoil son para nosotros (Juan, 26/12/2026).
# Lo controla pruebas/test_solo_interno.py: sumarlas a una lista pública hace fallar la prueba.
SERIES_INTERNAS = {"CAMARCO_INSUMOS_VIALES", "GASOIL_SURTIDOR"}

# Series que son TASAS (% anual), no índices de nivel. La distinción importa:
# la variación porcentual de una tasa engaña — BADLAR de 30 % a 35 % es
# "+16,7 %" pero son **+5 puntos**, y el número que se lee es el segundo.
# El Resumen las muestra en un bloque aparte, con variación en PUNTOS.
SERIES_TASAS = {
    "badlar", "baibar", "tamar", "depositos_30d", "adelantos_cta_cte",
    "prestamos_personales", "caucion", "cheques", "pagares",
}

# Series que aparecen en la tabla Resumen (nombre visible -> familia resoluble
# por _resolver_familia). Réplica de la hoja "Resumen Indices" del Excel.
# ⚠⚠ ESTA LISTA ES LO QUE SALE A LA CALLE. `publicar_resumen()` recorre SOLO
# estas familias y las escribe en `indices_resumen_publico`, la única tabla con
# policy de lectura para `anon`. Es lista blanca: una serie que no está acá no
# se publica, y agregar un renglón acá ES publicar.
#
# 2026-10-16, Juan: la página de Índices ahora tiene CLAVE, así que se publica
# todo lo que antes se guardaba «para uso interno» —incluida la base de
# CAMARCO (el candado del 11/09 se levantó)—. Entran el descubierto con
# acuerdo del BNA y la tasa de descuento de certificados (TNA) en el mismo
# formato que el resto: mes, año en curso, 12 meses…
RESUMEN_SERIES = [
    ("UOCRA Oficial", "uocra"),
    ("RIPTE", "ripte"),
    ("Dólar oficial", "dolar:dolar_oficial"),
    ("Dólar blue", "dolar:dolar_blue"),
    ("Dólar MEP", "dolar:dolar_mep"),
    ("Dólar A3500 (BCRA)", "dolar:dolar_a3500"),
    ("Dólar BNA divisa", "dolar:dolar_bna_divisa"),
    ("Dólar BNA billete", "dolar:dolar_bna_billete"),
    ("CER", "cer"),
    ("UVA", "uva"),
    ("UVI", "uvi"),
    ("ICL (alquileres)", "icl"),
    ("IPC (INDEC, índice)", "ipc_nivel"),
    ("CAMARCO costo construcción", "cac:COSTO_CONSTRUCCION"),
    ("CAMARCO materiales", "cac:MATERIALES"),
    ("CAMARCO mano de obra", "cac:MANO_DE_OBRA"),
    ("CAMARCO indicador vial", "camarco_vial:SIN_GF"),
    ("Construcción general (APYMECO)", "apymeco:INDICE_GENERAL"),
    ("Índice de Salarios INDEC", "salarios:INDICE_TOTAL"),
    ("ICC Buenos Aires (costo construcción)", "icc_buenos_aires:GENERAL"),
    ("Riesgo país", "riesgo_pais"),
    ("MERVAL", "merval"),
    ("Caución 1 día", "caucion:TASA_1D"),
    ("Caución 7 días", "caucion:TASA_7D"),
    ("Caución 30 días", "caucion:TASA_30D"),
    ("BNA descubierto con acuerdo (TNA)", "bna_tasas:ADELANTOS_ACUERDO"),
    ("Descuento de certificados · Grandes (TNA)", "cert_bna_tna_grandes"),
    ("Descuento de certificados · MiPyME (TNA)", "cert_bna_tna_mipyme"),
]

# Los proveedores de materiales ya NO se escriben acá: se le preguntan a la
# tabla `cotizaciones` (ver _proveedores_materiales más abajo).
#
# Esta lista existía a mano —"43": Cerámica Norte, "12", "64", "229"— y era la
# numeración vieja. Obra renumeró (Cerámica Norte es 23) y esto quedó pidiendo
# proveedores inexistentes: la pestaña Materiales devolvía CERO precios y no lo
# decía. Una lista escrita a mano contra ids de otro módulo se desincroniza y
# no avisa; preguntándole a la base, un proveedor nuevo aparece solo.

REM_TABS = {"ipc": "REM_IPC", "fx": "REM_FX"}
REM_HEADERS = ["CLAVE", "FECHA_PRONOSTICO", "PERIODO", "MEDIANA", "PROMEDIO",
               "DESVIO", "MAXIMO", "MINIMO", "PERCENTIL_90"]
# Interanual a CUALQUIER mes objetivo (dic = año calendario completo; otros
# meses = 12/24 meses hacia adelante desde la encuesta) — ver scrapers/bcra_rem.py
REM_INTERANUAL_TAB = "REM_IPC_INTERANUAL"
REM_INTERANUAL_HEADERS = ["CLAVE", "FECHA_PRONOSTICO", "PERIODO", "MEDIANA", "PROMEDIO",
                          "DESVIO", "MAXIMO", "MINIMO", "PERCENTIL_90"]


def _sheet_id():
    sid = sheets.INDICES_SHEET_ID or sheets.ensure_indices_sheet()
    return sid


# Migración a Supabase (Fase 6, ver SIBRA_SERVER/PROCESO.md) — todas las tabs
# de "series_valores" (simples y anchas) ya viven en Postgres. REM,
# UOCRA_ADICIONALES y MATERIALES_HISTORICO tienen sus propias tablas (ver
# más abajo, no encajan en el formato genérico fecha/valor).
SERIES_SIMPLES_SUPABASE = {
    "CER", "UVA", "UVI", "ICL", "INFLACION_INDEC", "BADLAR", "TAMAR", "BAIBAR",
    "DEPOSITOS_30D", "ADELANTOS_CTA_CTE", "PRESTAMOS_PERSONALES", "TIM",
    "RIESGO_PAIS", "MERVAL",
    "CERT_BNA_TNA_GRANDES", "CERT_BNA_TNA_MIPYME",
    # Las tres de mora estaban en SERIES_BCRA_DIARIAS pero NO acá: el job
    # escribía en la Sheet vieja y la base se quedó en 09/09-10/09.
    "USO_JUSTICIA", "TM20", "ADELANTOS_GRANDES",
    "CPI_USA",
    # ⚠ SMVM estaba en ANCHAS y se guarda y se lee como simple (columna «_»): el
    # job semanal escribía en la Sheet vieja y la serie no se podía leer.
    "SMVM", "HABER_MINIMO",
}
SERIES_ANCHAS_SUPABASE = {
    "DOLAR", "UOCRA", "APYMECO", "CAC", "SALARIOS",
    "ICC_CABA", "ICC_BUENOS_AIRES", "ICC_CORDOBA", "ICC_SANTA_FE",
    "RIPTE", "CAUCION", "CHEQUES", "PAGARES",
    "COMERCIO", "CASAS_PARTICULARES", "CAMARCO_VIAL", "BNA_TASAS", "SALARIO_SECTOR", "SALARIO_SECTOR_BRUTO",
    "CAMARCO_INSUMOS_VIALES", "GASOIL_SURTIDOR",
}
SERIES_EN_SUPABASE = SERIES_SIMPLES_SUPABASE | SERIES_ANCHAS_SUPABASE
REM_EN_SUPABASE = True
UOCRA_ADICIONALES_EN_SUPABASE = True
MATERIALES_HISTORICO_EN_SUPABASE = True


def _leer(tab: str) -> list[dict]:
    """Lee una pestaña: de Postgres si ya fue migrada, sino de Sheets — mismo
    shape de salida en los dos casos, el resto del código no distingue."""
    if tab in SERIES_SIMPLES_SUPABASE:
        return db.leer_serie_simple(tab)
    if tab in SERIES_ANCHAS_SUPABASE:
        return db.leer_serie_ancha(tab)
    return sheets.read_records(_sheet_id(), tab)


def _guardar_simple(tab: str, rows: list[dict]) -> int:
    """rows = [{"FECHA":.., "VALOR":..}, ...]. Escribe en Postgres si la tab
    ya fue migrada, sino en Sheets — mismo comportamiento append-only en
    los dos casos (ON CONFLICT/upsert_series nunca corrigen, solo agregan)."""
    if tab in SERIES_SIMPLES_SUPABASE:
        return _anotar(tab, db.upsert_valores_simple(tab, _solo_recientes(tab, rows)))
    return sheets.upsert_series(_sheet_id(), tab, ["FECHA", "VALOR"], "FECHA", rows)


def _guardar_ancha(tab: str, headers: list[str], rows: list[dict]) -> int:
    """rows = [{"FECHA":.., col1:.., col2:.., ...}, ...] (headers sin "FECHA")."""
    if tab in SERIES_ANCHAS_SUPABASE:
        return _anotar(tab, db.upsert_valores_ancha_bulk(tab, _solo_recientes(tab, rows), headers))
    return sheets.upsert_series(_sheet_id(), tab, ["FECHA"] + headers, "FECHA", rows)


# ── Solo lo nuevo (Juan, 15/12/2026: «todos los jobs deberían saber qué información
# tienen y solo buscar lo nuevo» y «si la información no cambió, no la releves») ──────
#
# Antes cada fuente bajaba la serie ENTERA (BCRA desde 2001, TIM desde 1993, MERVAL
# desde 2000) y la mandaba a la base, que descartaba lo repetido con ON CONFLICT DO
# NOTHING: decenas de miles de filas por día para que entren una o dos. Ahora se pide al
# portal (donde la fuente lo acepta) y se guarda solo desde la última fecha que ya está
# menos un margen.
#
# ⚠ NO SE PIERDE NADA: la base nunca corregía una fila vieja (DO NOTHING), así que lo
# que se deja de mandar se iba a descartar igual. Lo único que el margen no cubre es un
# hueco viejo o una columna nueva en fechas viejas: para eso está `--todo`
# (`sincronizar_todo.py --todo` o INDICES_TODO=1), que vuelve a mandar todo.
RELEER_TODO = os.environ.get("INDICES_TODO") == "1"
MARGEN_DIAS = 120        # cubre las mensuales que se publican con atraso (UOCRA, CAC, RIPTE)
# Lo prende `sincronizar_todo.py`: el conjunto de series que sumaron filas en la corrida.
# None = no se lleva la cuenta (un refresco suelto por HTTP), y entonces nada se saltea.
SERIES_CON_NUEVOS: set | None = None


_ULTIMAS: dict = {}


def _desde_de(tab: str, margen_dias: int = MARGEN_DIAS) -> str | None:
    """'YYYY-MM-DD' desde donde pedir/guardar, o None = todo (sin datos o `--todo`)."""
    if RELEER_TODO or tab not in SERIES_EN_SUPABASE:
        return None
    try:
        if tab not in _ULTIMAS:           # una consulta por serie y por corrida
            _ULTIMAS[tab] = db.ultima_fecha(tab)
        ult = _ULTIMAS[tab]
    except Exception as e:
        print(f"[scheduler] {tab}: no pude ver la última fecha ({type(e).__name__}); va todo")
        return None
    if not ult:
        return None
    return (dt.date.fromisoformat(ult) - dt.timedelta(days=margen_dias)).isoformat()


def _solo_recientes(tab: str, rows: list[dict], margen_dias: int = MARGEN_DIAS) -> list[dict]:
    desde = _desde_de(tab, margen_dias)
    if not desde:
        return rows
    return [r for r in rows if str(r.get("FECHA") or "")[:10] >= desde]


def _anotar(tab: str, n: int) -> int:
    if n and SERIES_CON_NUEVOS is not None:
        SERIES_CON_NUEVOS.add(tab)
    return n


# ── Series propias ──────────────────────────────────────────────────────────

@app.route("/api/series/<familia>")
def get_serie(familia):
    cfg = SERIES.get(familia)
    if not cfg:
        return jsonify({"error": f"familia desconocida: {familia}"}), 404
    records = _leer(cfg["tab"])
    return jsonify(records)


@app.route("/api/series/dolar")
def get_dolar():
    records = _leer(DOLAR_TAB)
    return jsonify(records)


@app.route("/api/series/caucion")
def get_caucion():
    records = _leer(CAUCION_TAB)
    return jsonify(records)


# ══ FINANCIAMIENTO — tasas en vivo, de BYMA y del MAV ═══════════════════════
# Juan, 2026-08-27: *«financiamiento va en Índices me parece»*.
#
# Tenía razón. Estas rutas vivían en el servicio 8300 y, al fusionarlo, pasaron
# un rato por el ERP — donde no van: el ERP registra lo que pasó con NUESTRA
# plata, y esto son precios de mercado, que es exactamente el dominio de
# Índices. Acá ya se refrescan cauciones (`refrescar_caucion`), MAV
# (`refrescar_mav`) y las series del BCRA.
#
# ⚠ QUEDA UNA DUPLICACIÓN ABIERTA, y conviene tenerla escrita: estas rutas
# consultan BYMA y el MAV EN VIVO, mientras `refrescar_*` guarda ese mismo dato
# en `mercado_curva_cauciones` y `mercado_tasas_mav`. Son dos caminos a lo
# mismo, y pueden dar distinto según cuándo corrió el scheduler. Lo correcto es
# que estas lean de las tablas y el vivo quede solo para el refresco — pero eso
# cambia lo que devuelven y no se hace de paso: queda anotado, no resuelto.
_FIN_DIR = Path(__file__).parent.parent.parent / "Vinculacion bancos" / "servicio"
if str(_FIN_DIR) not in sys.path:
    sys.path.insert(0, str(_FIN_DIR))


def _fin(fn):
    """Importa `financiamiento` recién al usarlo: ese módulo sale a la red, y
    arriba haría que Índices entero no arranque si BYMA o el MAV están caídos."""
    import importlib
    return getattr(importlib.import_module("financiamiento"), fn)


@app.route("/api/financiamiento/cauciones")
def fin_cauciones():
    """Curva de cauciones en pesos, en vivo desde BYMA (cache 5 min).
    ?plazo=7 devuelve solo la más cercana a ese plazo."""
    try:
        plazo = request.args.get("plazo", type=int)
        if plazo:
            return jsonify(_fin("caucion_a")(plazo) or {"error": "sin datos de BYMA ahora"})
        curva = _fin("curva_cauciones")()
        return jsonify(curva if curva is not None else {"error": "sin datos de BYMA ahora"})
    except Exception as e:
        return jsonify({"error": "financiamiento no disponible: %s" % str(e)[:120]}), 503


@app.route("/api/financiamiento/cauciones/texto")
def fin_cauciones_texto():
    """Texto listo para el bot de avisos (botón sin IA)."""
    try:
        return jsonify({"texto": _fin("texto_cauciones")()})
    except Exception as e:
        return jsonify({"error": str(e)[:120]}), 503


@app.route("/api/financiamiento/cauciones-mav")
def fin_cauciones_mav():
    """Plaza de caución del MAV: promedio/min/max/última + TEA + operaciones
    por plazo — más rica que el feed libre de BYMA."""
    try:
        d = _fin("curva_cauciones_mav")(request.args.get("moneda", "pesos"))
        return jsonify(d if d is not None else {"error": "sin datos de MAV ahora"})
    except Exception as e:
        return jsonify({"error": str(e)[:120]}), 503


@app.route("/api/financiamiento/bcra")
def fin_bcra():
    """Tasas de referencia bancarias (BCRA v4.0): plazo fijo 30d, BADLAR,
    TAMAR, adelantos, personales, política monetaria."""
    try:
        d = _fin("tasas_bcra")()
        return jsonify(d if d else {"error": "BCRA no responde ahora"})
    except Exception as e:
        return jsonify({"error": str(e)[:120]}), 503


@app.route("/api/financiamiento/texto")
def fin_texto():
    """Panorama completo (cauciones BYMA+MAV, cheques, pagarés, BCRA)."""
    try:
        return jsonify({"texto": _fin("texto_financiamiento")()})
    except Exception as e:
        return jsonify({"error": str(e)[:120]}), 503


# ⚠ ÚLTIMA de las de financiamiento: `<instrumento>` es comodín y se comería
# `/cauciones`, `/bcra` y `/texto` si se registrara antes.
@app.route("/api/financiamiento/<instrumento>")
def fin_instrumento(instrumento):
    """Tasas por plazo y segmento desde el MAV: cheques | pagares | fce.
    ?moneda=$ (default) o dol."""
    if instrumento not in ("cheques", "pagares", "fce"):
        return jsonify({"error": "instrumento debe ser cheques, pagares o fce"}), 404
    try:
        d = _fin("tasas_instrumento")(instrumento, request.args.get("moneda", "$"))
        return jsonify(d if d is not None else {"error": "sin datos de MAV ahora"})
    except Exception as e:
        return jsonify({"error": str(e)[:120]}), 503


@app.route("/api/series/cheques")
def get_cheques():
    return jsonify(_leer("CHEQUES"))


@app.route("/api/series/pagares")
def get_pagares():
    return jsonify(_leer("PAGARES"))


# ── Financiamiento: cheques, pagarés y caución, todo junto ──────────────────
#
# Pedido de Juan (2026-08-09): *"lo que quiero tener todo el tiempo es las
# tasas en pesos y dólares de cheques y pagarés avalados, garantizados y no
# avalados, las tasas de caución, y lo demás sí en tarjetas"*.
#
# Este endpoint arma las TARJETAS: el último valor de cada tasa **con la fecha
# de ese valor**. La fecha no es decorativa — si el job de MAV no corre, la
# tarjeta seguiría mostrando un número viejo como si fuera de hoy, que es
# exactamente cómo se envejecen los datos sin que nadie se entere.
#
# El histórico para graficar sale de `/api/series/{caucion,cheques,pagares}`.

_SEGMENTOS_CARD = [("AVALADO", "Avalado"), ("GARANTIZADO", "Garantizado"),
                   ("NO_GARANTIZADO", "No garantizado")]
_MONEDAS_CARD = [("", "Pesos"), ("_USD", "Dólares"), ("_DL", "Dólar linked")]

# Las tasas del BCRA, en el orden en que se leen juntas: primero lo que se
# paga por colocar, después lo que cuesta pedir. Ese contraste es la lectura
# útil — el spread entre las dos puntas.
_TASAS_BCRA = [
    ("badlar", "BADLAR (plazo fijo mayorista)"),
    ("baibar", "BAIBAR (interbancaria)"),
    ("tamar", "TAMAR (mayorista, plazos largos)"),
    ("depositos_30d", "Plazo fijo 30 días (minorista)"),
    ("adelantos_cta_cte", "Adelantos en cuenta corriente"),
    ("prestamos_personales", "Préstamos personales"),
]
# ⚠ **TIM no va acá.** Se llama "Tasa de Intereses Moratorios" y parece una
# tasa, pero la serie que publica el BCRA es un **coeficiente acumulado con
# base 03/06/1993 = 1** — hoy vale ~161.660. Puesto como tarjeta de TNA
# mostraba "161.660,14 %". Se usa como el CER: coeficiente de una fecha
# dividido el de otra, para calcular intereses moratorios entre dos fechas.
# Va con los índices de nivel, no con las tasas.


def _ultimo_por_columna(tab):
    """{columna: (valor, fecha)} con el último valor NO vacío de cada columna,
    cada uno con SU fecha.

    No alcanza con tomar la última fila entera: un día puede haber operado solo
    el plazo de 1 día, y entonces las otras columnas aparecerían "sin dato"
    aunque tengan un valor de la semana pasada. Cada tasa trae su propia fecha
    y la tarjeta la muestra — un número viejo se puede usar sabiendo que es
    viejo; uno viejo disfrazado de actual, no.
    """
    ultimos = {}
    for r in sorted(_leer(tab) or [], key=lambda x: str(x.get("FECHA") or "")):
        fecha = r.get("FECHA")
        for k, v in r.items():
            if k != "FECHA" and v not in (None, ""):
                ultimos[k] = (v, fecha)
    return ultimos


@app.route("/api/financiamiento")
def get_financiamiento():
    salida = {}

    # Cheques y pagarés: segmento × moneda. Solo se listan las monedas que ese
    # instrumento acepta de verdad — cheques en dólares NO existe en MAV, y es
    # mejor no mostrar la columna que mostrarla siempre vacía.
    for familia, tab in (("cheques", "CHEQUES"), ("pagares", "PAGARES")):
        ultimos = _ultimo_por_columna(tab)
        cols = SERIES_MULTI_COLUMNA[familia]["columnas"]
        bloques = []
        for sufijo, etiqueta_moneda in _MONEDAS_CARD:
            tasas = []
            for seg, etiqueta in _SEGMENTOS_CARD:
                col = f"{seg}_CORTO{sufijo}"
                if col not in cols:
                    continue
                v, f = ultimos.get(col, (None, None))
                tasas.append({"segmento": etiqueta, "columna": col, "fecha": f,
                              "tna": float(v) if v not in (None, "") else None})
            if tasas:
                bloques.append({"moneda": etiqueta_moneda, "sufijo": sufijo, "tasas": tasas})
        salida[familia] = {"monedas": bloques}

    # Caución: por plazo. El histórico lo guarda Índices; la curva completa en
    # vivo (~83 plazos) la sirve Tesorería en el 8300 — son complementarios.
    ultimos = _ultimo_por_columna(CAUCION_TAB)
    plazos = []
    for col in SERIES_MULTI_COLUMNA["caucion"]["columnas"]:
        v, f = ultimos.get(col, (None, None))
        n = col.replace("TASA_", "").replace("D", "")
        plazos.append({"plazo": f"{n} día" + ("" if n == "1" else "s"),
                       "columna": col, "fecha": f,
                       "tna": float(v) if v not in (None, "") else None})
    salida["caucion"] = {"plazos": plazos}

    # El resto de las tasas — las del BCRA. Estaban cargadas desde hace años
    # (BADLAR y BAIBAR desde 2001, adelantos desde 2009, TIM desde 1993) y
    # **no se veían en ninguna pantalla**: ni ventana propia ni fila en el
    # Resumen. Juan lo notó el 2026-08-09.
    bcra_tasas = []
    for familia, etiqueta in _TASAS_BCRA:
        tab = SERIES[familia]["tab"]
        recs = sorted((_leer(tab) or []), key=lambda x: str(x.get("FECHA") or ""))
        ult = next((r for r in reversed(recs)
                    if r.get(SERIES[familia]["valor_col"]) not in (None, "")), None)
        bcra_tasas.append({
            "familia": familia, "nombre": etiqueta,
            "fecha": ult.get("FECHA") if ult else None,
            "tna": float(ult[SERIES[familia]["valor_col"]]) if ult else None,
        })
    salida["bcra"] = {"tasas": bcra_tasas}
    return jsonify(salida)


# ── Materiales (leídos de Obra, no de nuestra Sheet) ────────────────────────

# Materiales curados por proveedor: si un proveedor aparece acá, el selector
# de la ventana Materiales SOLO ofrece estos ítems (no "todos los que
# cotizó alguna vez", que mezclaba productos sin relación) — el resto de los
# proveedores sin curar todavía muestran todos los ítems descubiertos, como
# antes. Se completa a pedido de Juan a medida que define qué necesita de
# cada proveedor.
MATERIALES_CURADOS = {
    "23": [  # Cerámica Norte
        "CEMENTO PORTLAND X 25 KG. (LOMA NEGRA)-25",   # Loma Negra: común (…0006) y OFERTA (…0005), por vínculo
        "HIERRO Aº TORS.Ø 10-BR X 12MT.",
        "LADRILLO HUECO DE 1º 18X18X25-5",
    ],
    # ── de OTROS_MAT.xlsx, cargados el 13/09/2026 ───────────────────────────
    #
    # ⚠ EL CAÑO APARECIO, y no donde se lo buscaba. El comentario que estaba
    # acá decia que el caño Awaduct 110 x 4 mts lo habia pedido Juan y no
    # figuraba en ninguna cotizacion — se lo buscaba en los items de SERINAR,
    # que son todos accesorios de 50/63 mm de un solo dia (2022-12-07). Estaba
    # en `RAW/MATERIALES/OTROS_MAT.xlsx`, el archivo hermano de CONST_2.xlsx
    # que sembro cemento/hierro/ladrillo y que NUNCA se habia cargado.
    #
    # ⚠ CADA ITEM VA CON SU PROVEEDOR, y los definio Juan (13/09/2026): el
    # cable es de Electro Punto, la placa de Construcciones en Seco y el caño
    # de Serinar. Al cargarlos quedaron los tres bajo Ceramica Norte, que es de
    # donde salio el Excel — pero el Excel es el relevamiento de Juan, no una
    # lista de ese proveedor.
    #
    # ⚠ «ORLANDO» ES CONSTRUCCIONES EN SECO CORRIENTES (id 21). Es el nombre
    # con el que se la llama en la obra; lo dice `identificar_entidades.py`.
    # Hay ademas una entidad `390 ORLANDO` sin CUIT y sin vincular a la 21:
    # duplicado por nombre de obra, pendiente de fusionar.
    "206": ["CABLE UNIPOLAR 2,5 MM2"],           # Electro Punto
    "21":  ["PLACA DE DURLOCK 9,5 MM"],          # Construcciones en Seco (Orlando)
    # Serinar (Juan, 29/11/2026): «solo vamos a poner el caño awaduct de 110, el
    # inodoro Capea y un caño hidro3 de media azul». El caño lleva su histórico
    # viejo (2024) y la lista nueva (oct-26), ver MATERIALES_COD_PROV.
    "122": [
        "CAÑO 110 AWADUCT X 4 MTS",
        "INODORO CAPEA ITALIANA.",
        "CAÑO SAL.H3 X 1/2`` X 6 MTS. AZUL",
    ],
    #
    # ⚠ La lista curada de Serinar deja AFUERA sus 20 accesorios a proposito:
    # tienen UN solo precio cada uno, todos del 2022-12-07. Sirven para
    # comparar un punto, no para graficar una serie — por eso la pantalla
    # decia «sin datos» cuando se los elegia.
}

# ⚠ CADA ITEM CURADO SE BUSCA POR EL CODIGO DEL PROVEEDOR (cod_prov), NO POR EL
# NOMBRE (Juan, 29/11/2026: «pongamos codigo de proveedor, asi no busca por
# nombre»). El proveedor cambia la descripcion de una lista a otra: Ceramica
# Norte paso de «(LOMA NEGRA)-25» a «(LOMA NEGRA) - 25» y el hierro sumo
# «- 7.40 KG»; buscando el texto, cemento, hierro y ladrillo se quedaban en
# septiembre.
#
# ⚠ EL NORMAL Y LA OFERTA SON EL MISMO PRODUCTO (Juan, 05/12/2026: «habiamos
# hecho algo en vinculacion de precio para que agarre indistintamente precio
# normal y oferta»; «que sea valido para todos los modulos que usan precio»).
# Desde el 15/10 Ceramica Norte manda solo el Loma Negra OFERTA
# (050502100010005) y el comun (…0006) quedo en el 01/10. Aca va UN codigo por
# item y `_cotizaciones_material` suma los del mismo proveedor vinculados al
# mismo insumo en `vinculos_precios` (VIN-00204: «gana el precio mas nuevo del
# proveedor»), como el APU de Obra. Antes decia «el comun es el que va».
# El codigo se compara sin ceros adelante (una carga manual lo guardo como
# 50502100010006).
#
# El historico viejo (origen HISTORICO, 2018 a sep-26, y el Awaduct de 2024) no
# tenia cod_prov: se le cargo el 29/11/2026 (127 filas, respaldo en
# sibra-obra-repo/_respaldos/cotizaciones_cod_prov_materiales_20261129.json).
# Un item sin codigo aca (cable, Durlock) sigue por nombre.
MATERIALES_COD_PROV = {
    ("23", "CEMENTO PORTLAND X 25 KG. (LOMA NEGRA)-25"): "050502100010006",
    ("23", "HIERRO Aº TORS.Ø 10-BR X 12MT."): "050510401010004",
    ("23", "LADRILLO HUECO DE 1º 18X18X25-5"): "050504401010003",
    ("122", "CAÑO 110 AWADUCT X 4 MTS"): "CAÑOAWA110X4",
    ("122", "INODORO CAPEA ITALIANA."): "INODITAL",
    ("122", "CAÑO SAL.H3 X 1/2`` X 6 MTS. AZUL"): "CAÑOH313AZUL",
}


def _cod_prov_norm(cod) -> str:
    return str(cod or "").strip().upper().lstrip("0")


# El "proveedor" UOCRA es ficticio: lo usa Obra para meter la mano de obra en
# el mismo circuito de precios. En Materiales no va — la mano de obra tiene su
# propia ventana, con los básicos del convenio.
PROVEEDORES_NO_MATERIALES = {"209"}


def _proveedores_materiales() -> dict:
    """{id: nombre} de los proveedores con precios cargados, menos los que no
    son materiales."""
    return {k: v for k, v in db.proveedores_con_cotizaciones().items()
            if k not in PROVEEDORES_NO_MATERIALES}


def _cotizaciones_material(id_proveedor: str, descripcion: str | None = None) -> list[dict]:
    """La serie de precios de un proveedor, de UNA sola fuente.

    2026-09-06 — antes esto se ensamblaba: la Sheet COTIZACIONES del Drive de
    Obra por un lado y nuestro histórico (`materiales_cotizaciones`) por el
    otro. Se rompió calladito por dos cosas a la vez: Obra migró a Postgres y
    dejó la planilla sin actualizar, y renumeró los proveedores (Cerámica Norte
    pasó de 43 a 23) mientras acá seguían los números viejos. Resultado: la
    pestaña no devolvía un solo precio y no lo decía, porque los ítems del
    selector están escritos a mano.

    Ahora el histórico vive DENTRO de `cotizaciones` (ver
    unificar_materiales_en_cotizaciones.py) y esto solo lee. Lo que no se
    ensambla no se puede desempalmar."""
    filas = db.leer_cotizaciones(id_proveedor)
    if descripcion:
        cod = _cod_prov_norm(MATERIALES_COD_PROV.get((id_proveedor, descripcion)))
        if cod:
            # El normal y la oferta son el mismo producto (ver MATERIALES_COD_PROV):
            # entran todos los códigos vinculados y, por fecha, queda UN precio, el
            # último cargado.
            codigos = db.codigos_vinculados(id_proveedor, cod)
            filas = [r for r in filas if _cod_prov_norm(r.get("COD_PROV")) in codigos]
            por_fecha = {}
            for r in filas:
                ya = por_fecha.get(r["FECHA"])
                if ya is None or r.get("ORDEN", 0) >= ya.get("ORDEN", 0):
                    por_fecha[r["FECHA"]] = r
            filas = [por_fecha[f] for f in sorted(por_fecha)]
        else:
            filas = [r for r in filas if r.get("DESCRIPCION") == descripcion]
    return filas


@app.route("/api/materiales/proveedores")
def get_proveedores():
    return jsonify(_proveedores_materiales())


@app.route("/api/materiales/<id_proveedor>")
def get_materiales(id_proveedor):
    if id_proveedor not in _proveedores_materiales():
        return jsonify({"error": "proveedor no reconocido o sin parser todavía"}), 404
    return jsonify(_cotizaciones_material(id_proveedor))


@app.route("/api/materiales/<id_proveedor>/items")
def get_materiales_items(id_proveedor):
    """Lista de materiales elegibles para ese proveedor. Si está curado
    (MATERIALES_CURADOS), son exactamente esos — si no, se descubren todos
    los que tengan al menos una cotización (comportamiento previo)."""
    if id_proveedor not in _proveedores_materiales():
        return jsonify({"error": "proveedor no reconocido o sin parser todavía"}), 404

    registros = _cotizaciones_material(id_proveedor)
    conteo: dict[str, int] = {}
    for r in registros:
        desc = r.get("DESCRIPCION")
        if desc:
            conteo[desc] = conteo.get(desc, 0) + 1

    curados = MATERIALES_CURADOS.get(id_proveedor)
    if curados:
        items = [{"descripcion": d, "cotizaciones": len(_cotizaciones_material(id_proveedor, d))} for d in curados]
    else:
        items = [{"descripcion": d, "cotizaciones": n} for d, n in sorted(conteo.items())]
    return jsonify(items)


# ── REM (previsiones BCRA: IPC y tipo de cambio) ────────────────────────────

def _curva_rem_actual(tipo: str) -> tuple[str | None, list[dict]]:
    tab = REM_TABS.get(tipo)
    if not tab:
        return None, []
    records = db.leer_rem(tipo) if REM_EN_SUPABASE else sheets.read_records(_sheet_id(), tab)
    if not records:
        return None, []
    ultima_fecha = max(r["FECHA_PRONOSTICO"] for r in records)
    curva = sorted(
        (r for r in records if r["FECHA_PRONOSTICO"] == ultima_fecha),
        key=lambda r: r["PERIODO"],
    )
    return ultima_fecha, curva


@app.route("/api/rem/<tipo>")
def get_rem(tipo):
    if tipo not in REM_TABS:
        return jsonify({"error": f"tipo desconocido: {tipo} (usar 'ipc' o 'fx')"}), 404
    relevamiento, curva = _curva_rem_actual(tipo)
    return jsonify({"relevamiento": relevamiento, "curva": curva})


def _curva_rem_interanual() -> tuple[str | None, list[dict]]:
    """Curva interanual completa (cualquier mes objetivo) del relevamiento
    MÁS RECIENTE — incluye tanto los "dic-YY" (año calendario completo) como
    los anclajes intermedios ("jun-YY", 12/24 meses hacia adelante)."""
    records = db.leer_rem("ipc_interanual") if REM_EN_SUPABASE else sheets.read_records(_sheet_id(), REM_INTERANUAL_TAB)
    if not records:
        return None, []
    ultima_fecha = max(r["FECHA_PRONOSTICO"] for r in records)
    curva = [
        {"PERIODO": r["PERIODO"], "MEDIANA": float(r["MEDIANA"])}
        for r in records if r["FECHA_PRONOSTICO"] == ultima_fecha
    ]
    return ultima_fecha, curva


@app.route("/api/rem/anual")
def get_rem_anual():
    """Solo el subconjunto "dic-YY" (año calendario completo) de la curva
    interanual — la vista simple "cuánto se espera para todo el año"."""
    relevamiento, curva = _curva_rem_interanual()
    anuales = [
        {"anio": int(c["PERIODO"][:4]), "mediana": c["MEDIANA"]}
        for c in curva if c["PERIODO"][5:7] == "12"
    ]
    return jsonify({"relevamiento": relevamiento, "curva": sorted(anuales, key=lambda a: a["anio"])})


@app.route("/api/rem/estimaciones")
def get_rem_estimaciones():
    """Curva mensual continua: dato real de INDEC donde existe, curva mensual
    explícita del REM donde el real todavía no llega, y para lo que ni uno
    ni otro cubren, reparte parejo (raíz N-ésima) contra las anclas
    interanuales del REM (dic/dic + 12/24 meses hacia adelante) — ver
    api/rem_estimaciones.py para el detalle del armado."""
    sid = _sheet_id()
    relevamiento_anual, curva_interanual = _curva_rem_interanual()
    if not curva_interanual:
        return jsonify({"error": "no hay REM interanual cargado todavía (correr refresh de rem)"}), 422

    _, curva_mensual_rem = _curva_rem_actual("ipc")
    inflacion_real = _leer("INFLACION_INDEC")

    reales = [{"PERIODO": r["FECHA"], "VALOR": r["VALOR"]} for r in inflacion_real]
    rem_mensual = [{"PERIODO": r["PERIODO"], "MEDIANA": r["MEDIANA"]} for r in curva_mensual_rem]

    curva = construir_curva_mensual(reales, rem_mensual, curva_interanual)
    resumen_anual = resumen_por_anio(curva, curva_interanual)

    return jsonify({
        "relevamiento_anual": relevamiento_anual,
        "curva": curva,
        "resumen_anual": resumen_anual,
    })


# ── Historial de las últimas 5 publicaciones REM (vista aparte) ────────────
# Aditivo: no lo usa ninguna de las rutas de arriba. Ver api/rem_historial.py.

def _historial_rem(persistir: bool = True) -> list[dict]:
    """Las últimas REM_HISTORIAL_N publicaciones, de la más nueva a la más
    vieja. Las ya guardadas en rem_publicaciones se devuelven tal cual
    (congeladas); las que falten se arman con la metodología existente y,
    si `persistir`, se guardan (la más vieja primero, así la poda deja 5)."""
    if REM_EN_SUPABASE:
        rem_ipc, rem_ia = db.leer_rem("ipc"), db.leer_rem("ipc_interanual")
    else:
        rem_ipc = sheets.read_records(_sheet_id(), REM_TABS["ipc"])
        rem_ia = sheets.read_records(_sheet_id(), REM_INTERANUAL_TAB)
    guardadas: dict[str, dict] = {}
    if REM_EN_SUPABASE:
        try:
            guardadas = {p["fecha_pronostico"]: p for p in db.leer_rem_publicaciones()}
        except Exception as e:  # tabla todavía no creada: se arma al vuelo
            print(f"[rem_historial] sin rem_publicaciones ({e}); se arma al vuelo")
            persistir = False
    reales = None
    for fp in sorted(fechas_publicaciones(rem_ipc, rem_ia)):
        if fp in guardadas:
            continue
        if reales is None:
            reales = _leer("INFLACION_INDEC")
        pub = armar_publicacion(fp, rem_ipc, rem_ia, reales)
        guardadas[fp] = pub
        if persistir and REM_EN_SUPABASE:
            try:
                db.guardar_rem_publicacion(pub, REM_HISTORIAL_N)
            except Exception as e:
                print(f"[rem_historial] no se pudo guardar {fp}: {e}")
    return [guardadas[fp] for fp in sorted(guardadas, reverse=True)[:REM_HISTORIAL_N]]


@app.route("/api/rem/historial")
def get_rem_historial():
    pubs = _historial_rem()
    return jsonify({"publicaciones": [
        {"fecha_pronostico": p["fecha_pronostico"], "curva": p["curva"]} for p in pubs]})


# ── Proyección (relación histórica con CER/dólar + curva REM) ──────────────

@app.route("/api/proyectar")
def get_proyeccion():
    familia = request.args.get("familia")
    if familia not in PROYECTABLES:
        return jsonify({
            "error": f"familia no proyectable: {familia} (usar: {', '.join(sorted(PROYECTABLES))})"
        }), 404

    cfg = SERIES[familia]
    objetivo = _leer(cfg["tab"])
    cer = _leer("CER")
    dolar = _leer(DOLAR_TAB)

    modelo = estimar_modelo(objetivo, cfg["fecha_col"], cfg["valor_col"], cer, dolar)
    if modelo is None:
        return jsonify({
            "error": "no hay suficiente historia en común (mínimo 6 meses) para estimar el modelo"
        }), 422

    _, curva_ipc = _curva_rem_actual("ipc")
    _, curva_fx = _curva_rem_actual("fx")
    curva_proyectada = proyectar(modelo, curva_ipc, curva_fx)

    return jsonify({"modelo": modelo, "proyeccion": curva_proyectada})


# ── Ajuste / comparación genérico ───────────────────────────────────────────

# Materiales puntuales elegibles como divisor en el selector de ajuste (ej.
# "hora de Oficial ÷ barra de hierro") — se toma el ÚLTIMO precio conocido
# de cada uno vía el mismo merge_asof que ya usa ajuste.py, sin importar que
# haya muchos más puntos de mano de obra que de material.
INDICES_MATERIALES = {
    "hierro": ("23", "HIERRO Aº TORS.Ø 10-BR X 12MT."),
    "cemento": ("23", "CEMENTO PORTLAND X 25 KG. (LOMA NEGRA)-25"),
    "ladrillo": ("23", "LADRILLO HUECO DE 1º 18X18X25-5"),
}


def _construir_indice_nivel(registros_pct: list[dict], fecha_col: str, valor_col: str, base: float = 100.0) -> list[dict]:
    """CER/UVA ya vienen como nivel acumulado (un valor tipo 806.99), pero
    INFLACION_INDEC solo tiene la variación % mensual — para poder usarlo
    como divisor en /api/ajustar (que asume un nivel, no un %) hay que
    encadenarlo en un índice propio (base 100 en la primera fecha de la
    serie, igual criterio que usaba Juan en su Excel)."""
    filas = sorted(registros_pct, key=lambda r: r[fecha_col])
    nivel = base
    resultado = []
    for r in filas:
        valor = r.get(valor_col)
        if valor in (None, ""):
            continue
        nivel *= (1 + float(valor) / 100)
        resultado.append({fecha_col: r[fecha_col], valor_col: round(nivel, 4)})
    return resultado


def _serie_indice(nombre_indice: str):
    """Devuelve (records, fecha_col, valor_col) para un nombre de índice elegible en el selector de ajuste."""
    if nombre_indice in ("cer", "uva"):
        cfg = SERIES[nombre_indice]
        return _leer(cfg["tab"]), cfg["fecha_col"], cfg["valor_col"]
    if nombre_indice == "ipc":
        return _resolver_familia("ipc_nivel")
    if nombre_indice in DOLAR_COLUMNAS:
        return _leer(DOLAR_TAB), "FECHA", DOLAR_COLUMNAS[nombre_indice]
    if nombre_indice in INDICES_MATERIALES:
        id_prov, descripcion = INDICES_MATERIALES[nombre_indice]
        registros = _cotizaciones_material(id_prov, descripcion)
        return registros, "FECHA", "PRECIO"
    # Cualquier otra familia resoluble (ej. "salarios:INDICE_TOTAL",
    # "cac:COSTO_CONSTRUCCION") sirve también como divisor — para poder
    # armar ratios como "alquiler ÷ salario" o "alquiler ÷ costo de
    # construcción" sin duplicar la lógica de resolución.
    return _resolver_familia(nombre_indice)


def _resolver_familia(familia: str, item: str | None = None):
    """Devuelve (records, fecha_col, valor_col) para cualquier familia elegible:
      - "cer", "uocra", ...        -> serie propia de SERIES (una columna fija)
      - "apymeco:MATERIALES"  -> columna elegida dentro de una hoja multi-columna
      - "cac:MANO_DE_OBRA"
      - "dolar:dolar_blue"         -> una cotización dentro de la hoja DOLAR
      - "mat:43" (+ item=...)       -> cotizaciones de un proveedor de Obra, filtradas
                                       opcionalmente a un material puntual (DESCRIPCION)
      - "ipc_nivel"                 -> IPC (INDEC) encadenado a nivel (base 100), igual
                                       criterio que CER/UVA/UOCRA — para poder comparar
                                       visualmente contra dólar/CAMARCO/APYMECO/salarios,
                                       no solo usarlo como divisor
    Devuelve (None, None, None) si no se reconoce."""
    if familia == "ipc_nivel":
        cfg = SERIES["inflacion_indec"]
        registros_pct = _leer(cfg["tab"])
        nivel = _construir_indice_nivel(registros_pct, cfg["fecha_col"], cfg["valor_col"])
        return nivel, cfg["fecha_col"], cfg["valor_col"]

    if familia in SERIES:
        cfg = SERIES[familia]
        return _leer(cfg["tab"]), cfg["fecha_col"], cfg["valor_col"]

    if ":" in familia:
        tipo, sub = familia.split(":", 1)

        if tipo in SERIES_MULTI_COLUMNA:
            cfg = SERIES_MULTI_COLUMNA[tipo]
            col = sub if sub in cfg["columnas"] else cfg["columnas"][0]
            return _leer(cfg["tab"]), cfg["fecha_col"], col

        if tipo == "dolar":
            col = DOLAR_COLUMNAS.get(sub)
            if not col:
                return None, None, None
            return _leer(DOLAR_TAB), "FECHA", col

        if tipo == "mat":
            registros = _cotizaciones_material(sub, item)
            return registros, "FECHA", "PRECIO"

    return None, None, None


# ── MORA Y DESCUENTO DE CERTIFICADOS ────────────────────────────────────────
# Juan, 2026-09-10. El motor esta en `mora.py`; aca solo se le acerca la serie.
#
# Las tasas ofrecidas son las que un contrato de obra puede nombrar de verdad.
# ⚠ USO_JUSTICIA va primera porque es la que aplican los juzgados, y es la
# unica del grupo que es un INDICE — el motor lo sabe y no la capitaliza dos
# veces.
TASAS_MORA = [
    ("uso_justicia", "USO_JUSTICIA", "Uso de justicia (Com. 14.290)", True),
    ("tm20", "TM20", "TM20 · plazos fijos +20 millones", False),
    ("badlar", "BADLAR", "BADLAR · bancos privados", False),
    ("tamar", "TAMAR", "TAMAR · desde oct-2024", False),
    ("adelantos_grandes", "ADELANTOS_GRANDES",
     "Adelantos en cuenta 1-7 días (10M+)", False),
    ("adelantos", "ADELANTOS_CTA_CTE", "Adelantos en cuenta corriente", False),
    ("tim", "TIM", "TIM · intereses moratorios (CCC 768)", False),
]
_TASAS_MORA = {c: (tab, nombre, es_idx) for c, tab, nombre, es_idx in TASAS_MORA}


@app.route("/api/obra-publica/catalogo")
def obra_publica_catalogo():
    """INDEC obra pública + DPO Corrientes: el buscador filtra en la página."""
    return jsonify(db.op_catalogo())


@app.route("/api/obra-publica/serie")
def obra_publica_serie():
    fuente = request.args.get("fuente", "")
    if fuente not in db.OP_FUENTES:
        return jsonify({"error": f"fuente desconocida: {fuente}"}), 404
    return jsonify(db.op_serie(fuente, request.args))


# ── Subir la planilla de DPO (Juan, 24/12/2026: «nos mandan y voy a tener que
# subir») ─────────────────────────────────────────────────────────────────────
# Dos pasos, como en la ventana: «revisar» lee el archivo, lo guarda tal cual y
# dice qué entraría SIN escribir; «cargar» lo carga, por su hash (no se vuelve a
# subir). La misma lógica que el job de correo, en api/dpo_planillas.py.

@app.route("/api/obra-publica/dpo/revisar", methods=["POST"])
def dpo_revisar():
    import dpo_planillas
    f = request.files.get("archivo")
    if not f:
        return jsonify({"estado": "error", "mensaje": "falta el archivo"}), 400
    contenido = f.read()
    foto = request.form.get("foto") or dt.date.today().isoformat()
    r = dpo_planillas.procesar(contenido, f.filename or "planilla.xls", origen="ventana",
                               foto=foto, escribir=False)
    return jsonify(r), (400 if r["estado"] == "error" else 200)


@app.route("/api/obra-publica/dpo/cargar", methods=["POST"])
def dpo_cargar():
    import dpo_planillas
    d = request.get_json(silent=True) or {}
    p = dpo_planillas.archivo_por_sha(d.get("sha", ""))
    if not p:
        return jsonify({"estado": "error", "mensaje": "no encuentro el archivo revisado: subilo de nuevo"}), 404
    aceptar = {str(c) for c in d.get("aceptar") or []}
    r = dpo_planillas.procesar(p.read_bytes(), p.name.split("__", 1)[-1], origen="ventana",
                               foto=d.get("foto") or dt.date.today().isoformat(), aceptar=aceptar)
    if r["estado"] == "cargada":
        db._cache_bust("ancha:op_catalogo")   # el buscador tiene que ver el mes nuevo ya
    return jsonify(r), (400 if r["estado"] == "error" else 200)


@app.route("/api/obra-publica/dpo/planillas")
def dpo_planillas_lista():
    import dpo_planillas
    return jsonify(list(reversed(dpo_planillas.registro()))[:20])


@app.route("/api/mora/tasas")
def mora_tasas():
    """Que tasas se pueden elegir, con desde/hasta reales de cada una.

    ⚠ Se informa el rango QUE HAY, no el que deberia haber: elegir TAMAR para
    un certificado de 2019 tiene que poder verse antes de calcular, no despues.
    """
    out = []
    for clave, tab, nombre, es_idx in TASAS_MORA:
        try:
            v = db.leer_serie_simple(tab)
        except Exception:
            v = []
        out.append({"clave": clave, "nombre": nombre, "es_indice": es_idx,
                    "n": len(v),
                    "desde": v[0]["FECHA"] if v else None,
                    "hasta": v[-1]["FECHA"] if v else None})
    return jsonify(out)


@app.route("/api/mora")
def get_mora():
    """?monto=&desde=&hasta=&tasa=&modo=mora|descuento&dias_anio=365"""
    import mora as _mora
    clave = (request.args.get("tasa") or "uso_justicia").strip()
    if clave not in _TASAS_MORA:
        return jsonify({"error": "tasa desconocida: %s" % clave}), 404
    tab, nombre, es_idx = _TASAS_MORA[clave]
    try:
        monto = float(request.args.get("monto") or 0)
    except ValueError:
        return jsonify({"error": "monto invalido"}), 400
    desde, hasta = request.args.get("desde"), request.args.get("hasta")
    if not desde or not hasta:
        return jsonify({"error": "faltan desde y hasta"}), 400
    dias_anio = request.args.get("dias_anio", default=365, type=int)
    valores = db.leer_serie_simple(tab)
    fn = _mora.descontar if request.args.get("modo") == "descuento" else _mora.calcular
    r = fn(monto, desde, hasta, tab, valores, es_indice=es_idx,
           dias_anio=dias_anio)
    if "error" in r:
        return jsonify(r), 400
    r["tasa_nombre"] = nombre
    return jsonify(r)


# ── DESCUENTO DE CERTIFICADOS DE OBRA PÚBLICA (índice diario BNA) ───────────
# Juan, 2026-09-10. Pestaña aparte de Mora, y no una tasa más de su menú,
# porque la conversión TNA→diaria es OTRA (ver el encabezado de
# `descuento_certificados.py`): mora.py hace TNA/365 y acá se pasa por la TNM
# del Banco Nación. Sobre 4 años la diferencia llega al 10 % del interés.
#
# ⚠ Acá solo se le acercan las series del BCRA; la regla y la fórmula viven
# en el motor. El spread (+10,00 / +7,00 / +6,50) es del BNA, no nuestro.
def _series_base_descuento():
    out = {}
    for tab in ("TAMAR", "BADLAR", "TM20"):
        try:
            out[tab] = db.leer_serie_simple(tab)
        except Exception:
            out[tab] = []
    return out


def _publicado_de_query():
    """El índice PUBLICADO por CAMARCO, del tomador que se haya elegido.

    ⚠ LA COLUMNA DEPENDE DEL TOMADOR, y no es un detalle cosmético: al
    09/09/2026 el índice de Grandes Inversores vale 43.756 y el de MiPyME
    25.719. Servir la columna equivocada no da un número parecido, da otro.
    """
    mip = request.args.get("mipyme") in ("1", "true", "si")
    suf = "MIPYME" if mip else "GRANDES"
    out = {}
    for clave, tab in (("indices", "CERT_BNA_IND_" + suf),
                       ("tnas", "CERT_BNA_TNA_" + suf)):
        try:
            out[clave] = db.leer_serie_simple(tab)
        except Exception:
            out[clave] = []
    return out


def _regimen_previo_de_query():
    """Tramo anterior al primer régimen relevado, declarado a mano desde la
    pantalla.

    ⚠ Antes de esa fecha no hay régimen. Si el usuario declara uno se usa,
    pero sale marcado `confirmado: False` y la pantalla lo dice: un número
    calculado con una regla supuesta tiene que verse distinto de uno
    calculado con la regla oficial.
    """
    base = (request.args.get("previo_base") or "").strip().upper()
    if not base:
        return None
    try:
        spread = float(request.args.get("previo_spread") or 0)
    except ValueError:
        spread = 0.0
    return {
        "id": "declarado",
        "desde": request.args.get("previo_desde") or "2001-01-01",
        "hasta": (dt.date.fromisoformat(dcert.PRIMER_REGIMEN)
                  - dt.timedelta(days=1)).isoformat(),
        "base": base, "spread_pp": spread, "spread_pp_mipyme": None,
        "lag_habiles": request.args.get("previo_lag", default=5, type=int),
        "confirmado": False,
        "norma": "declarado desde la pantalla",
        "fuente": "DECLARADO A MANO — sin confirmar contra BNA/Boletín Oficial",
        "color": "#8a8a8a",
    }


@app.route("/api/descuento-certificados")
def get_descuento_certificados():
    """?monto=&desde=&hasta=&capitalizar=1|0&modo=mora|descuento

    Devuelve SIEMPRE las dos lecturas (`compuesto` y `simple`) más el
    desglose por tramo de régimen. `capitalizar` solo elige cuál va en las
    claves planas, para no romper a quien ya consume esto.

    Opcional, para el tramo sin régimen relevado:
        &previo_base=BADLAR&previo_spread=10&previo_desde=2018-01-01
    """
    desde, hasta = request.args.get("desde"), request.args.get("hasta")
    if not desde or not hasta:
        return jsonify({"error": "faltan desde y hasta"}), 400
    try:
        monto = float(request.args.get("monto") or 0)
    except ValueError:
        return jsonify({"error": "monto inválido"}), 400
    capitalizar = (request.args.get("capitalizar", "1") not in ("0", "false", "no"))
    r = dcert.calcular(
        monto, desde, hasta, _series_base_descuento(),
        capitalizar=capitalizar,
        modo=request.args.get("modo") or "mora",
        regimen_previo=_regimen_previo_de_query(),
        base=request.args.get("base", default=100.0, type=float),
        mipyme=request.args.get("mipyme") in ("1", "true", "si"),
        fuente=request.args.get("fuente") or "auto",
        publicado=_publicado_de_query(),
    )
    if "error" in r:
        return jsonify(r), 400
    return jsonify(r)


@app.route("/api/descuento-certificados/serie")
def get_descuento_certificados_serie():
    """La tabla día por día: fecha, TNA, TNM, tasa diaria e índice acumulado.

    Es la planilla que CAMARCO publica para socios, reconstruida con BCRA+BNA.
    Cada fila trae `regimen_id` y `color`: la pantalla pinta, no adivina.
    """
    desde, hasta = request.args.get("desde"), request.args.get("hasta")
    if not desde or not hasta:
        return jsonify({"error": "faltan desde y hasta"}), 400
    r = dcert._filas_empalmadas(
        desde, hasta, _series_base_descuento(), None,
        request.args.get("base", default=100.0, type=float),
        _regimen_previo_de_query(),
        request.args.get("mipyme") in ("1", "true", "si"),
        request.args.get("fuente") or "auto",
        _publicado_de_query(),
    )
    if "error" in r:
        return jsonify(r), 400
    return jsonify(r)


@app.route("/api/descuento-certificados/regimenes")
def get_descuento_certificados_regimenes():
    """Qué regla rige en cada tramo, con qué color se pinta y de qué fuente
    sale — para mostrarlo en la pantalla ANTES de calcular, no después de que
    alguien pregunte.

    ⚠ Devuelve el rango de CADA serie base, no solo el de TAMAR. El régimen
    viejo se para en BADLAR: decir hasta dónde llega TAMAR y callar BADLAR
    dejaba media pantalla sin respaldo visible.
    """
    series = {}
    for tab in sorted({str(r["base"]).upper() for r in dcert.REGIMENES}):
        try:
            v = db.leer_serie_simple(tab)
        except Exception:
            v = []
        series[tab] = {"n": len(v),
                       "desde": v[0]["FECHA"] if v else None,
                       "hasta": v[-1]["FECHA"] if v else None}
    for tab in ("CERT_BNA_IND_GRANDES", "CERT_BNA_IND_MIPYME"):
        try:
            v = db.leer_serie_simple(tab)
        except Exception:
            v = []
        series[tab] = {"n": len(v),
                       "desde": v[0]["FECHA"] if v else None,
                       "hasta": v[-1]["FECHA"] if v else None}
    return jsonify({
        "regimenes": dcert.REGIMENES,
        "publicada": {"fuente": dcert.FUENTE_PUBLICADA,
                      "color": dcert.COLOR_PUBLICADA,
                      "desde": series["CERT_BNA_IND_GRANDES"]["desde"],
                      "hasta": series["CERT_BNA_IND_GRANDES"]["hasta"]},
        "primer_regimen": dcert.PRIMER_REGIMEN,
        "color_sin_regimen": dcert.COLOR_SIN_REGIMEN,
        "variantes_abiertas": dcert.VARIANTES_ABIERTAS,
        "series": series,
        # compat: la pantalla vieja leía `tamar` suelto
        "tamar": series.get("TAMAR", {"n": 0, "desde": None, "hasta": None}),
    })



@app.route("/api/ajustar")
def get_ajustado():
    familia = request.args.get("familia")
    indice = request.args.get("indice", "ninguno")
    item = request.args.get("item")

    base, base_fecha, base_valor = _resolver_familia(familia or "", item)
    if base is None:
        return jsonify({"error": f"familia desconocida: {familia}"}), 404

    if indice == "ninguno":
        resultado = ajustar(base, None, base_fecha, base_valor, modo="nominal")
    else:
        idx_records, idx_fecha, idx_valor = _serie_indice(indice)
        if idx_records is None:
            return jsonify({"error": f"índice desconocido: {indice}"}), 404
        resultado = ajustar(base, idx_records, base_fecha, base_valor, idx_fecha, idx_valor, modo="ratio")

    return jsonify(resultado)


# ── Resumen (MTD/YTD/1A/5A/TIR + variación entre dos fechas cualquiera) ─────

# Series del Resumen que son TASAS o PUNTOS, no precios: dividirlas por un
# dólar o por el CER no tiene sentido. Con ?ajuste= se devuelven nominales y
# marcadas `sin_ajuste` (ver es_resumen_sin_ajuste en el front).
RESUMEN_NO_AJUSTABLES_PREFIJOS = ("caucion:", "bna_tasas:", "cert_bna_tna", "riesgo_pais")
RESUMEN_AJUSTES = {"dolar_oficial", "dolar_mep", "cer", "ipc"}


@app.route("/api/resumen")
def get_resumen():
    # ?ajuste= (2026-11-26): Resumen "en términos de" dólar oficial, MEP, CER o
    # IPC — cada serie ÷ el índice con ajustar() (lo mismo que el selector
    # "Ajustar por" de las otras pestañas). Sin parámetro, igual que siempre.
    ajuste = request.args.get("ajuste") or "ninguno"
    if ajuste != "ninguno" and ajuste not in RESUMEN_AJUSTES:
        return jsonify({"error": f"ajuste desconocido: {ajuste}"}), 404
    idx = _serie_indice(ajuste) if ajuste != "ninguno" else None
    filas = []
    for nombre, familia in RESUMEN_SERIES:
        records, fecha_col, valor_col = _resolver_familia(familia)
        extra = {}
        if idx and records:
            if familia.startswith(RESUMEN_NO_AJUSTABLES_PREFIJOS):
                extra = {"sin_ajuste": True}
            else:
                records = ajustar(records, idx[0], fecha_col, valor_col, idx[1], idx[2], modo="ratio")
                fecha_col, valor_col = "fecha", "valor"
        r = resumen_serie(records or [], fecha_col or "FECHA", valor_col or "VALOR")
        filas.append({"familia": familia, "nombre": nombre, **(r or {}), **extra})
    return jsonify(filas)


# ── Publicación diaria del Resumen ──────────────────────────────────────────
# Snapshot por día del Resumen, para alimentar la página pública.
#
# 2026-08-02: **va a Supabase, ya no a la Sheet pública.** Decisión de Juan al
# ver que el front se publica por Vercel: un estático puede leer Supabase
# directo con la *publishable key* — mismo patrón que ya usa Market Suite
# (login Supabase Auth + RLS, establecido 2026-07-29). Ventajas concretas:
#   - el dato sale **en vivo**; la Sheet mostraba la foto del último job
#   - se cae una dependencia de OAuth (el token vence cada 7 días en Testing)
#   - desaparece un paso que podía fallar callado
# Drive queda SOLO para el backup periódico de la regla de 2 años
# (RETENCION_DATOS.md), no como camino de publicación.
#
# `indices_resumen_publico` es la ÚNICA tabla con policy de lectura para
# `anon`. El resto del negocio no se expone: el front usa la publishable key,
# nunca la service_role.
PUBLICO_RESUMEN_COLS = [
    "clave", "fecha_publicacion", "familia", "nombre",
    "ultimo_valor", "ultima_fecha", "mom", "d30", "ytd", "yoy", "yoy_anualizada", "a5",
]


def publicar_resumen():
    hoy = dt.date.today().isoformat()
    # Si en esta corrida no entró nada en ninguna serie, el resumen daría lo mismo que la
    # publicación anterior (se calcula contra la última fecha de cada serie, no contra hoy)
    # y la página lee la última: no se vuelve a leer todo para escribir lo mismo
    # (15/12/2026). Suelto, por HTTP, publica siempre.
    # Las internas no están en el resumen: que sumen un mes no es motivo para republicarlo.
    if SERIES_CON_NUEVOS is not None and not (SERIES_CON_NUEVOS - SERIES_INTERNAS) and not RELEER_TODO:
        print("[scheduler] RESUMEN público: sin datos nuevos en ninguna serie, "
              "queda la publicación anterior")
        return

    filas = []
    for nombre, familia in RESUMEN_SERIES:
        records, fecha_col, valor_col = _resolver_familia(familia)
        r = resumen_serie(records or [], fecha_col or "FECHA", valor_col or "VALOR")
        if not r:
            continue
        r = {k.lower(): v for k, v in r.items()}
        filas.append({
            "clave": f"{hoy}|{familia}", "fecha_publicacion": hoy,
            "familia": familia, "nombre": nombre,
            **{c: r.get(c) for c in PUBLICO_RESUMEN_COLS[4:]},
        })

    n = db.upsert_resumen_publico(filas)
    print(f"[scheduler] RESUMEN público: {n} filas en Supabase (indices_resumen_publico)")


@app.route("/api/variacion")
def get_variacion():
    familia = request.args.get("familia")
    indice = request.args.get("indice")  # opcional: mismo "ajuste" que ya está graficado (ej. "ipc", "cer")
    item = request.args.get("item")
    desde = request.args.get("desde")
    hasta = request.args.get("hasta")
    if not (familia and desde and hasta):
        return jsonify({"error": "faltan parámetros: familia, desde, hasta (YYYY-MM-DD)"}), 400

    records, fecha_col, valor_col = _resolver_familia(familia, item)
    if records is None:
        return jsonify({"error": f"familia desconocida: {familia}"}), 404

    if indice and indice != "ninguno":
        idx_records, idx_fecha, idx_valor = _serie_indice(indice)
        if idx_records is None:
            return jsonify({"error": f"índice desconocido: {indice}"}), 404
        # La calculadora tiene que operar sobre la MISMA serie que está
        # graficada (ej. "cemento ÷ IPC"), no sobre el precio nominal del
        # cemento — se arma primero el ratio (igual que /api/ajustar) y
        # recién ahí se busca el valor "asof" en cada fecha pedida.
        records = ajustar(records, idx_records, fecha_col, valor_col, idx_fecha, idx_valor, modo="ratio")
        fecha_col, valor_col = "fecha", "valor"

    r = calcular_variacion(records, fecha_col, valor_col, desde, hasta)
    if r is None:
        return jsonify({"error": "no hay datos suficientes en ese rango"}), 422
    return jsonify(r)


# ── Refresh manual + scheduler ──────────────────────────────────────────────

def _refrescar_series_bcra(lista):
    for tab, fetch_fn in lista:
        # Solo lo nuevo: la API del BCRA acepta `desde`. Las diarias con 15 días de
        # margen; la inflación es mensual y sale con atraso, así que va con el general.
        desde = _desde_de(tab, MARGEN_DIAS if tab == "INFLACION_INDEC" else 15)
        serie = fetch_fn(desde=desde)
        rows = [{"FECHA": r["fecha"], "VALOR": r["valor"]} for r in serie]
        n = _guardar_simple(tab, rows)
        print(f"[scheduler] {tab} +{n} filas")


def refrescar_bcra_diarias():
    _refrescar_series_bcra(SERIES_BCRA_DIARIAS)


def refrescar_bcra_mensuales():
    _refrescar_series_bcra(SERIES_BCRA_MENSUALES)


def refrescar_tim():
    serie = tim.fetch_tim()
    n = _guardar_simple("TIM", serie)
    print(f"[scheduler] TIM +{n} filas")


def refrescar_riesgo_pais():
    serie = argentinadatos.fetch_riesgo_pais()
    n = _guardar_simple("RIESGO_PAIS", serie)
    print(f"[scheduler] RIESGO_PAIS +{n} filas")


def refrescar_merval():
    """MERVAL, con Investing primero y Yahoo de respaldo.

    ⚠ DOS FUENTES PORQUE UNA TE PUEDE CERRAR LA PUERTA SIN AVISAR. El
    2026-09-08 Investing empezo a devolver 403 y la serie quedo clavada en
    julio: la unica señal fue que la sincronizacion diaria fallaba en un
    renglon, y nadie la miraba. Juan: *«no puede ser que no exista página que
    publique esto»* — y no lo era: Yahoo publica `^MERV` entero desde 1996,
    con un GET pelado.

    Se intenta Investing primero porque es la que ya venia poblando la serie y
    no tiene sentido cambiarle la fuente a los datos historicos por gusto. Si
    falla, entra Yahoo y SE DICE cual se uso: dos fuentes silenciosas serian
    una sola fuente y un misterio.
    """
    fuente, serie, error = "investing", [], None
    desde = _desde_de("MERVAL", 15)      # solo lo nuevo (15/12/2026); None = desde el principio
    try:
        serie = investing.fetch_merval(desde or "2000-01-01")
    except Exception as e:
        error = f"{type(e).__name__}: {str(e)[:90]}"
        fuente = "yahoo"
        serie = yahoo.fetch_merval(desde)
    n = _guardar_simple("MERVAL", serie)
    if error:
        print(f"[scheduler] MERVAL: investing fallo ({error}) -> se uso yahoo")
    print(f"[scheduler] MERVAL +{n} filas (fuente: {fuente})")


def refrescar_apymeco():
    """El indice APYMECO, que estaba parado en feb-2026 con 197 dias de atraso.

    ⚠ NO ERA UN JOB ROTO: ERA QUE NO HABIA JOB. La serie se cargo una vez desde
    `CONST_2.xlsx` (ver `api/migrar_historico.py`) y nunca tuvo scraper ni
    entrada en la cadena. Mientras tanto seguia ofreciendose como indice
    pactable en `/api/redet/series`, asi que se podia firmar un contrato contra
    algo que nadie actualizaba.

    ⚠ SOLO DOS COLUMNAS. La pagina publica el indice general y el $/m2; el Excel
    historico tenia ademas MATERIALES, MANO_DE_OBRA y PROVISIONES, que APYMECO
    no publica ahi. Los meses nuevos entran con esas tres en NULL a proposito:
    NULL dice "aca no se publica" y rellenarlas con el ultimo valor conocido
    fabricaria una apertura que nadie publico. Juan (13/09/2026) va a pasar la
    publicacion cada tanto para completarlas a mano.

    ⚠ VARIACION_MENSUAL NO SE GUARDA aunque la pagina la traiga: sale de dividir
    dos indices que ya estan en la tabla, y un derivado guardado al lado de su
    fuente termina discrepando por redondeo sin que nadie sepa cual vale.

    ⚠ SE VERIFICO QUE ES EL MISMO INDICE antes de extenderlo: los 7 meses que
    solapan con la base (ago-2025 a feb-2026) coinciden al centavo. Si no
    hubieran coincidido, seria otra serie y pegarla habria roto el historico.
    """
    serie = apymeco.fetch_apymeco()
    n = _guardar_ancha("APYMECO", ["INDICE_GENERAL", "PESOS_M2"], serie)
    print(f"[scheduler] APYMECO +{n} filas · "
          f"hasta {serie[-1]['FECHA'] if serie else '-'} · "
          f"materiales/mano de obra/provisiones NO se publican ahi")


def refrescar_cac():
    serie = camarco.fetch_cac()
    headers = ["COSTO_CONSTRUCCION", "MATERIALES", "MANO_DE_OBRA"]
    n = _guardar_ancha("CAC", headers, serie)
    print(f"[scheduler] CAC +{n} filas (CAMARCO/cifrasonline no siempre tiene el último mes)")

    # ⚠ EL FLAG DE PROVISORIO VA APARTE Y NO PUEDE TUMBAR LA CARGA. Los valores
    # salen de la API de iKiwi; el asterisco, de la planilla de cifrasonline
    # (la API no lo trae). Son dos fuentes: si la segunda no contesta, los
    # valores igual entraron y el flag queda sin registrar —que es NO SABEMOS,
    # no "definitivo"—. Reventar acá dejaría la serie sin actualizar por un
    # dato accesorio.
    try:
        flags = camarco.fetch_cac_provisorios()
        r = db.guardar_provisorios("CAC", flags)
        prov = [f["FECHA"] for f in flags if f["PROVISORIO"]]
        print(f"[scheduler] CAC provisorios: {len(prov)} meses marcados "
              f"({', '.join(prov) or '-'}) · nuevos {r['nuevos']} · "
              f"pasaron a definitivo o a provisorio {r['cambios']}")
    except Exception as e:
        print(f"[scheduler] CAC provisorios: NO se pudo leer el flag ({e}). "
              f"Los valores se cargaron igual; el flag queda sin registrar.")


def _guardar_escala(tab, headers, filas, fuente):
    """Escalas de convenio: agrega los meses nuevos y corrige solo los que un
    acuerdo o una resolución posterior cambió, dejando constancia."""
    r = db.corregir_valores_ancha(tab, filas, headers, fuente, "escala reemplazada por una publicación posterior")
    print(f"[scheduler] {tab} +{r['nuevos']} valores, {r['corregidos']} corregidos (hasta {filas[-1]['FECHA']})")


def refrescar_comercio():
    _guardar_escala("COMERCIO", comercio.HEADERS_SERIE, comercio.fetch(releer=RELEER_TODO), "Circulares FAECYS, CCT 130/75")


def refrescar_casas_particulares():
    _guardar_escala("CASAS_PARTICULARES", casas_particulares.COLUMNAS, casas_particulares.fetch(releer=RELEER_TODO),
                    "Resoluciones CNTCP")


def refrescar_camarco_vial():
    """Indicador vial de CAMARCO, del PDF mensual. Solo agrega los meses que faltan."""
    serie = camarco_vial.fetch()
    n = _guardar_ancha("CAMARCO_VIAL", ["SIN_GF", "CON_GF"], serie)
    r = db.guardar_provisorios("CAMARCO_VIAL", serie)
    print(f"[scheduler] CAMARCO_VIAL +{n} valores (hasta {serie[-1]['FECHA']}) · "
          f"provisorios: {r['nuevos']} nuevos, {r['cambios']} cambios")


def _guardar_interna(tab, columnas, filas, fuente) -> dict:
    """Agrega lo nuevo, CORRIGE los meses que la fuente cambió (con constancia en
    `series_correcciones`) y anota cuáles siguen provisorios. Compara la base:
    bajan los conteos, nunca la serie."""
    r = db.sincronizar_ancha(tab, filas, columnas, fuente, "la fuente cambió un mes ya publicado")
    p = db.sincronizar_provisorios(tab, filas)
    if p.get("error"):
        print(f"[scheduler] {tab} provisorios: {p['error']}")
    _anotar(tab, r["nuevos"] + r["corregidos"])
    print(f"[scheduler] {tab} +{r['nuevos']} valores, {r['corregidos']} corregidos (hasta {filas[-1]['FECHA']}) · "
          f"provisorios: {p['nuevos']} nuevos, {p['cambios']} cambios")
    return {**r, "provisorios": p}


def _refrescar_interna(tab, lector, fuente):
    """⚠ LA PRIMERA CARGA NO SE HACE SOLA. Con la serie vacía no escribe nada: la primera va
    a mano, con respaldo y el OK de Juan (`cargar_camarco_gasoil.py --aplicar`). Así
    desplegar el código no carga la base en la próxima corrida de todas las fuentes."""
    if db.ultima_fecha(tab) is None:        # antes de salir a internet
        print(f"[scheduler] {tab}: falta la primera carga (cargar_camarco_gasoil.py); no se escribió nada")
        return
    filas, marca = lector.fetch(releer=RELEER_TODO)
    if not filas:
        print(f"[scheduler] {tab}: sin novedad, la fuente no republicó")
        return
    _guardar_interna(tab, lector.COLUMNAS_SERIE, filas, fuente)
    lector.anotar(marca)                    # después de guardar: si la base falla, se vuelve a leer


FUENTE_INTERNA = {"CAMARCO_INSUMOS_VIALES": "CAMARCO, evolución de precios de insumos viales",
                  "GASOIL_SURTIDOR": "Secretaría de Energía, Res. 314/2016"}


def refrescar_camarco_insumos_viales():
    """Precios medios de insumos viales de CAMARCO, del PDF mensual. SOLO USO INTERNO."""
    _refrescar_interna("CAMARCO_INSUMOS_VIALES", camarco_insumos_viales, FUENTE_INTERNA["CAMARCO_INSUMOS_VIALES"])


def refrescar_gasoil_surtidor():
    """Gasoil en surtidor por ciudad (Secretaría de Energía, Res. 314/2016). SOLO USO INTERNO."""
    _refrescar_interna("GASOIL_SURTIDOR", gasoil_surtidor, FUENTE_INTERNA["GASOIL_SURTIDOR"])


def refrescar_salarios():
    serie = salarios.fetch_salarios()
    headers = ["PRIVADO_REGISTRADO", "PUBLICO", "TOTAL_REGISTRADO", "NO_REGISTRADO", "INDICE_TOTAL"]
    n = _guardar_ancha("SALARIOS", headers, serie)
    print(f"[scheduler] SALARIOS +{n} filas")


def refrescar_icc():
    datos = icc.fetch_icc()
    headers = ["GENERAL", "MATERIALES", "MANO_DE_OBRA", "GASTOS"]
    for clave, serie in datos.items():
        n = _guardar_ancha(f"ICC_{clave}", headers, serie)
        print(f"[scheduler] ICC_{clave} +{n} filas")


def refrescar_indec_op():
    """La base de redeterminación de obra pública: 436 índices POR INSUMO.

    Es otra cosa que `refrescar_icc`, que trae los cuatro capítulos agregados.
    Ningún decreto redetermina con eso: piden el índice del insumo —"acero
    aletado", "caños de PVC", "alquiler de retroexcavadora"—. Ver
    SIBRA_SERVER/MDs/REDETERMINACION__DISENO.md.

    Va a `indec_op_conceptos` / `indec_op_valores` / `indec_op_revisiones`, no a
    `series_valores`: son 436 conceptos con código CPC, jerarquía y origen
    nacional/importado, y meterlos ahí dejaba la pantalla con 470 opciones.
    """
    filas = indec_obra_publica.fetch()
    if not filas:
        # El .xls sigue ahí pero no se pudo leer: cambió el formato. Vale
        # gritarlo — con la tabla vacía nadie liquida nada, pero con la tabla
        # vieja y sin aviso se liquida con índices del mes pasado.
        raise RuntimeError("INDEC_OP: el .xls no devolvió ninguna fila — cambió el formato")

    hoy = dt.date.today().isoformat()
    nuevos, corregidas, confirmadas = cargar_indec_op.registrar_revision(filas, hoy)
    _, cambiadas = cargar_indec_op.guardar(filas)
    ultimo = max(f["periodo"] for f in filas)
    print(f"[scheduler] INDEC_OP último período {ultimo} · {cambiadas} valores "
          f"cambiados · {nuevos} nuevos · {corregidas} corregidos por INDEC · "
          f"{confirmadas} pasaron a definitivo sin cambiar")


# ALQUILER_CABA se BORRO el 2026-09-22 (Juan): la fuente murio en ago-2019.
# Respaldo: H:/My Drive/web_sibra/indices/referencia/ALQUILER_CABA_2013-2019_respaldo.csv
# Para alquileres esta el ICL.


def refrescar_uocra():
    headers = [
        "OFICIAL_ESPECIALIZADO", "OFICIAL", "MEDIO_OFICIAL", "AYUDANTE", "SERENO",
        "OFICIAL_ESPECIALIZADO_NO_REM", "OFICIAL_NO_REM", "MEDIO_OFICIAL_NO_REM",
        "AYUDANTE_NO_REM", "SERENO_NO_REM",
    ]
    serie = uocra.fetch_uocra(releer=RELEER_TODO)
    # ⚠ Un acuerdo trae los meses que vienen (el de sep-2026 trae hasta nov).
    # No se cargan antes de que rijan: `presuapp_actualizar_mano_de_obra` toma
    # el max(fecha) de UOCRA, y con noviembre adentro el catálogo cobraría la
    # hora de noviembre en pleno octubre. El job los levanta solo el mes que
    # empiezan a regir.
    hoy = dt.date.today().isoformat()
    futuros = [f["FECHA"] for f in serie if f.get("FECHA", "") > hoy]
    serie = [f for f in serie if f.get("FECHA", "") <= hoy]
    if futuros:
        print(f"[scheduler] UOCRA: {', '.join(futuros)} todavía no rigen, se cargan ese mes")
    n = _guardar_ancha("UOCRA", headers, serie)
    print(f"[scheduler] UOCRA +{n} filas (algunos meses solo salen como PDF escaneado, sin OCR quedan para carga manual; "
          f"no remunerativo no siempre se puede leer por formato inconsistente del PDF fuente)")

    adicionales = uocra.fetch_adicionales_76_75()
    if UOCRA_ADICIONALES_EN_SUPABASE:
        n2 = db.upsert_uocra_adicionales_bulk(adicionales)
    else:
        adic_headers = ["CLAVE", "CONCEPTO", "VALOR", "UNIDAD", "DESDE", "HASTA"]
        n2 = sheets.upsert_series(_sheet_id(), "UOCRA_ADICIONALES", adic_headers, "CLAVE", adicionales)
    print(f"[scheduler] UOCRA_ADICIONALES +{n2} filas (aporte solidario + contribución empresarial, solo 76/75)")


def refrescar_dolar():
    fila = dolares.fetch_actual()
    headers = ["OFICIAL_COMPRA", "OFICIAL_VENTA", "BLUE_COMPRA", "BLUE_VENTA",
               "MEP_COMPRA", "MEP_VENTA", "CCL_COMPRA", "CCL_VENTA",
               "MAYORISTA_COMPRA", "MAYORISTA_VENTA", "CRIPTO_COMPRA", "CRIPTO_VENTA",
               "TARJETA_COMPRA", "TARJETA_VENTA"]
    n = _guardar_ancha(DOLAR_TAB, headers, [fila])
    print(f"[scheduler] DOLAR +{n} filas")


def refrescar_cpi_usa(desde_anio: int | None = None):
    """CPI de EE.UU. (BLS). Mensual; se piden los dos últimos años (un solo
    pedido de los 25 diarios que da el BLS sin clave). El histórico desde 1996
    se carga con `refrescar_cpi_usa(1996)`."""
    desde_anio = desde_anio or dt.date.today().year - 1
    filas = [{"FECHA": x["fecha"], "VALOR": x["valor"]} for x in cpi_usa.fetch(desde_anio)]
    n = _guardar_simple("CPI_USA", filas)
    print(f"[scheduler] CPI_USA +{n} meses desde {desde_anio}")
    return n


DOLAR_OFICIAL_HEADERS = ["A3500", "BNA_BILLETE_COMPRA", "BNA_BILLETE_VENTA",
                         "BNA_DIVISA_COMPRA", "BNA_DIVISA_VENTA"]


def refrescar_dolar_oficial(desde: dt.date | None = None):
    """A3500 (BCRA) y dólar billete y divisa del Banco Nación, a la hoja DOLAR.

    ⚠ SE PIDEN LOS ÚLTIMOS 15 DÍAS, NO SOLO HOY. Las dos fuentes dan el
    CIERRE del día, y la escritura es append-only (ON CONFLICT DO NOTHING):
    pedir una ventana hace que un día en que el job no corrió se recupere solo
    al siguiente. Y corre a la tarde (ver el scheduler) para no guardar una
    cotización de media mañana que después ya no se corrige.

    El histórico completo (2002/2003 en adelante) lo carga una sola vez
    `api/cargar_dolar_oficial_historico.py`, que llama a esta misma función.
    """
    desde = desde or (dt.date.today() - dt.timedelta(days=15))
    filas: dict[str, dict] = {}
    for x in bcra.fetch_a3500(desde.isoformat()):
        filas.setdefault(x["fecha"], {"FECHA": x["fecha"]})["A3500"] = x["valor"]
    errores = []
    try:
        _, bna = bna_cotizaciones.filas_anchas(desde)
        for f in bna:
            filas.setdefault(f["FECHA"], {"FECHA": f["FECHA"]}).update(f)
    except Exception as exc:  # el A3500 se guarda igual
        errores.append(f"BNA: {exc}")
    n = _guardar_ancha(DOLAR_TAB, DOLAR_OFICIAL_HEADERS, [filas[k] for k in sorted(filas)])
    print(f"[scheduler] DOLAR oficial (A3500 + BNA) +{n} valores desde {desde}"
          + (f" · {'; '.join(errores)}" if errores else ""))
    if errores:
        raise RuntimeError("; ".join(errores))
    return n


def refrescar_caucion():
    # Un solo fetch a BYMA alimenta las dos tablas: el histórico de 4 plazos
    # de referencia (series_valores/CAUCION) y la foto completa en vivo
    # (mercado_curva_cauciones, se pisa entera — no es histórico).
    curva = cauciones.curva_completa()
    fila = cauciones.referencia_desde_curva(curva)
    n = _guardar_ancha(CAUCION_TAB, list(cauciones.PLAZOS_REFERENCIA), [fila])
    m = db.guardar_curva_cauciones(curva)
    print(f"[scheduler] CAUCION +{n} filas históricas, curva completa {m} plazos")


def refrescar_mav():
    # Un fetch por instrumento Y por moneda (cheques y pagarés tienen segmentos
    # distintos, no hay que mezclarlos al elegir la referencia de plazo corto)
    # — el snapshot completo (mercado_tasas_mav) junta todo, el histórico va
    # separado por instrumento a series_valores/CHEQUES y /PAGARES.
    #
    # ⚠ Los headers salen de `columnas_posibles`, no de lo que vino hoy: si un
    # día no opera el segmento 'garantizado', la columna tiene que seguir
    # existiendo o la serie ancha se desarma.
    #
    # 📌 Pedido de Juan (2026-08-09): tener siempre a la vista cheques y
    # pagarés en pesos Y en dólares, por segmento. **Cheques en dólares no
    # existe en MAV** — ver el docstring de `scrapers/mav.py`.
    todas = []
    for instrumento, (tab, monedas) in mav.INSTRUMENTOS.items():
        filas = []
        for moneda in monedas:
            filas += mav.tasas_instrumento(instrumento, moneda)
        todas += filas
        fila_ref = mav.referencia_por_segmento(filas)
        if not fila_ref:
            print(f"[scheduler] {tab} sin datos hoy (fin de semana o feriado)")
            continue
        cols = mav.columnas_posibles(instrumento)
        n = _guardar_ancha(tab, cols, [fila_ref])
        vistos = [c for c in fila_ref if c != "FECHA"]
        print(f"[scheduler] {tab} +{n} filas históricas ({', '.join(vistos)})")
    n = db.guardar_tasas_mav(todas)
    print(f"[scheduler] MAV (cheques/pagarés) {n} filas snapshot")


def backfill_mav(desde: str, hasta: str | None = None) -> dict:
    """Rellena el histórico de CHEQUES y PAGARES pegándole a MAV día por día.

    Se puede porque la API acepta `fecha` para días pasados — relevado el
    2026-08-09, hay al menos dos años disponibles. Antes se creía que era una
    foto irrecuperable del día, y por eso la serie tenía 6 filas.

    Es LENTO a propósito (pausa entre requests): son ~250 días hábiles por año
    y por instrumento. Correrlo una vez, no dejarlo en el scheduler.
    """
    d0 = dt.date.fromisoformat(desde)
    d1 = dt.date.fromisoformat(hasta) if hasta else dt.date.today()
    salida = {}
    for instrumento, (tab, _monedas) in mav.INSTRUMENTOS.items():
        filas = mav.serie_diaria(instrumento, d0, d1)
        n = _guardar_ancha(tab, mav.columnas_posibles(instrumento), filas) if filas else 0
        salida[tab] = {"dias_con_dato": len(filas), "guardadas": n}
        print(f"[backfill] {tab}: {len(filas)} días con dato, {n} guardadas")
    return salida


def backfill_caucion_desde_brokers() -> dict:
    """Rellena el histórico de CAUCION con la tasa REALMENTE pagada, sacada de
    las operaciones de `public.brokers_cauciones`.

    Por qué hace falta: BYMA devuelve **la curva de hoy**, no una serie. El job
    corrió tres días de julio y quedaron 12 filas — y lo no capturado no se
    puede recuperar de BYMA. Pero las cauciones propias sí están guardadas
    desde abril de 2024, con capital, interés y plazo, así que la TNA sale de
    ahí:

        TNA = interes / capital * 365 / (vencimiento - inicio) * 100

    ⚠ Es una tasa **distinta** a la de BYMA: es la que Sibra pagó, no la de
    referencia del mercado. Se guarda en las mismas columnas de plazo porque
    responde la misma pregunta ("a cuánto estaba la caución"), pero conviene
    saber de dónde salió cada tramo — el de BYMA es de fines de julio de 2026.

    Filtro: plazo 1-40 días e interés > 0. Sin eso entran las operaciones que
    vencen el mismo día (plazo 0 → la fórmula explota: aparecen TNAs de 40.000 %).
    """
    if not os.environ.get("SUPABASE_DB_URL"):
        return {"error": "falta SUPABASE_DB_URL — esta serie sale de Supabase, "
                         "no de Sheets"}
    # Cada operación cae en el plazo de referencia más cercano por abajo, así
    # una caución de 3 días alimenta TASA_1D y no TASA_30D.
    sql = """
        with base as (
          select start_date::date d,
                 (maturity_date::date - start_date::date) plazo,
                 capital::numeric cap, interest::numeric intr
            from public.brokers_cauciones
           where currency = 'ARS'
             and capital  ~ '^[0-9.]+$'
             and interest ~ '^-?[0-9.]+$'
        ), ok as (
          select d, plazo, (intr / nullif(cap, 0)) * 365.0 / plazo * 100 tna
            from base
           where plazo between 1 and 40 and cap > 0 and intr > 0
        ), clasificada as (
          select d,
                 case when plazo <= 3  then 'TASA_1D'
                      when plazo <= 10 then 'TASA_7D'
                      when plazo <= 20 then 'TASA_14D'
                      else 'TASA_30D' end col,
                 tna
            from ok
        )
        select d::text fecha, col,
               round(percentile_cont(0.5) within group (order by tna)::numeric, 2) tna
          from clasificada
         group by d, col
         order by d
    """
    por_fecha = {}
    with db.psycopg.connect(os.environ["SUPABASE_DB_URL"],
                            row_factory=db.dict_row) as con:
        for r in con.execute(sql):
            por_fecha.setdefault(r["fecha"], {"FECHA": r["fecha"]})[r["col"]] = float(r["tna"])
    filas = [por_fecha[f] for f in sorted(por_fecha)]
    n = _guardar_ancha(CAUCION_TAB, list(cauciones.PLAZOS_REFERENCIA), filas) if filas else 0
    print(f"[backfill] CAUCION desde brokers_cauciones: {len(filas)} días, {n} guardadas")
    return {"dias": len(filas), "guardadas": n,
            "desde": filas[0]["FECHA"] if filas else None,
            "hasta": filas[-1]["FECHA"] if filas else None}


@app.post("/api/backfill/caucion")
def post_backfill_caucion():
    """Histórico de caución a partir de las operaciones propias de brokers."""
    return jsonify(backfill_caucion_desde_brokers())


@app.post("/api/backfill/mav")
def post_backfill_mav():
    """Backfill del histórico de cheques/pagarés. `?desde=YYYY-MM-DD[&hasta=]`.
    Tarda minutos: es un request por día hábil y por moneda."""
    desde = request.args.get("desde")
    if not desde:
        return jsonify({"error": "falta ?desde=YYYY-MM-DD"}), 400
    try:
        return jsonify(backfill_mav(desde, request.args.get("hasta")))
    except ValueError as e:
        return jsonify({"error": f"fecha inválida: {e}"}), 400


def refrescar_ripte():
    serie = ripte.fetch_serie()
    n = _guardar_ancha("RIPTE", ["RIPTE", "VARIACION_MENSUAL"], serie)
    print(f"[scheduler] RIPTE +{n} filas")


def refrescar_smvm():
    """Salario Minimo Vital y Movil.

    ⚠ NO ES UNA SERIE MENSUAL: cambia cuando sale una resolucion y entre una y
    otra se mantiene. Se guarda la fecha DESDE la que rige cada tramo, asi que
    para una fecha cualquiera hay que tomar el ultimo valor anterior o igual —
    buscar el mes exacto devuelve vacio casi siempre.

    Refresca semanal como el RIPTE: no cambia seguido, pero cuando el Consejo
    del Salario publica una resolucion aparecen 3 o 4 tramos de una.
    """
    serie = smvm.fetch_serie()
    filas = [{"FECHA": x["FECHA"], "VALOR": x["VALOR"]} for x in serie]
    n = _guardar_simple("SMVM", filas)
    if smvm.NO_LEIDAS:
        # se dice, no se traga: la fuente tiene un typo real («2109»)
        print(f"[scheduler] SMVM ⚠ filas ilegibles: {list(smvm.NO_LEIDAS)[:4]}")
    print(f"[scheduler] SMVM +{n} filas")
    # Las dos páginas de arriba dejan huecos (septiembre de 2026: el histórico
    # terminaba en agosto y la oficial arrancaba en octubre). datos.gob.ar lo da
    # mes por mes; va DESPUÉS para que, si no coinciden, quede la de arriba.
    try:
        n2 = _guardar_simple("SMVM", salarios_sector.fetch_smvm(_desde_de("SMVM")))
        print(f"[scheduler] SMVM +{n2} meses de datos.gob.ar")
    except Exception as e:
        print(f"[scheduler] SMVM: no pude completar con datos.gob.ar ({type(e).__name__}: {e})")


def refrescar_salarios_sector():
    """Sueldo promedio por sector: solo los meses nuevos, sin pisar lo cargado
    (Juan, 25/12/2026: «no pisemos en actualizaciones, consume cómputo sin sentido»)."""
    for tab, se in (("SALARIO_SECTOR", True), ("SALARIO_SECTOR_BRUTO", False)):
        filas = salarios_sector.fetch_sectores(sin_estacionalidad=se, desde=_desde_de(tab))
        n = _guardar_ancha(tab, list(salarios_sector.SECTORES), filas)
        print(f"[scheduler] {tab} +{n} valores")


def refrescar_haber_minimo():
    n = _guardar_simple("HABER_MINIMO", salarios_sector.fetch_haber_minimo(_desde_de("HABER_MINIMO")))
    print(f"[scheduler] HABER_MINIMO +{n} meses")


def refrescar_rem():
    sid = _sheet_id()
    datos = bcra_rem.fetch_rem()
    for tipo, tab in REM_TABS.items():
        filas = datos.get(tipo, [])
        if REM_EN_SUPABASE:
            n = db.upsert_rem_bulk(tipo, filas)
        else:
            for f in filas:
                f["CLAVE"] = f"{f['FECHA_PRONOSTICO']}|{f['PERIODO']}"
            n = sheets.upsert_series(sid, tab, REM_HEADERS, "CLAVE", filas)
        print(f"[scheduler] {tab} +{n} filas")

    interanual = datos.get("ipc_interanual", [])
    if REM_EN_SUPABASE:
        n2 = db.upsert_rem_bulk("ipc_interanual", interanual)
    else:
        for f in interanual:
            f["CLAVE"] = f"{f['FECHA_PRONOSTICO']}|{f['PERIODO']}"
        n2 = sheets.upsert_series(sid, REM_INTERANUAL_TAB, REM_INTERANUAL_HEADERS, "CLAVE", interanual)
    print(f"[scheduler] {REM_INTERANUAL_TAB} +{n2} filas")

    # Aditivo: congela la publicación nueva (si la hay) en el historial de 5.
    # Un fallo acá no debe tumbar el refresh del REM de siempre.
    try:
        _historial_rem(persistir=True)
    except Exception as e:
        print(f"[scheduler] historial REM ⚠ {e}")


def refrescar_mano_obra():
    """Los CSV de mano de obra y redeterminacion, a Drive.

    ⚠ POR QUE VA EN `FUENTES_MANUALES` Y NO COMO BOTON NUEVO EN EL PANEL. Es la
    regla de Juan (11/09/2026): lo que corre solo va junto en los schedulers, y
    un boton es para lo que alguien tiene que mirar. Registrado aca, el job
    diario `indices_todo` lo levanta sin que haya que tocar el panel.

    ⚠ Y VA PORQUE SI NO, NO CORRE NUNCA. Los scrapers de CAMARCO y de los topes
    de ARCA quedaron andando pero sin nadie que los llame: la pantalla de mano
    de obra lee los CSV, asi que se habria quedado mostrando el coeficiente y
    los topes del dia que se corrio el export a mano, envejeciendo en silencio.
    Los topes cambian TODOS LOS MESES.

    ⚠ CADA TAREA AISLADA. Si Drive no esta montado en la maquina que corre el
    scheduler, o CAMARCO no contesta, las demas igual tienen que escribir. Una
    excepcion que sube mata las 20 fuentes de `sincronizar_todo`.
    """
    import exportar_drive as ed
    # orden: primero las que salen a internet, despues los volcados de la base
    for nombre in ("topes", "cargas", "acuerdos", "conceptos931",
                   "cac", "uocra", "indec"):
        try:
            ed.TAREAS[nombre](ed.DESTINO)
        except Exception as e:
            print("[scheduler] mano_obra/%s NO se pudo: %s: %s"
                  % (nombre, type(e).__name__, str(e)[:110]))


# Tasas del Banco de la Nación (Juan, 2026-10-16: «una línea de tasa de
# descubierto Banco Nación»). ⚠ EL BNA SOLO PUBLICA LO VIGENTE HOY: cada corrida
# agrega UN día y el que no corre no se recupera (ver scrapers/bna_tasas.py).
# Una serie ANCHA —una columna por producto— con la TNA vigente de cada uno.
BNA_TASAS_COLUMNAS = {
    "BNA_CARTERA_GENERAL": "CARTERA_GENERAL",
    "BNA_ADELANTOS_ACUERDO": "ADELANTOS_ACUERDO",
    "BNA_DESCUBIERTO_SOLICITADO": "DESCUBIERTO_SOLICITADO",
    "BNA_DESCUBIERTO_NO_SOLICITADO": "DESCUBIERTO_NO_SOLICITADO",
    "BNA_DESCUBIERTO_HIPOTECARIA": "DESCUBIERTO_HIPOTECARIA",
    "BNA_PF30_SUCURSAL": "PF30_SUCURSAL",
    "BNA_PF30_ELECTRONICO": "PF30_ELECTRONICO",
    "BNA_PF30_EMPRESAS": "PF30_EMPRESAS",
}


def refrescar_bna_tasas():
    from datetime import date as _date
    from scrapers import bna_tasas
    fila = {"FECHA": _date.today().isoformat()}
    # Cada parte aislada: si cae la página de plazo fijo, las activas igual entran.
    for nombre, fn in (("activas", bna_tasas.fetch_activas), ("pasiva", bna_tasas.fetch_pasiva)):
        try:
            for r in fn():
                col = BNA_TASAS_COLUMNAS.get(r.get("serie"))
                if col and r.get("tna") is not None:
                    fila[col] = r["tna"]
        except Exception as e:
            print(f"[scheduler] BNA_TASAS/{nombre} NO se pudo: {type(e).__name__}: {str(e)[:110]}")
    if len(fila) == 1:
        print("[scheduler] BNA_TASAS sin datos hoy")
        return
    n = _guardar_ancha("BNA_TASAS", list(BNA_TASAS_COLUMNAS.values()), [fila])
    print(f"[scheduler] BNA_TASAS +{n} filas (descubierto no solicitado {fila.get('DESCUBIERTO_NO_SOLICITADO')} % TNA)")


def refrescar_certificados():
    """Índice/TNA de descuento de certificados (CAMARCO). Baja solo si CAMARCO
    republicó (compara URLs); casi siempre termina en «sin novedad»."""
    import cargar_camarco_certificados as cc
    r = cc.sincronizar()
    if r["nuevo"]:
        _anotar("CERT_BNA", 1)
    print("[scheduler] CERT_BNA " + (f"cargado hasta {r['ultimo_dia']} ({r['dias']} días)"
          if r["nuevo"] else f"sin novedad, vigente el de {r['publicado']} (dato hasta {r.get('ultimo_dia')})"))


FUENTES_MANUALES = {
    "bcra_diarias": refrescar_bcra_diarias,
    "bcra_mensuales": refrescar_bcra_mensuales,
    "dolar": refrescar_dolar,
    "dolar_oficial": refrescar_dolar_oficial,
    "cpi_usa": refrescar_cpi_usa,
    "caucion": refrescar_caucion,
    "mav": refrescar_mav,
    "ripte": refrescar_ripte,
    "smvm": refrescar_smvm,
    "salarios_sector": refrescar_salarios_sector,
    "haber_minimo": refrescar_haber_minimo,
    "rem": refrescar_rem,
    "tim": refrescar_tim,
    "riesgo_pais": refrescar_riesgo_pais,
    "merval": refrescar_merval,
    "cac": refrescar_cac,
    "camarco_vial": refrescar_camarco_vial,
    "camarco_insumos_viales": refrescar_camarco_insumos_viales,
    "gasoil_surtidor": refrescar_gasoil_surtidor,
    "comercio": refrescar_comercio,
    "casas_particulares": refrescar_casas_particulares,
    "apymeco": refrescar_apymeco,
    "uocra": refrescar_uocra,
    "salarios": refrescar_salarios,
    "icc": refrescar_icc,
    "indec_op": refrescar_indec_op,
    "bna_tasas": refrescar_bna_tasas,
    "certificados": refrescar_certificados,
    "publicar_resumen": publicar_resumen,
    # ⚠ ULTIMA A PROPOSITO: escribe en Drive y sale a CAMARCO y ARCA, asi que
    # es la mas lenta y la que mas puede fallar. Si reventara, las otras ya
    # corrieron.
    "mano_obra": refrescar_mano_obra,
}


@app.route("/api/refrescar/<fuente>", methods=["POST"])
def refrescar_manual(fuente):
    fn = FUENTES_MANUALES.get(fuente)
    if not fn:
        return jsonify({"error": f"fuente desconocida: {fuente} (usar: {', '.join(FUENTES_MANUALES)})"}), 404
    fn()
    # ⚠ "ok" NO quiere decir que haya entrado algo. Juan, 2026-09-25: *"no sé
    # por qué no me actualiza"* — el job corría bien, la fuente no tenía nada
    # nuevo (UOCRA publica algunos meses como PDF escaneado) y el panel decía
    # "ok" igual. Así, no actualizar nunca se ve. Por eso se devuelve HASTA
    # CUÁNDO llega la serie después de correr: el panel lo muestra y la falta
    # de novedades deja de ser silenciosa.
    return jsonify({"status": "ok", "fuente": fuente, **_hasta_cuando(fuente)})


# Qué serie mirar para saber si una fuente trajo algo. Sólo las que son una
# serie con fecha; el resto no tiene "última fecha" que mostrar.
_SERIE_DE_FUENTE = {
    "uocra": ("UOCRA", "OFICIAL"), "cac": ("CAC", "COSTO_CONSTRUCCION"),
    "ripte": ("RIPTE", "RIPTE"), "icc": ("ICC_CABA", "GENERAL"),
    "salarios": ("SALARIOS", "INDICE_TOTAL"), "apymeco": ("APYMECO", "INDICE_GENERAL"),
    "dolar": ("DOLAR", "OFICIAL_VENTA"), "caucion": ("CAUCION", "TASA_1D"),
    "dolar_oficial": ("DOLAR", "A3500"), "cpi_usa": ("CPI_USA", "_"),
    "mav": ("CHEQUES", "NO_GARANTIZADO_CORTO"), "riesgo_pais": ("RIESGO_PAIS", "_"),
    "merval": ("MERVAL", "_"), "tim": ("TIM", "_"),
    "bna_tasas": ("BNA_TASAS", "DESCUBIERTO_NO_SOLICITADO"),
    "certificados": ("CERT_BNA_TNA_GRANDES", "_"),
    "camarco_vial": ("CAMARCO_VIAL", "SIN_GF"),
    "camarco_insumos_viales": ("CAMARCO_INSUMOS_VIALES", "GAS_OIL"), "gasoil_surtidor": ("GASOIL_SURTIDOR", "CORRIENTES_G2"),
    "comercio": ("COMERCIO", "ADMINISTRATIVO_A"), "casas_particulares": ("CASAS_PARTICULARES", "GENERALES_HORA_CON"),
    "smvm": ("SMVM", "_"), "haber_minimo": ("HABER_MINIMO", "_"),
    "salarios_sector": ("SALARIO_SECTOR", "TOTAL"),
}


def _hasta_cuando(fuente):
    """{'ultima_fecha': ..., 'dias_de_atraso': ...} de la serie de esa fuente."""
    par = _SERIE_DE_FUENTE.get(fuente)
    if not par:
        return {}
    try:
        from datetime import date as _date
        filas = db.leer_serie_ancha(par[0]) if par[1] != "_" else db.leer_serie_simple(par[0])
        fechas = [str(f.get("FECHA", ""))[:10] for f in filas if f.get("FECHA")]
        if not fechas:
            return {"ultima_fecha": None}
        ult = max(fechas)
        return {"ultima_fecha": ult,
                "dias_de_atraso": (_date.today() - _date.fromisoformat(ult)).days}
    except Exception as exc:
        return {"ultima_fecha": None, "detalle": str(exc)}


# Estado de la sincronización inicial. El front lo consulta para refrescar solo
# cuando entraron datos nuevos (antes el server no abría el puerto hasta terminar
# de sincronizar TODO, y parecía colgado varios minutos).
SYNC_INICIAL = {"listo": False, "hechas": 0, "total": 0, "actual": None}


def iniciar_scheduler():
    SYNC_INICIAL["total"] = len(FUENTES_MANUALES)
    for nombre, fn in FUENTES_MANUALES.items():
        SYNC_INICIAL["actual"] = nombre
        try:
            fn()
        except Exception as exc:
            print(f"[scheduler] primer refresh de {nombre} falló: {exc}")
        SYNC_INICIAL["hechas"] += 1
    SYNC_INICIAL["actual"] = None
    SYNC_INICIAL["listo"] = True
    print("[scheduler] sincronización inicial completa")

    sched = BackgroundScheduler(timezone="America/Argentina/Buenos_Aires")

    # Diario — mercado, cambia de verdad día a día
    sched.add_job(refrescar_bcra_diarias, "interval", hours=6)
    sched.add_job(refrescar_dolar, "interval", hours=4)
    # A3500 y Nación publican el cierre a la tarde: 17:30, y de nuevo a las
    # 20:30 por si el BCRA se atrasa (pide 15 días, no duplica nada).
    sched.add_job(refrescar_dolar_oficial, "cron", day_of_week="mon-fri", hour="17,20", minute=30)
    sched.add_job(refrescar_caucion, "interval", hours=4)
    sched.add_job(refrescar_mav, "interval", hours=4)
    sched.add_job(refrescar_riesgo_pais, "cron", hour=9)
    sched.add_job(refrescar_merval, "cron", hour=20)  # después del cierre de rueda
    sched.add_job(refrescar_tim, "cron", hour=9, minute=15)
    sched.add_job(refrescar_bna_tasas, "cron", hour=10)
    # CAMARCO republica cada días/semanas: dos veces por semana alcanza (ver
    # cargar_camarco_certificados.sincronizar).
    sched.add_job(refrescar_certificados, "cron", day_of_week="tue,fri", hour=10, minute=30)

    # Mensual, ~día 18 — todas derivan de un único dato mensual (IPC/RIPTE);
    # pedirlas más seguido no trae información nueva.
    sched.add_job(refrescar_bcra_mensuales, "cron", day=18, hour=8)

    # Semanal — publicación irregular, no vale la pena scrapear más seguido
    sched.add_job(refrescar_ripte, "interval", days=7)
    sched.add_job(refrescar_smvm, "interval", days=7)
    sched.add_job(refrescar_salarios_sector, "interval", days=7)
    sched.add_job(refrescar_haber_minimo, "interval", days=7)
    sched.add_job(refrescar_rem, "interval", days=7)
    sched.add_job(refrescar_uocra, "interval", days=7)
    sched.add_job(refrescar_salarios, "interval", days=7)
    sched.add_job(refrescar_icc, "interval", days=7)

    # INDEC publica el ICC alrededor del día 18 del mes siguiente, y el .xls de
    # obra pública se actualiza junto o poco después. Se chequea varios días
    # porque no hay fecha fija: una corrida sin novedades tarda 10 s y no
    # escribe nada, así que insistir sale más barato que llegar tarde con la
    # base de la que salen las redeterminaciones.
    sched.add_job(refrescar_indec_op, "cron", day="18,21,24,27", hour=10)

    # CAMARCO publica su dato del mes recién después del día 25 — antes de
    # eso pedirlo no trae nada nuevo. Se chequea dos veces por si el día 25
    # cae en fin de semana/feriado y el dato sale un poco más tarde.
    sched.add_job(refrescar_cac, "cron", day="26,28", hour=9)
    sched.add_job(refrescar_comercio, "interval", days=7)
    sched.add_job(refrescar_casas_particulares, "interval", days=7)
    sched.add_job(refrescar_camarco_vial, "cron", day="22,28,30", hour=9)
    sched.add_job(refrescar_camarco_insumos_viales, "cron", day="22,28,30", hour=9, minute=20)
    sched.add_job(refrescar_gasoil_surtidor, "interval", days=7)

    # Diario — foto de la pantalla Resumen a la Sheet pública (después de que
    # ya corrieron los refrescos del día, para llevarse el dato más nuevo).
    sched.add_job(publicar_resumen, "cron", hour=21)

    sched.start()
    return sched


# ── Frontend estático ────────────────────────────────────────────────────────

@app.route("/")
def index():
    return send_from_directory(BASE_DIR, "index.html")


@app.route("/shared/<path:archivo>")
def estaticos_shared(archivo):
    """index.html carga shared/sibra-sb.js y shared/sibra-indices-api.js — el
    camino por el que la MISMA página lee Supabase directo cuando no hay
    backend (GitHub Pages). Servido acá arranca en modo local igual que
    siempre; los scripts quedan cargados pero sin usar."""
    return send_from_directory(BASE_DIR / "shared", archivo)


# ── Redeterminacion: un indice por contrato ─────────────────────────────────
#
# La puerta que va a llamar Obra. Juan, 2026-09-13: *«por ahora quiero ir
# armando en indices esto, y cuando esta armado llamamos los calculos desde
# obra»*. Por eso la REGLA vive aca: si Obra recibe el factor ya calculado, no
# hay forma de que un certificado salga con el mes corrido.

# ── Mano de obra: las tres bases de hora ───────────────────────────────────
#
# ⚠ LEE LOS CSV DE DRIVE, NO LA BASE. El coeficiente de CAMARCO y los topes de
# ARCA se guardan en `H:\My Drive\web_sibra\indices` por decision de Juan
# (13/09/2026): aca no hace falta velocidad de calculo, hace falta tenerlo
# disponible. Los jornales si salen de Supabase, porque ya estaban ahi.
#
# ⚠ SI FALTA UN CSV SE DEVUELVE ESA PARTE VACIA, no un 500: la pantalla tiene
# que poder mostrar los jornales aunque nadie haya corrido todavia el export
# del coeficiente, y decir cual falta.

DIR_DRIVE = Path(os.path.join(os.environ.get("SIBRA_DRIVE", r"H:\My Drive"), r"web_sibra\indices"))

CATEGORIAS_MO = [
    ("AYUDANTE", "Ayudante"),
    ("MEDIO_OFICIAL", "Medio Oficial"),
    ("OFICIAL", "Oficial"),
    ("OFICIAL_ESPECIALIZADO", "Oficial Especializado"),
]


def _leer_csv_drive(nombre: str) -> list[dict]:
    ruta = DIR_DRIVE / nombre
    if not ruta.exists():
        return []
    try:
        with open(ruta, encoding="utf-8-sig", newline="") as fh:
            return list(csv.DictReader(fh, delimiter=";"))
    except Exception:
        return []


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


@app.get("/api/manoobra")
def mano_de_obra():
    """Hora oficial y hora CAMARCO por categoria, mas el coeficiente y los topes.

    `periodo` en YYYY-MM (por defecto, el ultimo mes con jornales).

    ⚠ LA HORA CAMARCO SE MULTIPLICA POR LAS HORAS EFECTIVAMENTE TRABAJADAS. El
    coeficiente ya tiene adentro el item "salarios pagados por tiempos no
    trabajados" (la lluvia, los feriados), asi que prorratear el costo de una
    quincena entre las horas trabajadas cuenta la lluvia dos veces. La pantalla
    lo dice, y queda dicho aca tambien para quien llame al endpoint.
    """
    periodo = (request.args.get("periodo") or "").strip()
    try:
        jornales = db.leer_serie_ancha("UOCRA")
    except Exception as e:
        return jsonify({"error": str(e)}), 503
    if not jornales:
        return jsonify({"error": "no hay jornales de UOCRA cargados"}), 404

    if len(periodo) == 7:
        candidatos = [x for x in jornales if (x.get("FECHA") or "")[:7] <= periodo]
    else:
        candidatos = jornales
    fila = candidatos[-1] if candidatos else None
    if not fila:
        return jsonify({"error": "sin jornales para ese mes o anteriores",
                        "periodo": periodo}), 404

    # el coeficiente vigente a ese mes, del grupo de obreros
    coef, items = None, []
    mes = (fila.get("FECHA") or "")[:7]
    cs = [c for c in _leer_csv_drive("camarco_cargas_sociales_coeficiente.csv")
          if c.get("grupo") == "MANO_DE_OBRA_DIRECTA"
          and (c.get("vigencia") or "")[:7] <= mes]
    if cs:
        c = sorted(cs, key=lambda x: x["vigencia"])[-1]
        coef = {
            "grupo": c["grupo"], "vigencia": c["vigencia"],
            "publicado": c.get("publicado"),
            "coeficiente_pct": _num(c.get("coeficiente_pct")),
            "factor": _num(c.get("factor")),
            "art_cuota_pactada_pct": _num(c.get("art_cuota_pactada_pct")),
            "suma_controlada": c.get("suma_controlada"),
        }
        items = [{
            "item": i.get("item"), "concepto": i.get("concepto"),
            "incidencia_pct": _num(i.get("incidencia_pct")), "clase": i.get("clase"),
        } for i in _leer_csv_drive("camarco_cargas_sociales_items.csv")
            if i.get("grupo") == c["grupo"] and i.get("vigencia") == c["vigencia"]]
        coef["items"] = items

    factor = (coef or {}).get("factor")
    horas = []
    for col, nombre in CATEGORIAS_MO:
        b = _num(fila.get(col))
        horas.append({
            "categoria": nombre, "columna": col, "hora_oficial": b,
            # ⚠ None y no 0 si falta el coeficiente: un cero se lee como "es
            # gratis" y un guion se lee como "no lo sabemos".
            "hora_camarco": (b * factor) if (b is not None and factor) else None,
        })

    topes = [{
        "vigencia_desde": t.get("vigencia_desde"),
        "minima": _num(t.get("minima")), "maxima": _num(t.get("maxima")),
        "resoluciones": t.get("resoluciones"), "leido_el": t.get("leido_el"),
    } for t in _leer_csv_drive("arca_bases_imponibles.csv")]
    topes = sorted(topes, key=lambda t: t["vigencia_desde"] or "")[-6:]

    return jsonify({
        "periodo_jornales": mes,
        "zona": "A",   # ⚠ la serie es Zona A unicamente, ver el manual
        "horas": horas,
        "coeficiente": coef,
        "topes": topes,
        "faltan": [n for n, hay in (
            ("camarco_cargas_sociales_coeficiente.csv", bool(coef)),
            ("arca_bases_imponibles.csv", bool(topes)),
        ) if not hay],
    })


# ── CAMARCO y gasoil: pantallas de uso interno ──────────────────────────────
#
# ⚠ ESTAS DOS RUTAS NO TIENEN GEMELA en shared/sibra-indices-api.js, a propósito: ese
# archivo es el lector de la página publicada. Ver SERIES_INTERNAS.

def _mensual(tab, columna, provisorios=frozenset()):
    return [{"fecha": str(f["FECHA"])[:10], "valor": float(f[columna]), "provisorio": str(f["FECHA"])[:10] in provisorios}
            for f in _leer(tab) if f.get(columna) not in (None, "")]


@app.get("/api/interno/camarco")
def interno_camarco():
    """Todo lo de la pestaña CAMARCO. CAC, vial y certificados salen de SUS series; las
    cargas sociales, de los CSV de Drive (igual que /api/manoobra)."""
    try:
        costo = []
        for tab, col, nombre in (("CAC", "COSTO_CONSTRUCCION", "CAC · costo de construcción"),
                                 ("CAC", "MATERIALES", "CAC · materiales"), ("CAC", "MANO_DE_OBRA", "CAC · mano de obra"),
                                 ("CAMARCO_VIAL", "SIN_GF", "Vial · sin gastos financieros"),
                                 ("CAMARCO_VIAL", "CON_GF", "Vial · con gastos financieros")):
            costo.append({"serie": tab, "columna": col, "nombre": nombre, "puntos": _mensual(tab, col, db.meses_provisorios(tab))})
        prov = db.meses_provisorios("CAMARCO_INSUMOS_VIALES")
        insumos = [{**c, "puntos": _mensual("CAMARCO_INSUMOS_VIALES", c["columna"], prov)}
                   for c in camarco_insumos_viales.CATALOGO]
        # la tasa es diaria: para el gráfico alcanza la primera de cada mes, y la última aparte
        certificados = []
        for tab, nombre in (("CERT_BNA_TNA_GRANDES", "Grandes empresas"), ("CERT_BNA_TNA_MIPYME", "MiPyME")):
            pts, vistos = _mensual(tab, "VALOR"), set()
            certificados.append({"nombre": nombre, "ultimo": pts[-1] if pts else None,
                                 "puntos": [p for p in pts if not (p["fecha"][:7] in vistos or vistos.add(p["fecha"][:7]))]})
    except Exception as e:
        return jsonify({"error": str(e)}), 503
    coef = sorted(_leer_csv_drive("camarco_cargas_sociales_coeficiente.csv"), key=lambda c: (c.get("grupo") or "", c.get("vigencia") or ""))
    vigente = {c["grupo"]: c["vigencia"] for c in coef}
    return jsonify({
        "costo": costo, "insumos": insumos, "certificados": certificados,
        "coeficientes": [{"grupo": c["grupo"], "vigencia": c["vigencia"], "coeficiente_pct": _num(c.get("coeficiente_pct"))} for c in coef],
        "cargas": [{"grupo": i["grupo"], "item": i.get("item"), "concepto": i.get("concepto"), "clase": i.get("clase"),
                    "incidencia_pct": _num(i.get("incidencia_pct"))}
                   for i in _leer_csv_drive("camarco_cargas_sociales_items.csv") if vigente.get(i.get("grupo")) == i.get("vigencia")],
    })


@app.get("/api/interno/gasoil")
def interno_gasoil():
    """Gasoil por ciudad y grado, con la estación de cada mes, y el gas oil de CAMARCO al lado."""
    try:
        filas = _leer("GASOIL_SURTIDOR")
        prov = db.meses_provisorios("GASOIL_SURTIDOR")
        camarco_go = _mensual("CAMARCO_INSUMOS_VIALES", "GAS_OIL", db.meses_provisorios("CAMARCO_INSUMOS_VIALES"))
    except Exception as e:
        return jsonify({"error": str(e)}), 503
    return jsonify({
        "ciudades": gasoil_surtidor.CIUDADES,
        "estaciones": gasoil_surtidor.FUENTES,
        "series": {g: {c: gasoil_surtidor.puntos(filas, f"{c.upper()}_{g}", prov) for c in gasoil_surtidor.CIUDADES}
                   for g in ("G2", "G3")},
        "camarco": camarco_go,
    })


@app.get("/api/redet/series")
def redet_series():
    """Los indices pactables, con sus columnas y hasta que mes llegan."""
    try:
        return jsonify({"series": db.redet_series()})
    except Exception as e:
        return jsonify({"error": str(e)}), 503


@app.get("/api/redet/valor")
def redet_valor():
    """Un indice en un mes. `periodo` en YYYY-MM.

    ⚠ Devuelve el mes TAL CUAL se pide: no aplica la regla del mes anterior.
    Es para mirar la serie. Para liquidar se usa /api/redet/salto, que si la
    aplica — mezclarlas en un solo endpoint con un flag era la forma segura de
    que alguien liquide con el mes equivocado.
    """
    serie = (request.args.get("serie") or "").strip()
    columna = (request.args.get("columna") or "_").strip()
    periodo = (request.args.get("periodo") or "").strip()
    if not serie or len(periodo) != 7 or periodo[4] != "-":
        return jsonify({"error": "faltan parametros: serie, periodo (YYYY-MM)"}), 400
    try:
        v = db.redet_valor_mes(serie, columna, periodo)
    except Exception as e:
        return jsonify({"error": str(e)}), 503
    if v is None:
        return jsonify({"error": "sin indice publicado para ese mes",
                        "serie": serie, "columna": columna,
                        "periodo": periodo}), 404
    return jsonify({"serie": serie, "columna": columna, **v})


@app.get("/api/redet/salto")
def redet_salto():
    """EL CALCULO: el factor entre el mes base del contrato y el de redeterminacion.

        /api/redet/salto?serie=CAC&columna=COSTO_CONSTRUCCION&base=2026-04&redet=2026-08

    Aplica la regla del mes anterior en las dos puntas (marzo y julio en el
    ejemplo). `mes_anterior=0` la desactiva, para un contrato que pacte otra
    cosa por escrito; la respuesta deja dicho cual se uso.

    422 y no 200 cuando falta un mes: un factor calculado con una sola punta no
    existe, y devolver 200 con `error` adentro hace que el consumidor lo pinte
    como si fuera un numero.
    """
    serie = (request.args.get("serie") or "").strip()
    columna = (request.args.get("columna") or "_").strip()
    base = (request.args.get("base") or "").strip()
    redet = (request.args.get("redet") or "").strip()
    usar_anterior = (request.args.get("mes_anterior") or "1") not in ("0", "false", "no")
    for nombre, v in (("base", base), ("redet", redet)):
        if len(v) != 7 or v[4] != "-":
            return jsonify({"error": f"{nombre} tiene que ser YYYY-MM"}), 400
    if not serie:
        return jsonify({"error": "falta serie"}), 400
    try:
        r = db.redet_salto(serie, columna, base, redet, mes_anterior=usar_anterior)
    except Exception as e:
        return jsonify({"error": str(e)}), 503
    return (jsonify(r), 422) if r.get("error") else jsonify(r)


@app.get("/api/estado-sync")
def estado_sync():
    """Progreso de la sincronización inicial. El front lo consulta para refrescar
    la vista cuando terminan de entrar los datos nuevos."""
    return jsonify(SYNC_INICIAL)


@app.get("/api/estado")
def estado_series():
    """TODAS las series con su antiguedad. Es la vista general que pidio Juan.

    Devuelve tambien `atrasadas`, que es lo unico que hay que mirar: la lista
    completa sirve para ver que estan todas, pero el numero que importa es
    cuantas dejaron de crecer.
    """
    try:
        filas = db.frescura()
    except Exception as e:
        return jsonify({"error": str(e)}), 503
    atrasadas = [f for f in filas if f["atrasada"]]
    return jsonify({
        "series": filas,
        "total": len(filas),
        "atrasadas": len(atrasadas),
        # el detalle de las atrasadas viene aparte para que la pantalla pueda
        # mostrarlo arriba sin recorrer las 36
        "detalle_atrasadas": atrasadas,
    })


@app.get("/api/uso-supabase")
def uso_supabase():
    """KPI de uso de la base (plan free = 500 MB) para anticipar el límite."""
    try:
        return jsonify(db.uso_supabase())
    except Exception as e:
        return jsonify({"error": str(e)}), 500


def schedulers_propios_activos():
    """¿Este proceso tiene que correr su propio scheduler?

    📝 **2026-08-11.** Hasta hoy Índices arrancaba SIEMPRE con 15 jobs adentro
    del proceso (dólar c/4h, BCRA c/6h, caución c/4h, REM semanal…). Eso hacía
    que "prender el server" y "poner a correr 15 trabajos" fueran la misma
    acción, sin forma de separarlas.

    ⚠ Y se pisaba con la consola: los 15 jobs `indices_*` del cronograma
    (`SIBRA_SERVER/panel`) le pegan a `POST /api/refrescar/<fuente>` — el mismo
    trabajo, por otro camino. Con los dos prendidos, cada fuente se refresca
    dos veces.

    Criterio de Juan (2026-08-11): el servidor sirve datos; **qué corre y
    cuándo lo decide la consola**, así no está corriendo todo el tiempo todo.

        SIBRA_SCHEDULERS=on   los corre este proceso (la PC, sin consola)
        (sin la variable)     NO los corre — manda el cronograma

    Por eso el default es NO: en Oracle es lo que corresponde, y si alguien
    levanta el server a mano tampoco dispara 15 trabajos sin querer.
    """
    return os.environ.get("SIBRA_SCHEDULERS", "").strip().lower() in ("1", "on", "true", "si")


if __name__ == "__main__":
    import threading
    port = int(os.environ.get("FLASK_PORT", 8100))
    if schedulers_propios_activos():
        # La sincronización inicial va en segundo plano: el server queda
        # disponible al instante y los datos van entrando mientras tanto.
        threading.Thread(target=iniciar_scheduler, daemon=True).start()
        print("[server] schedulers PROPIOS activos (SIBRA_SCHEDULERS=on)")
    else:
        print("[server] schedulers propios APAGADOS — los dispara la consola "
              "(panel 8400). Para correrlos acá: SIBRA_SCHEDULERS=on")
    # Solo en esta PC (29/12/2026): la página entra por la puerta (/_indices) y los jobs y Obra por 127.0.0.1.
    # Antes escuchaba en 0.0.0.0 sin pedir sesión: cualquiera de la red podía leer y llamar a /api/refrescar.
    host = os.environ.get("INDICES_HOST", "127.0.0.1")
    print(f"[server] escuchando en http://{host}:{port}")
    app.run(host=host, port=port, debug=False)
