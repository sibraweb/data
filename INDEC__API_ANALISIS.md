# API del INDEC: qué sirve para la app de índices

Análisis del 05/12/2026. Solo lectura: no se tocó código ni la base. Pedido de Juan:
usar la API nueva del INDEC primero para los índices y después para validar los
insumos de construcción (hierro, cemento, ladrillo) contra los precios reales de
los proveedores.

**En dos líneas.** La API nueva (**Catálogo API-INDEC**, `api.indec.gob.ar`, en BETA)
trae en una sola tabla los mismos ~440 índices por insumo que hoy sacamos del .xls,
con códigos CPC/CIIU en columnas y la marca de provisorio. Es mejor que el .xls,
pero **pide token personal** (registro con correo, vence a los 12 meses), **no trae
más historia** (arranca dic-2015, igual que el .xls) y **no guarda las revisiones**,
así que `indec_op_revisiones` sigue haciendo falta. La API de series de
datos.gob.ar no pide token y suma la historia vieja (base 1993, 1995–2015) y los
volúmenes de despacho de insumos (ISAC), pero no los índices de precio por insumo
de hoy.

---

## 1. Las dos APIs, probadas

### 1.1 Catálogo API-INDEC (`https://api.indec.gob.ar/v1`)

- **Qué es.** Un PostgREST sobre las tablas del INDEC. Documentación en
  `https://api.indec.gob.ar/docs` y el OpenAPI 3.1 en
  `https://api.indec.gob.ar/api/openapi?v=2` (bajado y leído el 05/12/2026; la
  respuesta envuelve el spec en `{"spec": …, "uiConfig": …}`).
- **Token obligatorio.** `Authorization: Bearer <token>`. Se saca registrándose
  con correo, nombre y organización, se verifica con un código por correo y se
  genera desde el perfil; se muestra una sola vez y regenerarlo revoca el anterior.
  Según los clientes de terceros vence a los 12 meses. **No me registré**: crear la
  cuenta le toca a Juan (ver preguntas).
- **Sin token responde así** (probado):

  ```
  GET https://api.indec.gob.ar/v1/ipi_minero?limit=2
  HTTP/1.1 401 Unauthorized
  Proxy-Status: PostgREST; error=42501
  {"code":"42501","details":null,"hint":null,"message":"permission denied for schema api"}
  ```

  O sea que el catálogo y la documentación son públicos, pero no se pudo bajar
  ni una fila de datos. Todo lo que sigue sobre el contenido sale del OpenAPI y
  de las fichas de `/datasets/<tabla>`, no de datos reales.
- **Filtros** estilo PostgREST: `select`, `order`, `limit` (máximo 1000 filas por
  respuesta), `offset`, y por columna `eq`, `gte`, `ilike`, `in`… El total llega con
  `Prefer: count=exact` en `Content-Range`. Para paginar hay que ordenar por la
  clave primaria completa, que cada ficha publica.
- **Signos convencionales en `observaciones`:** `*` provisorio, `**` preliminar,
  `e` estimado, `s` secreto estadístico (con `valor` nulo), etc. Es la misma regla
  que ya aplicamos: `s` es NULL y no se rellena.
- **19 tablas.** Las que sirven a la app:

| Tabla | Qué trae | Desde |
|---|---|---|
| `redeterminacion_precios_contratos_obras_publicas` | Aperturas del ICC y del IPIB del Decreto 1295/2002 (y las del 634/2003, transporte eléctrico) | dic-2015 |
| `icc_precios_construccion` | ICC del Gran Buenos Aires, base 1993, con aperturas por código CPC | nov-2015 |
| `sipm_precios_mayoristas` | IPIM, IPIB e IPP con aperturas | dic-2015 |
| `ipc_nacional` | IPC por región, división, grupo, clase y subclase | dic-2016 |
| `indice_salarios` | Índice de salarios: privado registrado, público, no registrado y total | nov-2015 |
| `estimador-mensual-de-actividad-economica-sectores` | EMAE por sector (construcción incluida) | ene-2004 |

  Las otras (población, pobreza, EPH, comercio exterior, IPI, canastas) no
  hacen falta acá.

