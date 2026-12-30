# -*- coding: utf-8 -*-
"""Gasoil en surtidor (Secretaría de Energía, Res. 314/2016): una estación por ciudad.

Precio por litro CON IVA, horario diurno, promedio del mes ponderado por los días
que rigió cada precio. Al lado de cada precio se guarda la estación de la que salió
(`CORRIENTES_G2_ESTACION` = `idempresa` de Energía; 0 = promedio municipal).

El histórico pesa ~793 MB y no tiene datastore, pero está ordenado por empresa
(sin contar tildes, espacios ni signos) y acepta HTTP Range: se busca por
bisección el tramo de cada empresa y se baja solo eso.

⚠ SOLO USO INTERNO (Juan, 26/12/2026). Este repositorio es la página pública: los
datos leídos nunca van acá.
"""
from __future__ import annotations

import calendar
import csv
import datetime as dt
import io
import json
import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import red

CKAN = "https://datos.energia.gob.ar/api/3/action/resource_show?id="
HISTORICO = "d73d28c3-e8aa-45d6-a98c-ad38df501827"
VIGENTE = "3805dd67-4b26-456f-8d9f-261ccd37bb4a"
MUNI = ("https://docs.google.com/spreadsheets/d/e/2PACX-1vRZ8k_k5xj25qqLr5ba4_Ulp-1FM5sKMYfNJ3ohfqVb6zJReaKOtWl3olPeobZfCKrLfLb_XkqHQBf_"
        "/pub?gid=21893488&single=true&output=csv")  # la URL que da el package_show de la Municipalidad
MARCA = Path(__file__).resolve().parent.parent / "datos" / "gasoil_surtidor_leido.json"

# clave, idempresa, ciudad, rol, empresa, comienzo de la dirección, bandera, nombre corto
ESTACIONES = [
    ("NORDESTE", 4107, "Corrientes", "principal", "ESTACIONES DE SERVICIO DEL NORDESTE S.R.L.", "AV.3 DE ABRIL 402",
     "Shell", "Estaciones de Servicio del Nordeste"),
    ("ITATI", 3772, "Corrientes", "respaldo 1", "EE SS VIRGEN DE ITATI", "AV INDEPENDENCIA Y RUTA 12", "Shell", "Virgen de Itatí"),
    ("CALCAGNO", 104, "Resistencia", "principal", "CALCAGNO RICARDO OMAR", "AV. 25 DE MAYO 280", "Shell", "Calcagno"),
    ("LITORAL", 4849, "Posadas", "principal", "SERVICIOS DEL LITORAL S.A.", "AVDA. URUGUAY 5818/38", "Shell", "Servicios del Litoral"),
    # Formosa es la única que no es Shell: ninguna Shell de la ciudad informa desde 09/2025
    ("ALABERT", 3464, "Formosa", "principal", "MARIA ANTONIA ALABERT DE INSFRAN", "RUTA NAC. 11 Y RUTA NAC. 81",
     "Axion", "Alabert, rutas 11 y 81"),
    ("LIMA", 3747, "CABA", "principal", "ESTACION LIMA S.R.L.", "Lima 835", "Shell", "Estación Lima"),
]
MUNICIPAL = 0            # «estación» del promedio municipal, que no aclara el grado
PROVINCIA = {"Corrientes": "CORRIENTES", "Resistencia": "CHACO", "Posadas": "MISIONES", "Formosa": "FORMOSA",
             "CABA": "CAPITAL FEDERAL"}
CIUDADES = ["Corrientes", "Resistencia", "Posadas", "Formosa", "CABA"]
GRADOS = {"Gas Oil Grado 2": "G2", "Gas Oil Grado 3": "G3"}
COLUMNAS_PRECIO = [f"{c.upper()}_{g}" for c in CIUDADES for g in ("G2", "G3")]
COLUMNAS_SERIE = [x for c in COLUMNAS_PRECIO for x in (c, f"{c}_ESTACION")]
FUENTES = {e[1]: {"nombre": e[7], "bandera": e[6], "respaldo": e[3] != "principal"} for e in ESTACIONES} | {
    MUNICIPAL: {"nombre": "Municipalidad de Corrientes, promedio de la ciudad (no aclara el grado)", "bandera": "",
                "respaldo": True}}


def nz(s: str) -> str:
    """La clave por la que está ordenado el archivo: mayúsculas, sin tildes, espacios ni signos."""
    return re.sub("[^A-Z0-9]", "", unicodedata.normalize("NFD", s.upper()).encode("ascii", "ignore").decode())


# ── leer ────────────────────────────────────────────────────────────────────
def fecha_hora(t: str) -> dt.datetime:
    """Histórico «23/11/2020 00:00»; vigente «2026-11-02 13:23:00»."""
    for f in ("%d/%m/%Y %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%d/%m/%Y %H:%M:%S"):
        try:
            return dt.datetime.strptime(t.strip(), f)
        except ValueError:
            pass
    raise ValueError(f"fecha rara: {t!r}")


