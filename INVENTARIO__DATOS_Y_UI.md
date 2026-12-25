# Índices: qué datos tenemos, qué no se ve y cómo ordenar la pantalla

Juan, 05/12/2026: *«fuimos sumando desordenado datos ahí, sería un buen momento
de poner todo lo que tenemos, hay bases que no estamos subiendo, y darle UI UX
también a índices»*.

Relevado el 05/12/2026 contra la base (`series_valores`, 210 mil filas con el
dólar oficial), el código (`api/server.py`, `scrapers/`, `index.html`) y los
archivos sueltos. **Esto es la foto y una propuesta: no se cambió nada salvo el
dólar oficial.**

---

## 1. Lo que se sumó hoy: dólar oficial

| Columna en `DOLAR` | Fuente | Desde | Días |
|---|---|---|---|
| `A3500` | BCRA, API v4, variable 5 (Comunicación A 3500) | 2002-03-04 | 6.066 |
| `BNA_DIVISA_COMPRA/VENTA` | Banco Nación, CSV de cotizaciones históricas (`id=monedas`, dólar = 55) | 2002-01-11 | 6.086 |
| `BNA_BILLETE_COMPRA/VENTA` | Banco Nación, ídem (`id=billetes`, dólar = 22) | 2003-01-02 | 5.831 |

- **Lo que ya había no era esto.** `OFICIAL` es un promedio de bancos
  (dolarapi/argentinadatos): de 2020 a 2026 difiere del billete del Nación en
  447 de 1.665 días. `MAYORISTA` se le despega al A3500 hasta 448 $ algunos
  días. Por eso van en columnas propias: son otras series, no copias.
- Pantalla: Dólar → subpestaña **«Dólar oficial · A3500 y Nación»**. Muestra
  pesos por dólar, la evolución en base 100 o la brecha contra el A3500, con
  punta vendedora o compradora. Tiene una tabla con el último valor, la
  variación de 1 mes, en el año y en 12 meses, y la brecha. Se puede prender
  el «oficial» y el «mayorista» de dolarapi para compararlos.
- También quedan como ajuste (`÷ Dólar A3500`, `÷ BNA divisa`, `÷ BNA billete`)
  en todas las pestañas y en el Resumen.
- Se actualiza solo: `refrescar_dolar_oficial` está en `FUENTES_MANUALES`, así
  que lo corre `indices_todo` (sibra-jobs) cada mañana. Pide los últimos 15
  días, así que un día que no corrió se recupera solo.
- Un dato raro de la fuente: el 16/04/2012 la divisa trae la compra (4,394) por
  encima de la venta (4,354). Quedó como viene.

## 1 bis. Comparar y la navegación nueva (hecho el 05/12/2026)

Juan: *«que sea muy intuitiva para cualquiera que la mire, y la posibilidad de
cruzar cualquier índice con cualquier otro»*; después, *«dividir por más
índices, por ejemplo por dólar y por inflación de USA»*, *«a valores de hoy»*
y *«ajustar más de una cosa, cemento y sueldos, ambos corregidos por los
mismos índices»*.

- **Arriba, 8 grupos** (Resumen, Comparar, Dólar, Inflación, Construcción, Mano
  de obra, Tasas, Calculadoras) con sus subpestañas y una línea que dice qué
  hay en cada uno. En el celular, la fila se desliza.
- **Comparar**: «Quiero ver» admite hasta 6 series y «Ajustado por» hasta 6
  índices a la vez, con buscador que filtra al escribir. Hay atajos (sin
  ajuste, dólar, dólar + inflación de EE.UU., IPC) y ejemplos de un clic.
  - Evolución: base 100 al principio del período, ya ajustada.
  - A valores de hoy: `P(t) · Π D(hoy)/D(t)`. Por ejemplo, cuánto valdría hoy,
    al dólar de hoy, lo que costaba hace dos años.
  - Medida en el ajuste: `P(t) / Π D(t)`. Por ejemplo, el cemento en dólares
    o la hora de oficial en bolsas de cemento.
  - Arriba, una frase dice quién subió cuánto. Abajo, una tabla con la
    variación nominal y la ajustada, y hasta cuándo llega cada serie. El link
    (`#comparar?v=…&a=…`) guarda la comparación armada.
  - **Tramo compartido** (Juan, 25/12/2026): todas las series se miden desde el
    inicio que comparten hasta el último dato de la que termina antes. Lo que
    sigue de las otras se dibuja punteado y no entra en los porcentajes. El
    período («1 año») se cuenta desde ese final (`cmpTramo` en `index.html`).
  - Cada precio se divide por el índice de **su** fecha (no el de fin de mes);
    los índices mensuales, por el de su mes. Las tasas no se ajustan: van en
    su unidad, en el eje derecho.