- **Columnas de `redeterminacion_precios_contratos_obras_publicas`** (clave
  primaria en negrita): **indicador**, **operativo** (ICC/IPIB), **inciso**,
  **descripcion_inciso** (inciso del art. 15), **codigo_apertura**, `codigo_CPC_1`,
  `codigo_CIUU_3`, **clasificador**, **nivel**, **descripcion**, **origen**
  (nacional/importado), **periodo** (`AAAAMM`), **anio**, **mes**,
  **tipo_de_indicador** (índice, variación mensual o interanual, incidencia,
  precio promedio…), **tipo_de_indicador_descripcion**, **region**,
  **unidad_de_medida**, `valor`, `observaciones`.

  Es exactamente lo que hoy arma `scrapers/indec_obra_publica.py` adivinando por
  hoja, con el código CPC en columnas sueltas («37510 | - | 11») y el modo
  `cpc`/`inciso`/`apertura` declarado a mano.

- **La consulta que reemplazaría la bajada del .xls** (no probada, falta el token):

  ```
  GET /v1/redeterminacion_precios_contratos_obras_publicas
      ?tipo_de_indicador=eq.<el código de "índice">
      &periodo=gte.202604
      &order=indicador,operativo,inciso,descripcion_inciso,codigo_apertura,clasificador,nivel,descripcion,origen,periodo,anio,mes,tipo_de_indicador,tipo_de_indicador_descripcion,region,unidad_de_medida
      &limit=1000&offset=0
  ```

  Con ~440 conceptos, pedir los últimos 7 meses (la ventana de provisorios) son
  ~3.100 filas: 4 páginas. La historia entera (~131 meses) son ~58.000 filas por
  cada `tipo_de_indicador`: unas 60 páginas, una sola vez.

### 1.2 API de series de tiempo de datos.gob.ar (`https://apis.datos.gob.ar/series/api`)

Sin token. Ya la usa `api/cargar_ripte_historico.py` para el RIPTE. Probado el
05/12/2026:

```
GET /series/api/series/?ids=109.3_I1NG_1993_A_22,109.3_I1M_1993_A_19&start_date=2015-06-01&format=json&metadata=none
{"data": [["2015-06-01", 1183.0, 939.9], …, ["2015-10-01", 1291.9, 1013.0]], "count": 5, …}
```

(ICC nivel general y materiales, base 1993: **la serie termina en oct-2015**.)

```
GET /series/api/series/?ids=148.3_INIVELNAL_DICI_M_26&last=3&format=json&metadata=none
{"data": [["2026-08-01", 12276.766], ["2026-09-01", 12514.1508], ["2026-10-01", 12785.9321]], "count": 119, …}
```

(IPC nacional, base dic-2016: al día, igual que lo que hoy viene por el BCRA.)

```
GET /series/api/series/?ids=33.4_ISAC_HIERRION_0_0_49_34,33.4_ISAC_CEMENAND_0_0_21_24,33.4_ISAC_LADRICOS_0_0_21_3&start_date=2026-01-01&format=json
→ de ene-2026 a sep-2026, índice 2004=100 (hierro redondo, cemento portland, ladrillos huecos)
  2026-09-01: 128,97 | 169,47 | 188,22
```

(ISAC, insumos sin estacionalidad: son **volúmenes despachados**, no precios.)

Lo que se encontró buscando (`/series/api/search/?q=…`):