def eventos(texto: str, idempresa: int, empresa: str, direccion: str, provincia: str, vigente: bool = False) -> dict:
    """{grado: {fecha_hora: precio}} de una estación, solo horario diurno. Se pide el número
    Y el nombre, la dirección y la provincia: si Energía reasigna un número, no se mezcla."""
    c = dict(id=1, emp=3, dir=4, prov=6, prod=9, hor=11, pre=12, fec=13) if vigente else \
        dict(id=0, emp=1, dir=2, prov=4, prod=6, hor=8, pre=9, fec=10)
    out: dict = {"G2": {}, "G3": {}}
    for r in csv.reader(io.StringIO(texto)):
        if len(r) <= c["fec"] or r[c["prod"]] not in GRADOS or r[c["hor"]] != "Diurno":
            continue
        if r[c["id"]].strip() != str(idempresa) or not nz(r[c["emp"]]).startswith(nz(empresa)) or not nz(r[c["dir"]]).startswith(nz(direccion)) \
                or nz(r[c["prov"]]) != nz(provincia):
            continue
        out[GRADOS[r[c["prod"]]]][fecha_hora(r[c["fec"]])] = float(r[c["pre"]])
    return out


def sacar_atipicos(ev: dict, factor: float = 1.45) -> tuple[dict, list[dict]]:
    """Saca precios <= 0 y picos aislados: los que se apartan más de `factor` del
    anterior Y del siguiente, para el mismo lado. Una suba que se sostiene (12/2023)
    no es un pico y queda."""
    malos = [{"fecha": k, "precio": v, "motivo": "precio cero o negativo"} for k, v in ev.items() if v <= 0]
    v = {k: x for k, x in ev.items() if x > 0}
    cambio = True
    while cambio:
        cambio = False
        ks = sorted(v)
        for a, k, b in zip(ks, ks[1:], ks[2:]):
            if (v[k] > factor * v[a] and v[k] > factor * v[b]) or (v[k] * factor < v[a] and v[k] * factor < v[b]):
                malos.append({"fecha": k, "precio": v.pop(k), "motivo": f"pico aislado (antes {v[a]}, después {v[b]})"})
                cambio = True
                break
    return v, sorted(malos, key=lambda x: x["fecha"])


def confirmado_hasta(ev: dict, vigentes: dict, corte: dt.date, ultima_estacion: dt.date | None = None,
                     max_dias: int = 60) -> dt.date | None:
    """Hasta cuándo se sabe que rigió el último precio, según el archivo «vigente».

    Solo si ese archivo trae la misma última carga y la estación sigue informando
    (cargó CUALQUIER grado en los últimos `max_dias` antes del corte: un grado puede
    pasar dos meses sin cambiar mientras el otro se mueve). El archivo también arrastra
    estaciones que dejaron de informar hace más de un año: esas no se confirman.
    """
    if not ev or not vigentes:
        return None
    ult = max(ev)
    misma = max(vigentes).date() == ult.date() and vigentes[max(vigentes)] == ev[ult]
    return corte if misma and (corte - (ultima_estacion or ult.date())).days <= max_dias else None


def mensual(ev: dict, confirmado: dt.date | None = None, max_dias_sin_dato: int = 120) -> list[dict]:
    """Promedio ponderado por los días que rigió cada precio.

    Un mes vale solo si está entero: hay un precio vigente el día 1 y, en el último
    día del mes o después, otra carga o la confirmación del archivo «vigente». En
    ese segundo caso queda `provisorio`: una carga tardía todavía lo puede cambiar.
    """
    if not ev:
        return []
    por_dia = {}
    for k in sorted(ev):
        por_dia[k.date()] = ev[k]          # el último precio del día
    dias = sorted(por_dia)
    fin = max(dias[-1], confirmado) if confirmado else dias[-1]
    out, x = [], dias[0].replace(day=1)
    while x <= fin:
        n = (x + dt.timedelta(32)).replace(day=1)
        if dias[0] <= x and fin >= n - dt.timedelta(1):
            suma, cambios = 0.0, 0
            for i in range((n - x).days):
                d = x + dt.timedelta(i)
                vig = max(q for q in dias if q <= d)
                suma += por_dia[vig]
                cambios += d in por_dia
            antig = (max((q2 - q1).days for q1, q2 in zip(dias, dias[1:]) if q1 < n and q2 > x)
                        if any(q > x for q in dias) else (fin - dias[-1]).days)
            out.append({"periodo": f"{x:%Y-%m}", "precio": round(suma / (n - x).days, 2), "cargas_en_el_mes": cambios,
                        "provisorio": int(dias[-1] < n - dt.timedelta(1)),
                        "aviso": f"el precio no cambió en {antig} días" if antig > max_dias_sin_dato else ""})
        x = n
    return out