- **Inflación de EE.UU.** (`CPI_USA`, BLS serie CUUR0000SA0, 369 meses desde
  1996, sin octubre de 2025 por el cierre del gobierno de EE.UU.). Se carga
  con `refrescar_cpi_usa`, que está en `FUENTES_MANUALES`.
- Se corrigió de paso: las subseries de APYMECO pedían `construccion:`, que el
  server no resolvía (la pestaña daba vacío), y la página publicada no tenía
  APYMECO ni el índice vial.

## 2. Todo lo que hay en la base

| Grupo | Series (columnas) | Desde → hasta | ¿Se ve? |
|---|---|---|---|
| Dólar | OFICIAL, BLUE, MAYORISTA (2011), CCL (2013), MEP (2018), TARJETA (2019), CRIPTO (2023), A3500 y BNA (2002) | → 04/12 | Sí |
| Ajuste | CER (2001), UVA (2002), UVI (2016), ICL (2020) | → 04/12 | Sí |
| Precios | INFLACION_INDEC, IPC_NIVEL (2001) | → 10/2026 | Sí |
| Tasas BCRA | BADLAR, BAIBAR, DEPOSITOS_30D (2001), ADELANTOS_CTA_CTE (2009), ADELANTOS_GRANDES (2009), PRESTAMOS_PERSONALES (2010), TM20 (2017), TAMAR (2024), USO_JUSTICIA (2001), TIM (1993) | → 01/12 | Sí (Financiamiento, Mora) |
| Banco Nación | BNA_TASAS (8 columnas, 2025; PF30 desde 10/2026), CERT_BNA_TNA y CERT_BNA_IND grandes/MiPyME (2018) | → 04/12 | Las TNA sí, **los IND no** |
| Mercado | CAUCION 1/7/14/30 d (2024), RIESGO_PAIS (1999), MERVAL (1996) | ver abajo | Sí |
| MAV | CHEQUES (3), PAGARES (7, con DL y USD) | 2025 → **18/09** | Sí, parado |
| Construcción | CAC (2011), CAMARCO_VIAL con y sin GF (2001), APYMECO (2015), ICC CABA/Bs As/Córdoba/Santa Fe (2013-2016) | → 10/2026 (vial 11/2026) | Sí |
| Mano de obra | UOCRA 5 categorías (2016) + no remunerativos, SALARIOS INDEC (2015), RIPTE (1994), SMVM (1995) | → 11/2026 | Sí |
| Sueldos (24/12/2026) | SALARIO_SECTOR (15 ramas, sin estacionalidad) y SALARIO_SECTOR_BRUTO (como se pagó), HABER_MINIMO; todas desde 1995, de datos.gob.ar | sectores → 06/2026, haber → 10/2026 | Sí (Mano de obra › Salarios por sector, y Comparar); el bruto no |
| Escalas de convenio (25/12/2026) | COMERCIO (21 categorías, básico y total con no remunerativo; circulares de FAECYS) y CASAS_PARTICULARES (5 categorías, hora y mes; resoluciones de la CNTCP) | 2024 → 12/2026 | Sí |
| Buscador INDEC y DPO (25/12/2026) | 436 índices de obra pública (→ 11/2026) y 1.410 conceptos de la DPO (→ 12/2020) | ver columna anterior | En local sí; en la publicada falta aplicar `politicas_rls_obra_publica.sql` |
| Otros | INDICE_FACPCE (1993 → 09/2026) | | **No: ni pantalla ni código** |

Tablas aparte: `indec_op_*` (436 índices por insumo de obra pública, 57 mil
valores y 64 mil revisiones), `rem_forecast` y `rem_publicaciones`,
`uocra_adicionales`, `series_provisorios`, `series_correcciones`,
`indices_resumen_publico` y `materiales_cotizaciones`.

## 3. Lo que no se está subiendo o no se ve

**Datos parados** (la fuente o el job dejaron de traer):

1. **MERVAL**: último dato el 16/10/2026, aunque `indices_merval` corre todos
   los días. Investing y Yahoo, las dos fuentes, fallan o no traen.
2. **CHEQUES y PAGARES (MAV)**: último dato el 18/09/2026. `indices_mav` corre
   todos los días y la serie no crece.
3. **RIPTE**: llega al 08/2026. Hay además 18 filas en la columna `_` (2025) que
   sobran: la serie es `RIPTE/RIPTE`.
4. **APYMECO**: el índice general llega a 10/2026, pero mano de obra,
   materiales y provisiones se quedaron en 08/2026.
5. ~~**CAMARCO vial**: llega a 08/2026.~~ Desde el 25/12/2026 se lee solo del PDF mensual.