| Busqué | Lo que hay | Hasta |
|---|---|---|
| ICC del INDEC | Nivel general, materiales, mano de obra, gastos generales, base 1993 (`109.3_*`) | **oct-2015** |
| IPIM / IPIB por producto | Base 1993, p. ej. «Cemento y cal índice mensual IPIB» `125.2_CC_1993_0_13` | **oct-2015** |
| IPIM nivel general base 2015 | `450.1_NIVEL_GENERAL_0_0_13_92` | sep-2026 |
| IPC nacional | `148.3_INIVELNAL_DICI_M_26` | oct-2026 |
| Índice de salarios | `149.1_*` por sector | jul-2026 |
| ISAC insumos | Hierro redondo, cemento, ladrillos huecos, cales, yeso, asfalto, sanitarios, pinturas (`33.3`/`33.4`/`33.5_ISAC_*`) | ago/sep-2026 |
| ICC de la Di Tella | ICC nacional y por región, capital e interior (`380.3_*`) | sep-2026 |
| Índices de precio por insumo de obra pública (dic-2015 en adelante) | **No están** | — |

**Cuidado con esta API:** hay series rotas. `448.1_NIVEL_GENERAL_0_0_13_46`
(«IPIM Nivel general», figura hasta ago-2026) devuelve con `last=3` los meses
2019-08, 2019-09 y 2019-10, y el último vale 4958,05 cuando los anteriores
rondan 380. La `450.1_…` de la misma serie anda bien. Toda serie de acá se
elige por id y se controla contra la fuente antes de usarla.

---

## 2. Qué reemplaza y qué suma

Lo que se carga hoy, medido en la base el 05/12/2026:

| Serie en la app | Fuente de hoy | Qué hay | API-INDEC | datos.gob.ar |
|---|---|---|---|---|
| `indec_op_*` (ICC_MATERIALES 206, IPIB_APERTURA 160, ICC_GASTOS 22, ICC_MANO_OBRA 16, ICC_INCISOS 11, ICC_SERVICIOS 8, ICC_EQUIPOS 7, IPIB_INCISOS 6) | `op_icc_sipm_2016.xls`, 8 de sus 9 hojas | oct-2015 (ICC) / dic-2015 (IPIB) a oct-2026 | **Reemplaza** la bajada y el parseo del .xls: misma información, con CPC, CIIU, inciso y origen en columnas y la marca `*` en `observaciones`. Trae además la hoja «4, ICC cont.», que hoy no se carga. **Pierde** oct y nov-2015 del ICC: la tabla arranca en dic-2015 | No la tiene |
| `indec_op_revisiones` (64.509 filas, 8 fotos entre jul-2022 y nov-2026) | Diferencia entre fotos del .xls | — | **No reemplaza.** La API da el valor de hoy y si es provisorio, no las versiones anteriores. Las fotos y el delta siguen siendo nuestros | — |
| `INFLACION_INDEC` / `IPC_NIVEL` | BCRA (`scrapers/bcra.py`) | ene-2001 a oct-2026 | **Suma** las regiones, y la que nos toca es el **NEA** (Corrientes), más divisiones y subclases. No reemplaza la historia anterior a dic-2016 | Tiene el nivel general nacional, al día. No aporta sobre el BCRA |
| `SALARIOS` (5 columnas) | CSV del INDEC (`indice_salarios.csv`) | oct-2015 a sep-2026 | Lo mismo en otro formato. Ganancia chica | Igual, con un mes más de atraso |
| `ICC_CABA`, `ICC_BUENOS_AIRES`, `ICC_CORDOBA`, `ICC_SANTA_FE` | iKiwi (`scrapers/icc.py`), rotuladas «ICC INDEC» en `SERIES_CONTRATO` | ene-2015 a oct-2026 | El ICC del INDEC es **solo del Gran Buenos Aires**. La API lo da directo, con capítulos y aperturas. Los de Córdoba y Santa Fe no son del INDEC: son de las direcciones provinciales de estadística | ICC GBA base 1993 hasta oct-2015, para empalmar hacia atrás |
| `CAC` | CAMARCO | 2011 a oct-2026 | No es del INDEC | No |
| — (no está) | — | — | `sipm_precios_mayoristas`: IPIM e IPP completos. `EMAE` construcción | ISAC insumos (volúmenes), ICC de la Di Tella, historia base 1993 |

**Conclusión por pieza**