def numero_muni(t: str) -> float | None:
    """La planilla mezcla «1565,28», «1.565,28» y NULL."""
    t = (t or "").strip()
    if t in ("", "NULL"):
        return None
    if re.fullmatch(r"\d{1,3}(\.\d{3})+(,\d+)?", t):
        t = t.replace(".", "")
    return float(t.replace(",", "."))


def municipal(texto: str) -> dict[str, float]:
    out = {}
    for r in csv.DictReader(io.StringIO(texto.lstrip("\ufeff"))):
        d, m, a = r["fecha"].split("/")
        v = numero_muni(r["gasoil"])
        if v:
            out[f"{a}-{m}"] = v
    return out


# ── armar ───────────────────────────────────────────────────────────────────
def elegir(tramos: list[tuple[int, dict[str, float]]]) -> dict[str, tuple[float, int]]:
    """{periodo: (precio, estación)}. `tramos`: (estación, {periodo: precio}), la principal primero.

    El PRECIO es siempre el leído de su estación: nunca se reescala ni se empalma. Los
    respaldos tapan huecos, no estiran la serie para atrás.
    """
    ini = min(tramos[0][1], default=None)
    if ini is None:
        return {}
    out: dict[str, tuple[float, int]] = {}
    for est, s in tramos:
        for p, v in s.items():
            if p >= ini and p not in out:
                out[p] = (v, est)
    return out


def armar(historicos: dict[str, str], vigente: str, municipal_csv: str, corte: dt.date) -> list[dict]:
    """Una fila por mes (fecha = último día) con precio y estación por ciudad y grado.
    Un mes es provisorio si lo es el precio de cualquiera de las ciudades."""
    por_est: dict = {}
    prov = set()
    for clave, ident, ciudad, _, emp, dir_, *_ in ESTACIONES:
        H = eventos(historicos[clave], ident, emp, dir_, PROVINCIA[ciudad])
        V = eventos(vigente, ident, emp, dir_, PROVINCIA[ciudad], vigente=True)
        ultima = max((k.date() for x in (H, V) for g in x for k in x[g]), default=None)
        for g in ("G2", "G3"):
            ev, malos = sacar_atipicos({**V[g], **H[g]})
            for x in malos:
                print(f"[gasoil_surtidor] {clave} {g} {x['fecha']:%d/%m/%Y}: $ {x['precio']} afuera, {x['motivo']}")
            M = mensual(ev, confirmado_hasta(ev, V[g], corte, ultima))
            prov |= {(ident, g, m["periodo"]) for m in M if m["provisorio"]}
            por_est[ident, g] = {m["periodo"]: m["precio"] for m in M}
    muni = municipal(municipal_csv) if municipal_csv else {}
    meses: dict[str, dict] = {}
    for ciudad in CIUDADES:
        for g in ("G2", "G3"):
            T = [(e[1], por_est[e[1], g]) for e in ESTACIONES if e[2] == ciudad]
            if ciudad == "Corrientes" and g == "G2":
                T.append((MUNICIPAL, muni))
            col = f"{ciudad.upper()}_{g}"
            for p, (v, est) in elegir(T).items():
                a, m = int(p[:4]), int(p[5:])
                f = meses.setdefault(p, {"FECHA": f"{p}-{calendar.monthrange(a, m)[1]:02d}", "PROVISORIO": False})
                f[col], f[f"{col}_ESTACION"] = v, est
                f["PROVISORIO"] = f["PROVISORIO"] or (est, g, p) in prov
    return [meses[p] for p in sorted(meses)]


def puntos(filas: list[dict], columna: str, provisorios: set[str] = frozenset()) -> list[dict]:
    """La serie de una ciudad y grado para mostrar, con índice y variación.

    La variación existe solo si el mes anterior está y es de LA MISMA estación. Si no,
    el índice se corta y vuelve a empezar en 100 (`tramo` +1): comparar dos estaciones
    distintas mostraría un aumento que nadie cobró.
    """
    out: list[dict] = []
    for f in filas:
        v = f.get(columna)
        if v is None:
            continue
        fecha, est = str(f["FECHA"])[:10], int(f.get(f"{columna}_ESTACION") or 0)
        n = int(fecha[:4]) * 12 + int(fecha[5:7])
        ant = out[-1] if out else None
        sigue = ant and ant["_n"] == n - 1 and ant["estacion"] == est
        var = float(v) / ant["precio"] - 1 if sigue else None
        out.append({"fecha": fecha, "precio": float(v), "estacion": est, "_n": n,
                    "indice": ant["indice"] * (1 + var) if sigue else 100.0,
                    "tramo": ant["tramo"] if sigue else (ant["tramo"] + 1 if ant else 1),
                    "variacion": None if var is None else round(var * 100, 2),
                    "provisorio": fecha in provisorios, "respaldo": FUENTES.get(est, {}).get("respaldo", True)})
    return [{k: (round(x, 4) if k == "indice" else x) for k, x in p.items() if k != "_n"} for p in out]


