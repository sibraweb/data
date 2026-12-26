# Librerías de afuera, servidas desde nuestro servidor

Seguridad (plan de endurecimiento, 26/12/2026; Juan dio el OK para bajarlas): ninguna pantalla carga scripts de otro
dominio (esm.sh, unpkg, jsDelivr, cdnjs). Cada librería se bajó UNA vez del registro oficial de npm, se comparó el
paquete con el sha512 que publica npm (`dist.integrity`) y se copiaron solo los archivos que se usan, sin tocarlos.

**Para cambiar de versión:** bajar el paquete nuevo de `registry.npmjs.org`, comparar su sha512 con el publicado,
copiarlo en una carpeta nueva `<paquete>@<versión>/` y cambiar la ruta en las pantallas. La carpeta vieja no se pisa.

| Paquete | Versión | Paquete (npm) | sha512 del paquete (= el publicado) |
|---|---|---|---|
| chart.js | 4.4.1 | `registry.npmjs.org/chart.js/-/chart.js-4.4.1.tgz` | `C74QN1bxwV1v2PEujhmKjOZ7iUM4w6BWs23Md/6aOZZSlwMzeCIDGuZay++rBgChYru7/+QFeoQW0fQoP534Dg==` |

| Archivo | Del paquete | Bytes | sha256 |
|---|---|---|---|
| `chart.js@4.4.1/chart.umd.js` | `package/dist/chart.umd.js` | 205125 | `74401d738dd3e03ee5dfb3b6841210fe2c4ead8a960c4011ca4ba0b78a9fd8f3` |

Cada carpeta lleva la licencia del paquete (MIT las tres).

Pantallas: chart.js en `index.html`.