1. **`indec_op_*`: conviene pasar a la API cuando haya token**, y dejar el .xls
   de reserva. Hoy el riesgo es que el INDEC cambie una hoja de lugar y el
   parser lea mal sin avisar; el modo por hoja de `HOJAS` existe por eso. Con la
   API la estructura viene declarada. Dos cosas a mirar con los datos en la mano:
   (a) si los códigos de la API coinciden con los nuestros (`37440-11`, inciso
   `m)`…), porque `indec_op_conceptos` es la clave que usa Obra; (b) cómo marca la
   API los dos meses del ICC que le faltan (oct y nov-2015). Los dejaría como
   están en la base: no se borra historia porque la fuente nueva no la tenga.
2. **Las revisiones siguen siendo nuestras.** La API pisa el valor igual que el
   .xls. La foto mensual y el delta de `indec_op_revisiones` (con la corrección
   del 13/09/2026, que compara también la marca de provisorio) se mantienen;
   solo cambia de dónde sale la foto.
3. **IPC: sumar el NEA**, sin tocar `INFLACION_INDEC`. No es una base paralela:
   es otra serie (otra región), no una copia de la nacional.
4. **ICC por provincia: corregir el rótulo.** `SERIES_CONTRATO` dice «ICC INDEC -
   Córdoba» y «ICC INDEC - Santa Fe», y el INDEC no los publica. Hay que ver con
   Juan de quién son de verdad antes de que un contrato los cite (pregunta 4).
5. **Salarios: no hay apuro.** El CSV anda.
6. **datos.gob.ar sirve para atrás y para volumen**, no para reemplazar nada de
   hoy: el empalme base 1993 (1995–2015) del ICC y del IPIB por producto, y el
   ISAC.

### Más estable, más historia, revisiones

- **Estabilidad.** A favor de la API: estructura declarada, filtros y la marca de
  provisorio por fila. En contra: está en BETA, el token vence cada 12 meses (si
  nadie lo renueva, la carga se cae un día cualquiera) y es una cuenta personal.
  Con el .xls de reserva el riesgo queda acotado.
- **Historia.** No hay más. La API arranca en nov/dic-2015, igual que el .xls.
  Para antes de 2015 están los `SH-ICC-*.xls` (ya anotados en el scraper) y las
  series base 1993 de datos.gob.ar.
- **Revisiones.** La API dice qué meses son provisorios (`*`) pero no guarda la
  versión anterior. Igual que hoy: la foto la guardamos nosotros.

### Algo que apareció de paso

La hoja «4, ICC cont.» del .xls, que el scraper describe como «materiales del
ICC con precio de referencia», en realidad trae **índices** de cuatro incisos
del art. 15: c) pisos y revestimientos, m) aceros (hierro aletado), n) cemento y
q) arena, desde oct-2015. No se carga (no está en `HOJAS`). Probablemente sea la
misma información que los materiales de la hoja 11 y 12 (`41242-11`,
`37440-11`, `15310-11`), pero eso hay que comprobarlo antes de afirmarlo. El
comentario del scraper conviene corregirlo cuando se toque ese archivo.

---

## 3. Insumos de construcción: INDEC contra proveedores

### 3.1 Qué da el INDEC

- **Índice de precio por insumo:** ya lo tenemos en `indec_op_valores`
  (`ICC_MATERIALES`), y con la API vendría igual. Para los tres del pedido:

| Insumo | Código INDEC | Ítem del proveedor (Cerámica Norte) | `cod_sibra` |
|---|---|---|---|
| Cemento portland normal, en bolsa | `37440-11` | `050502100010006` CEMENTO PORTLAND X 25 KG (LOMA NEGRA) | `P03CE005b` |
| Ladrillo cerámico hueco | `37350-11` | `050504401010003` LADRILLO HUECO DE 1º 18X18X25 | `P03MH015` |
| Acero aletado conformado, en barra | `41242-11` | `050510401010004` HIERRO Aº TORS. Ø10 BR X 12 MT | `P03FA020` |

  Además hay arena fina (`15310-11`), cales (`37420-*`), cemento de albañilería
  (`37440-31`), hormigón elaborado (`37510-11`), ladrillo común (`37350-21`) y
  viguetas (`37550-11`), entre ~200.