# ── bajar ───────────────────────────────────────────────────────────────────
def bisecar(leer, total: int, clave: str, paso: int = 60_000, muestra: int = 6000) -> int:
    """Un byte anterior al primer renglón cuya empresa sea >= `clave`. `leer(a, b)` da bytes."""
    lo, hi = 0, total
    while hi - lo > paso:
        m = (lo + hi) // 2
        filas = leer(m, min(m + muestra, total) - 1).split(b"\n")[1:-1]
        emp = next((r[1] for x in filas for r in [next(csv.reader([x.decode("utf8", "replace")]), [])]
                    if len(r) >= 12), None)
        if emp is None or nz(emp) >= clave:
            hi = m
        else:
            lo = m
    return lo


def catalogo() -> dict:
    """URL, tamaño y fecha de cada archivo. Siempre del catálogo: el nombre del archivo cambia."""
    meta = {}
    for k, rid in (("historico", HISTORICO), ("vigente", VIGENTE)):
        r = json.loads(red.bajar(CKAN + rid))["result"]
        if not r["url"].startswith("https://datos.energia.gob.ar/"):
            raise ValueError(f"URL inesperada: {r['url']}")
        meta[k] = {"url": r["url"], "bytes": int(r["size"]), "actualizado": r["last_modified"]}
    return meta


def bajar_estacion(url: str, total: int, clave: str, empresa: str) -> str:
    """Los renglones de una empresa en el histórico, sin bajar los 793 MB."""
    leer = lambda a, b: red.bajar(url, rango=(a, b))  # noqa: E731
    k = nz(empresa)
    a, b = bisecar(leer, total, k), bisecar(leer, total, k + "ZZZ") + 120_000
    if b - a > 60_000_000:
        raise RuntimeError(f"{clave}: tramo de {b - a} bytes, demasiado grande")
    trozos = [leer(ini, min(ini + 4_000_000, b, total) - 1) for ini in range(a, min(b, total), 4_000_000)]
    lineas = b"".join(trozos).split(b"\n")[1:-1]
    ok = [x for x in lineas if nz(next(csv.reader([x.decode("utf8", "replace")]), ["", ""])[1:2][0]
                                   if x.count(b",") > 5 else "").startswith(k)]
    # si el tramo empieza o termina adentro de la empresa, la bisección quedó corta
    if not ok or ok[0] is lineas[0] or ok[-1] is lineas[-1]:
        raise RuntimeError(f"{clave}: el tramo no contiene a la empresa entera")
    return b"\n".join(ok).decode("utf8", "replace")


def fetch(releer: bool = False, forzar: bool = False) -> tuple[list[dict], dict]:
    """(filas, marca). Si Energía no republicó ninguno de los dos archivos, no baja nada.
    La marca se anota con `anotar` DESPUÉS de guardar: si la base falla, se vuelve a leer."""
    meta = catalogo()
    if not (releer or forzar) and MARCA.exists() and json.loads(MARCA.read_text(encoding="utf-8")) == meta:
        return [], meta
    H = meta["historico"]
    with ThreadPoolExecutor(4) as p:
        textos = dict(zip([e[0] for e in ESTACIONES],
                          p.map(lambda e: bajar_estacion(H["url"], H["bytes"], e[0], e[4]), ESTACIONES)))
    vig = red.bajar(meta["vigente"]["url"], 120).decode("utf8", "replace").lstrip("\ufeff")
    try:
        muni = red.bajar(MUNI).decode("utf8")
    except Exception as e:      # es el segundo respaldo: si no contesta, la serie sale igual
        print(f"[gasoil_surtidor] la planilla municipal no contestó ({type(e).__name__}): se sigue sin ella")
        muni = ""
    filas = armar(textos, vig, muni, dt.datetime.fromisoformat(meta["vigente"]["actualizado"]).date())
    if not filas or any(c not in f for c in ("CORRIENTES_G2",) for f in filas[-1:]):
        raise RuntimeError("gasoil: no salió el último mes de Corrientes; no se guarda nada")
    return filas, meta


def anotar(marca: dict) -> None:
    MARCA.parent.mkdir(exist_ok=True)
    MARCA.write_text(json.dumps(marca, indent=1), encoding="utf-8")


if __name__ == "__main__":      # py -m scrapers.gasoil_surtidor  (solo lee y muestra)
    for f in fetch(releer=True)[0][-3:]:
        print(f["FECHA"], "provisorio" if f["PROVISORIO"] else "definitivo", {c: f.get(c) for c in COLUMNAS_PRECIO})