> La vista de frescura (`db.frescura`) mira la serie entera, no cada columna.
> Por eso APYMECO o el A3500 pueden quedar viejos con la serie «al día».
> Conviene que mire cada columna.

**En la base y sin pantalla:** INDICE_FACPCE (405 meses; no lo usa ningún
archivo), CERT_BNA_IND_* (los índices del descuento de certificados) y
los pagarés en dólares (DL y USD).

**Fuera de la base (CSV en Drive, por decisión del 13/09):** las cargas
sociales de CAMARCO, los acuerdos UOCRA con sus PDF, los conceptos del F.931 y
los topes de ARCA (`api/exportar_drive.py`). No se ven en la app.

**Solo en archivos locales:** `datos/` tiene cinco PDF de «Evolución histórica
de tasas Banco Nación 2018-2026» y `camarco_indice_2018_2026.csv`. Está la
receta para el histórico de tasas del Nación vía Ámbito, sin hacer
(`PENDIENTE__HISTORICO_TASAS_BNA_AMBITO.md`).

**Código sin uso:** `scrapers/uocra_vega.py` (nadie lo importa) y
`scrapers/alquileres.py` (fuente discontinuada en 2019, la pestaña no está en
`VENTANAS`).

## 4. Propuesta de UI/UX

Hoy hay **16 pestañas en una sola fila**, en el orden en que se fueron
sumando. Mezclan series (UOCRA, RIPTE, IPC), calculadoras (Cálculo de obra,
Mora, Redeterminación) y vistas armadas (Resumen, Financiamiento). Quien entra
no sabe dónde buscar ni qué está viejo.

**a) Siete grupos arriba, con subpestañas** (como Dólar ahora):

| Arriba | Adentro |
|---|---|
| Resumen | Tabla de variaciones · **Estado de los datos** (frescura por columna, en rojo lo parado) |
| Dólar | Todos los dólares · Oficial (A3500 y Nación) |
| Precios y ajuste | IPC · CER/UVA/UVI/ICL · REM (proyecciones) |
| Construcción | CAMARCO (CAC y vial) · APYMECO · ICC provincias · INDEC obra pública · Materiales |
| Mano de obra | UOCRA · Mano de obra (las tres horas) · Salarios INDEC · RIPTE · SMVM |
| Tasas | Financiamiento · Descuento de certificados · Mora |
| Calculadoras | Cálculo de obra · Redeterminación |

**b) En cada serie, una línea fija arriba:** fuente, cada cuánto publica,
hasta cuándo llega y si está atrasada. Por ejemplo: «CAMARCO · mensual · llega a
ago-2026 · ⚠ 3 meses». Hoy eso solo se ve en Redeterminación.

**c) Comparar series:** el gráfico de Dólar oficial (varias series, base 100 y
brecha) se puede generalizar. Elegir 2 a 5 series de cualquier grupo y verlas
juntas, por ejemplo UOCRA contra CAC mano de obra, o cemento contra el índice
del INDEC.

**d) Rótulos:** decir siempre en qué unidad está cada número (pesos, %, TNA o
índice base) y, en Materiales, si es con IVA o sin IVA.

**e) Celular:** la fila de 16 pestañas se parte en tres renglones. Con siete
grupos entra en un menú horizontal que se desliza.

## 5. Preguntas para Juan

1. ¿Los siete grupos te sirven así, o preferís otro orden o nombres?
2. ¿INDICE_FACPCE lo usamos (ajuste por inflación contable) o se borra?
3. Lo que está en Drive como CSV (cargas CAMARCO, 931, topes ARCA): ¿lo
   mostramos en la app aunque siga en Drive, o queda así?
4. MERVAL y MAV parados: ¿los arreglamos ahora o van a la cola?
5. Para el valor de los equipos, ¿confirmás la **divisa vendedora del Nación**
   (`dolar_bna_divisa`) y el **A3500** para lo que pida CAMARCO o un contrato?

## Precios de `cotizaciones`: se leen del número (08/12/2026)

En la base, `public.cotizaciones.precio` es texto. Desde la migración `0082_precios_numericos.sql` de `sibra-obra-repo`, cada precio tiene al lado su `precio_num numeric`, y un disparador mantiene iguales las dos columnas.

- **Lectura:** `api/db.py` (`leer_cotizaciones`) lee `precio_num` y filtra con `precio_num is not null` en vez de `precio <> ''`.
- **Prueba:** las 2.539 filas del proveedor con más cotizaciones dieron el mismo precio antes y después.

Plan completo: `sibra-obra-repo/MDs/PLAN__PRECIOS_NUMERICOS.md`.