- **Precio en pesos:** la API declara un `tipo_de_indicador` «precio promedio».
  Sin token no se pudo ver si lo trae para estos materiales. Si lo trae, se
  podría comparar también el nivel (cuánto cuesta en GBA contra Corrientes), no
  solo la variación.
- **Volumen (ISAC, datos.gob.ar):** despachos de cemento, hierro redondo y
  ladrillos huecos. No es precio, pero ayuda a leer: cuando el despacho cae y el
  precio del proveedor no baja, o al revés.

### 3.2 Qué tenemos de los proveedores

- `cotizaciones`: 3.492 filas, 333 insumos, 13 proveedores, de nov-2018 a
  dic-2026. Casi todo es de los últimos meses (correos de Serinar y Cerámica
  Norte, Easy, Bercomat, MercadoLibre).
- **Ítems con historia larga:** solo tres, justo los del pedido, de Cerámica
  Norte: cemento (42 meses con precio), ladrillo hueco (41) y hierro Ø10 (41),
  desde nov-2018. El resto tiene 1 a 3 meses: 940 ítems con un mes, 889 con dos,
  93 con tres. La historia de los demás se va a ir armando sola con los correos
  de cada mes.
- `vinculos_precios`: 336 vínculos, 273 `cod_sibra`, 7 proveedores.
- `precios_historicos` **no sirve para esto**: son 4 tickers bursátiles de data912.

**Datos a mirar antes de comparar** (revisado el 07/12/2026; lo que haya que
arreglar va a la cola de reparación, no se arregla solo):

- **Nombres de proveedor: no molesta.** «Cerámica Norte SA» y «CERAMICA NORTE
  SA» tienen el mismo `id_proveedor` (23); Serinar, con tres nombres, siempre el
  122. Los cruces van por `id_proveedor`. Para mirar: el CUIT está cargado en
  unas filas y en otras no, y el 206 tiene dos razones sociales («ELECTRO PUNTO
  - GAIPI» y «RED ELECTRO PUNTO S.R.L.»).
- **Cero adelante en `cod_prov`: ya resuelto en el código.** En Cerámica Norte,
  44 de 61 vínculos solo enganchan sin el cero, pero la app de índices
  (`_cod_prov_norm`, `codigos_vinculados`) y Obra (`codprov.norm_cod_prov`) lo
  ignoran. Quedan 8 vínculos sin ninguna cotización: los 3 de Hormicor (207),
  3 de Easy, 1 de Bercomat y 1 de Cerámica Norte.
- **Ofertas: ya decidido.** La oferta es respaldo del producto normal y gana el
  precio más nuevo (VIN-00204, en `notas` de `vinculos_precios`), y así lo usa
  `codigos_vinculados`. La comparación con el INDEC tiene que usar la misma regla.
- **IVA: queda una carga fuera de línea.** El 05/12 se pasaron a ×1,21 las cargas
  del 13/09 y del 15/10 (memoria «Cerámica Norte: IVA variable»). Hoy, en los
  mismos ítems, la del **13/09** (`EMAIL:1a09b8a6220018d3`) está **exactamente
  ×1,21 por encima** de la del 29/06 (`XLS_LOCAL:cxGrid1 2602147.xls`, 14 ítems),
  de la del 11/09 (`EMAIL:1a091b9448d5d164`: cemento 7.988,98 → 9.666,67,
  ladrillo 626,18 → 757,68, hierro Ø10 13.575,19 → 16.425,98) y de la del 15/10
  (9 ítems vuelven exacto ÷1,21: tabla de eucalipto 2.083,02 → 1.721,49, igual
  que el 29/06). O el 13/09 no estaba dividido dos veces, o las del 29/06 y el
  11/09 también lo estaban y faltan corregir. Se decide mirando el correo
  original del 13/09.
