# CAMARCO y Gasoil (Construcción)

⚠ **Solo uso interno.** De CAMARCO se publica únicamente el Indicador Vial (Juan, 26/09/2026); los insumos viales y el
gasoil no salen en la página, el resumen público ni los exportes (26/12/2026). Este repositorio es el de la página
pública: **los datos leídos no se commitean**. Lo controla `pruebas/test_solo_interno.py`.

| Serie | Columnas | De dónde | Lector |
|---|---|---|---|
| `CAMARCO_INSUMOS_VIALES` | 28 insumos, desde 01/2012 | PDF mensual de CAMARCO; para cada mes vale la edición más nueva | `scrapers/camarco_insumos_viales.py` |
| `GASOIL_SURTIDOR` | `{CIUDAD}_{G2\|G3}` y `…_ESTACION`, desde 2017 | Secretaría de Energía, Res. 314/2016 | `scrapers/gasoil_surtidor.py` |

- **No se guardan** del PDF: dólar, jornal, cargas sociales, alícuotas y totales de equipos (ya tienen serie o son sumas).
- **Gasoil:** con IVA, horario diurno, promedio ponderado por días. Una estación por ciudad; su número (`idempresa`) va
  al lado del precio, 0 es el promedio municipal. El índice y la variación se calculan al mostrar y se cortan si cambia
  la estación: nunca se empalman dos estaciones.
- **Provisorios:** `series_provisorios`, por mes. En gasoil, un mes es provisorio si lo es alguna de las ciudades.
- **Meses corregidos por la fuente:** se pisan con `db.sincronizar_ancha`, que deja constancia en `series_correcciones`.
  Hace lo mismo que `corregir_valores_ancha`, pero compara en la base: bajan los conteos, no la serie.
- **Solo lo nuevo:** si la fuente no republicó, no se baja nada (marca en `datos/`, que se anota después de guardar).

## Dónde se ve
Índices es un módulo interno del sistema de Obra (Juan, 30/12/2026): la página entra por la puerta y pide todo a
`/_indices`, que va al server de 127.0.0.1. Lee cualquiera con lectura general; cargar o refrescar, solo administradores.
Las pantallas usan `/api/interno/camarco` y `/api/interno/gasoil`. La página publicada en la web no las tiene.

## Primera carga
No sale sola: con la serie vacía, los refrescos no escriben. Con el OK de Juan:

    py api/cargar_camarco_gasoil.py              # lee las fuentes y cuenta; no abre la base
    py api/cargar_camarco_gasoil.py --aplicar    # carga

Con `--aplicar`, primero cuenta en la base las filas de estas dos series. Tiene que dar cero: si hay alguna, respalda
solo esas y para sin escribir. No baja tablas enteras. Los conteos de antes, después y los esperados quedan en
`datos/respaldos/<fecha>_camarco-gasoil/conteos.json`.

## Cuánto baja de la base
Medido el 30/12/2026 contra un Postgres local con los datos completos, sin contar el cifrado de la conexión:

| Qué | Bytes |
|---|---|
| Primera carga de las dos series | ~1.400 |
| Refresco, la fuente no republicó | ~110 |
| Refresco con mes nuevo y correcciones | ~450 por serie |
| Abrir CAMARCO por primera vez, solo los insumos | ~258.000 |
| Abrir Gasoil después de CAMARCO | ~118.000 |
| Volver a abrir, si nadie escribió en `series_valores` | ~200 |

Las pantallas leen la serie entera y la guardan en memoria. Cualquier escritura en `series_valores`, aunque sea de otra
serie, hace que la próxima visita la baje de nuevo.

## Verlo y probarlo sin la base real
    py pruebas/servidor_local.py                 # http://127.0.0.1:8199, con los CSV de datos/camarco_gasoil/
    py pruebas/test_camarco_gasoil.py
    py pruebas/test_solo_interno.py
    PRUEBA_PG=postgresql://postgres@127.0.0.1:55439/postgres py pruebas/test_carga.py    # un Postgres local vacío
