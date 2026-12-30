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
- **Meses corregidos por la fuente:** se pisan con `db.corregir_valores_ancha`, que deja constancia.
- **Solo lo nuevo:** si la fuente no republicó, no se baja nada (marca en `datos/`, que se anota después de guardar).

## Primera carga
No sale sola: con la serie vacía, los refrescos no escriben. Con el OK de Juan:

    py api/cargar_camarco_gasoil.py              # lee y cuenta, no escribe
    py api/cargar_camarco_gasoil.py --aplicar    # respalda las 3 tablas y carga

## Verlo y probarlo sin base
    py pruebas/servidor_local.py                 # http://127.0.0.1:8199, con los CSV de datos/camarco_gasoil/
    py pruebas/test_camarco_gasoil.py
    py pruebas/test_solo_interno.py