- Un vínculo dudoso: `HIERRO ANGULO 1"X1/8"X 6 MT.` está atado a `P03CD005b`
  ADHESIVO COMUN (y ese es además padrino).

### 3.3 Primera medición, con lo que ya hay

Hecha en el momento, solo lectura, con los tres ítems de Cerámica Norte contra
`indec_op_valores`. Toma el último precio de cada mes, los meses en que hay dato
de los dos lados (42, de nov-2018 a oct-2026), y compara variaciones:

| Insumo | Proveedor | INDEC | Diferencia acumulada | Corrimiento que mejor ajusta |
|---|---|---|---|---|
| Cemento portland | ×62,2 | ×58,7 | **+6,0 %** (el proveedor subió más) | INDEC 1 mes antes |
| Ladrillo hueco 18×18×25 | ×43,5 | ×47,6 | **−8,6 %** (subió menos) | INDEC 2 meses después |
| Hierro Ø10 | ×38,8 | ×47,0 | **−17,5 %** (subió menos) | INDEC 1 mes después |

Por año se ve que los caminos se separan mucho aunque al final se acerquen:

| Año (mismo tramo de meses) | Cemento prov. / INDEC | Ladrillo prov. / INDEC | Hierro prov. / INDEC |
|---|---|---|---|
| 2021 | +22 % / +18 % | +0 % / +37 % | +7 % / +32 % |
| 2022 | +57 % / +42 % | +67 % / +47 % | +54 % / +36 % |
| 2023 | +139 % / +202 % | +112 % / +224 % | +238 % / +344 % |
| 2024 | +47 % / +43 % | +42 % / +4 % | −3 % / +6 % |
| 2025 | +26 % / +13 % | −3 % / +2 % | +15 % / +4 % |
| 2026 (ene–oct) | +20 % / +21 % | +14 % / +10 % | −11 % / −1 % |

**Cómo leerlo.** Es una prueba de que la comparación se puede hacer, no un
resultado. El rezago sale de tramos de varios meses (los precios viejos no son
mensuales), las diferencias entre corrimientos son chicas y no está controlado
el IVA. La diferencia acumulada sí es firme: en ocho años, el hierro de Cerámica
Norte subió un 17,5 % menos que el índice del INDEC. Si un contrato se
redetermina por el índice del hierro, ese punto es margen a favor; si un
proveedor ajusta por índice, en contra.

### 3.4 Propuesta

Sin tablas nuevas que copien datos (*sin bases paralelas*): todo sale de
`cotizaciones`, `vinculos_precios` e `indec_op_valores`, que ya están.

1. **Un vínculo de insumo SIBRA a código INDEC.** Es lo único que no existe:
   decir que `P03FA020` (hierro Ø10) se mira contra `41242-11`. Dos opciones:
   una columna `cod_indec` en la tabla de insumos de SIBRA, o una tabla chica
   `insumo_indec (cod_sibra, grupo, codigo, origen, cuadro)`. Prefiero la tabla
   chica: un insumo puede mirarse contra más de un índice (hierro contra ICC y
   contra IPIB nacional) y no ensucia el maestro. Es un vínculo, no una copia.
   Juan elige.
2. **Una vista o consulta** (no tabla) que arme, por `cod_sibra` y proveedor:
   - la serie mensual del proveedor: último precio de cada mes, sin ofertas, con
     un solo criterio de IVA, y los meses sin dato vacíos (no se rellenan);
   - el índice del INDEC del mismo mes;
   - las dos llevadas a 100 en un mes base que elige el usuario.
3. **Tres números por insumo**, con tolerancia (*nada de comparaciones exactas*):
   - **diferencia acumulada** = (proveedor fin / proveedor base) ÷ (INDEC fin /
     INDEC base) − 1;
   - **rezago**: el corrimiento de −3 a +3 meses que mejor ajusta las
     variaciones. Se muestra solo si el mejor le gana al de 0 meses por un margen
     (p. ej. 20 % menos de error) y con al menos 12 tramos; si no, «sin rezago
     claro»;
   - **cuándo sube cada uno**: la lista de meses en que el proveedor sube más del
     X % y el mes en que lo refleja el INDEC.
4. **Pantalla:** en la pestaña Materiales, gráfico de barras de la variación
   mensual (proveedor contra INDEC) y la frase arriba («el hierro de Cerámica
   Norte subió 17,5 % menos que el INDEC desde nov-2018; el INDEC lo refleja un
   mes después»), con las cifras en la ventanita. Colores del tablero: dorado,
   azul y gris. Rotulado con o sin IVA.
5. **Antes de todo eso**, resolver el IVA de la carga del 13/09 (3.2). Sin eso
   la comparación mide la desprolijidad de la carga y no el mercado.

### 3.5 Primero, solo los padrinos (pedido de Juan, 07/12/2026)

Juan: no es prioridad, pero quiere al menos el vínculo de los padrinos para
ensayar la redeterminación con los valores del INDEC. Encaja con la decisión del
04/12: el índice de cada insumo es su padrino (`ID ACTUALIZACION RAPIDA` y
`COEF PADRINO` en `insumos.data`). Si cada padrino tiene su código del INDEC,
todos sus hijos lo heredan, y el ensayo es: obra → insumos → padrino → índice
del INDEC, con la regla del mes anterior en las dos puntas.

Hoy: 2.215 insumos, 243 con padrino, **27 padrinos**: 14 de mano de obra y 13
de materiales. Borrador del vínculo (lo confirma Juan):

| Padrino | Descripción | Hijos | INDEC propuesto |
|---|---|---|---|
| `P05DC004b` | Tubo Awaduct 110 mm cloacal | 74 | `ICC_MATERIALES 36320-12` Caño de PVC de 0,110 m (o `IPIB 36320-2` caños de polipropileno) |
| `P05AT011` | Caño H3 azul ½" | 48 | `ICC_MATERIALES 36320-21` Caño de polipropileno de 0,013 m |
| `P05AT311`, `P05AT312`, `P05AT611`, `P05AT612`, `P05AT631` | Cuplas, sobrepasos y buje H3 | 1 c/u | `ICC_MATERIALES 36320-41` Codo de polipropileno |
| `P03FA020` | Hierro aletado Ø10 | 8 | `ICC_MATERIALES 41242-11` Acero aletado conformado |
| `P25AF010` | Alambre de fardo recocido Nº16 | 7 | `IPIB_APERTURA 41263-1` Alambres de acero (nacional) |
| `P03AA010` | Arena mediana | 2 | `ICC_MATERIALES 15310-11` Arena fina |
| `P41DU002` | Cable unipolar 1,5 mm | 1 | `ICC_MATERIALES 46340-31` Cable con conductor unipolar |
| `P03CD005b` | Adhesivo común | 1 | `ICC_MATERIALES 37440-21` Adhesivo para pisos y revestimientos cerámicos |
| `IN455` | P1 Acc. PT Universal | 1 | A definir: no se entiende qué es |
| `O01AA002` | Oficial albañil especializado | 17 | `ICC_MANO_OBRA 51560-11` Oficial especializado |
| `O01AA001`, `O01AA003`, `O01AT001`, `O01AE001`, `O01AS001`, `O01AP003`, `O01AH003c` | Oficiales (albañil, colocador, techista, electricista, sanitarista, pintor, armador) | 28 + 7 | `ICC_MANO_OBRA 51560-12` Oficial |
| `O01AA101` | Medio oficial albañil | 7 | `ICC_MANO_OBRA 51560-13` Medio oficial |
| `O01AA201`, `O01AV001`, `O01AF201`, `O01AH201`, `O01AS201` | Ayudantes y peones | 29 + 6 | `ICC_MANO_OBRA 51560-14` Ayudante |

**Dónde guardarlo, sin bases paralelas:** una clave más en `insumos.data` del
padrino, por ejemplo `"INDEC": "ICC_MATERIALES|41242-11"`, al lado de `ID
ACTUALIZACION RAPIDA`. Son 27 filas y los hijos no se tocan. La tabla chica de
3.4 queda para cuando haga falta más de un índice por insumo.

**El ensayo:** para una obra (la 72, o la 126 de prueba), cada insumo del
presupuesto pesa por su importe; su factor es INDEC(mes anterior a hoy) ÷
INDEC(mes anterior al precio base) del código de su padrino. Se ponen al lado:
el factor ponderado del INDEC, el de los propios padrinos (su historia de
precios, N6) y el del índice del contrato (CAC, por ejemplo). Es una consulta
de solo lectura; no toca el certificado.

---

## 4. Preguntas para Juan

1. **Token.** ¿Te registrás vos en `api.indec.gob.ar/register` y generás el
   token? Es una cuenta personal, con correo y organización, y el token vence a
   los 12 meses. Iría en `.env` como `INDEC_API_TOKEN`, con un aviso en
   `chequear_fuentes.py` cuando falte un mes para que venza.
2. **Pasar `indec_op_*` a la API.** Con el token, ¿lo cambiamos y dejamos el .xls
   de reserva para cuando la API falle? ¿O la API solo controla al .xls durante
   unos meses (los dos tienen que dar lo mismo, con tolerancia) y recién después
   se cambia?
3. **IPC NEA.** ¿Lo sumamos como serie aparte, para contratos o controles en
   Corrientes?
4. **ICC por provincia.** Las series de iKiwi están rotuladas «ICC INDEC» y el
   INDEC solo publica el del Gran Buenos Aires. ¿Algún contrato cita «ICC
   Córdoba» o «ICC Santa Fe»? Si no, ¿les cambiamos el rótulo a la fuente real?
5. **Vínculo insumo a INDEC.** ¿Tabla chica `insumo_indec` o columna en el
   maestro de insumos? ¿Y lo cargamos a mano para los ~20 insumos que más pesan
   en los APU, o intentamos un primer match automático por descripción y lo
   revisás?
6. **IVA de la carga del 13/09 de Cerámica Norte.** Después del arreglo del
   05/12 quedó ×1,21 por encima del 29/06, del 11/09 y del 15/10 (3.2). ¿Se
   mira el correo original y se corrige la que esté mal?
7. **Padrinos.** ¿Va bien el borrador de 3.5, y se guarda como clave `INDEC` en
   `insumos.data` del padrino? ¿Qué es `IN455`?
8. **Historia vieja.** ¿Interesa empalmar el ICC y el IPIB base 1993
   (1995–2015) de datos.gob.ar, o con dic-2015 en adelante alcanza?

---

## 5. Cómo se probó

- Catálogo y documentación de la API-INDEC leídos en el navegador, y el OpenAPI
  (`/api/openapi?v=2`) bajado y leído con `py -I` en un directorio aparte.
- Datos: sin token, todas las tablas devuelven 401.
- datos.gob.ar: búsquedas y consultas reales con `curl` (ejemplos arriba).
- Base: consultas de solo lectura (`set transaction read only`, `statement_timeout`
  20 s) sobre `indec_op_*`, `series_valores`, `cotizaciones`, `vinculos_precios` y
  `precios_historicos`.
- El .xls `op_icc_sipm_2016.xls` del 05/12/2026 se bajó aparte para mirar la hoja
  4.
- No se tocó código ni la base, y no se commiteó nada.

Fuentes externas: [Documentación del Catálogo API-INDEC](https://api.indec.gob.ar/docs),
[API-INDEC en el sitio del INDEC](https://www.indec.gob.ar/indec/web/Nivel3-Tema-1-31),
[API de Series de Tiempo de datos.gob.ar](https://medium.com/datos-argentina/api-series-de-tiempo-c%C3%B3mo-se-usa-y-hacia-d%C3%B3nde-va-d38177ceec6b),
[pyindec (cliente de terceros, sobre el token)](https://github.com/morabdiego/pyindec).
