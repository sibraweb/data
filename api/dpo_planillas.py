# -*- coding: utf-8 -*-
"""La planilla de DPO entra al sistema de dos formas (Juan, 24/12/2026: «nos
mandan y voy a tener que subir, o envío a web.sibra; nos mandan al email»):

    1. la ventana «Subir la planilla de DPO» del Buscador INDEC y DPO
       (POST /api/obra-publica/dpo/revisar y /cargar, en server.py);
    2. el job `dpo_correo` (api/dpo_correo.py), que lee la casilla de web.sibra.

Las dos pasan por acá y terminan en `cargar_dpo.guardar`, el mismo cargador de
la línea de comandos: la serie es `dpo_valores` (grupo, código, mes), con
`dpo_revisiones` para lo que DPO corrige hacia atrás.

⚠ NADA SE DUPLICA SI LLEGA DOS VECES. Dos defensas:
  - la base: (grupo, código, mes) es la clave, y el cargador escribe solo lo
    que cambió; la misma planilla dos veces escribe 0 valores;
  - el registro de planillas (por SHA-256 del archivo): una planilla ya cargada
    entera no se vuelve a leer contra la base, venga por correo o por la
    ventana, ni aunque el reenvío le cambie el nombre al adjunto.

⚠ No se borra lo subido: cada planilla queda guardada tal cual llegó en
C:\\SIBRA\\indices\\dpo\\planillas\\, con su registro en planillas.json.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import sys
import threading
from pathlib import Path

BASE = Path(__file__).parent
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(BASE.parent / "scrapers"))

import cargar_dpo  # noqa: E402
import dpo_items  # noqa: E402

CARPETA = Path(os.environ.get("SIBRA_DPO_DIR", str(
    Path(os.environ.get("SIBRA_INDICES_RUNTIME",
                        str(Path(os.environ.get("SIBRA_RUNTIME", r"C:\SIBRA")) / "indices"))) / "dpo")))
TOPE_BYTES = 40 * 1024 * 1024
_LOCK = threading.Lock()


def _registro_path() -> Path:
    return CARPETA / "planillas.json"


def registro() -> list[dict]:
    p = _registro_path()
    if not p.exists():
        return []
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return []


def _anotar(entrada: dict) -> None:
    with _LOCK:
        reg = registro()
        reg.append(entrada)
        CARPETA.mkdir(parents=True, exist_ok=True)
        tmp = _registro_path().with_suffix(".tmp")
        tmp.write_text(json.dumps(reg, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(_registro_path())


def sha(contenido: bytes) -> str:
    return hashlib.sha256(contenido).hexdigest()


def ya_cargada(h: str) -> dict | None:
    """La carga anterior de este mismo archivo que dejó todo adentro (sin nada
    retenido ni bloqueado). Una que dejó algo afuera no cuenta: se puede volver
    a cargar desde la ventana para meter lo retenido."""
    for e in reversed(registro()):
        if e.get("sha") == h and e.get("estado") == "cargada" and e.get("completa"):
            return e
    return None


def guardar_archivo(contenido: bytes, nombre: str) -> Path:
    """Copia tal cual llegó, por su hash: el mismo archivo no se guarda dos veces."""
    h = sha(contenido)
    limpio = re.sub(r"[^\w.\- ]+", "_", Path(nombre or "planilla.xls").name)[:120]
    destino = CARPETA / "planillas" / f"{h[:12]}__{limpio}"
    if not destino.exists():
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(contenido)
    return destino


def archivo_por_sha(h: str) -> Path | None:
    if not re.fullmatch(r"[0-9a-f]{64}", h or ""):
        return None
    for p in (CARPETA / "planillas").glob(f"{h[:12]}__*"):
        if sha(p.read_bytes()) == h:
            return p
    return None


def leer(contenido: bytes) -> tuple[list[dict], list[str]]:
    """(filas, avisos), o ValueError con lo que hay que decirle a la persona."""
    if len(contenido) > TOPE_BYTES:
        raise ValueError("el archivo pesa más de 40 MB: no es la planilla de DPO")
    if contenido[:4] == b"PK\x03\x04":
        raise ValueError("es un .xlsx; la planilla de DPO llega como .xls (Excel 97-2003). "
                         "Abrila y guardala como .xls, o pedila así")
    try:
        filas, avisos = dpo_items.leer(contenido)
    except Exception as e:
        raise ValueError(f"no se pudo abrir como planilla de Excel .xls ({e})") from e
    if not filas:
        raise ValueError("no tiene la hoja «Precios de Items» ni la de materiales con meses: "
                         "no es la planilla de DPO o cambió el formato · " + " · ".join(avisos))
    return filas, avisos


def _resumen(filas: list[dict]) -> dict:
    out = {}
    for g in (dpo_items.GRUPO_ITEMS, dpo_items.GRUPO_MATERIALES):
        fg = [f for f in filas if f["grupo"] == g]
        if not fg:
            continue
        per = sorted({f["periodo"] for f in fg})
        out[g] = {"codigos": len({f["codigo"] for f in fg}), "desde": per[0][:7],
                  "hasta": per[-1][:7], "meses": len(per)}
    return out


def procesar(contenido: bytes, nombre: str, *, origen: str, foto: str | None = None,
             aceptar: set[str] | None = None, escribir: bool = True,
             solo_nuevos: bool = False, extra: dict | None = None) -> dict:
    """Lee la planilla y la carga (o la simula). Nunca levanta excepción: el
    resultado dice `estado` = cargada | simulada | ya_cargada | error."""
    h = sha(contenido)
    base = {"sha": h, "nombre": nombre, "origen": origen, **(extra or {})}
    previa = ya_cargada(h)
    if previa:
        return {**base, "estado": "ya_cargada", "previa": previa,
                "mensaje": f"Esta planilla ya se cargó el {previa.get('cargada_el', '')[:10]} "
                           f"({previa.get('origen')}): no se vuelve a cargar."}
    try:
        filas, avisos = leer(contenido)
    except ValueError as e:
        return {**base, "estado": "error", "mensaje": str(e)}
    foto = foto or dt.date.today().isoformat()
    archivo = guardar_archivo(contenido, nombre)
    try:
        r = cargar_dpo.guardar(filas, foto, aceptar or set(), escribir=escribir,
                               solo_nuevos=solo_nuevos)
    except Exception as e:
        return {**base, "estado": "error", "mensaje": f"no se pudo hablar con la base ({e})",
                "resumen": _resumen(filas), "avisos": avisos}
    out = {**base, "foto": foto, "archivo": str(archivo), "resumen": _resumen(filas),
           "avisos": avisos}
    if "error" in r:
        return {**out, "estado": "error", "mensaje": r["error"]}
    completa = not r["retenidos"] and not r["bloqueados"]
    out.update({k: r[k] for k in ("nuevos", "corregidos", "retenidos", "meses_nuevos",
                                  "conceptos", "bloqueados")},
               cambiadas=[{k: c[k] for k in ("grupo", "codigo", "antes", "descripcion")}
                          for c in r["cambiadas"]],
               completa=completa)
    if not escribir:
        return {**out, "estado": "simulada"}
    out.update(estado="cargada", cargada_el=dt.datetime.now().isoformat(timespec="seconds"))
    _anotar({k: v for k, v in out.items() if k not in ("avisos", "cambiadas")})
    return out


def texto(r: dict) -> str:
    """Una línea para el panel de jobs y para Novedades."""
    if r["estado"] in ("error", "ya_cargada"):
        return f"{r.get('nombre')}: {r['mensaje']}"
    meses = r.get("meses_nuevos") or []
    t = (f"{r.get('nombre')}: {r['nuevos']} valores nuevos"
         + (f" ({meses[0]} a {meses[-1]})" if len(meses) > 1 else f" ({meses[0]})" if meses else "")
         + f", {r['corregidos']} corregidos por DPO")
    if r.get("retenidos"):
        t += (f", {r['retenidos']} correcciones hacia atrás RETENIDAS: cargala desde la ventana "
              "del Buscador para meterlas")
    if r.get("bloqueados"):
        t += f", {len(r['bloqueados'])} códigos con la descripción cambiada no se cargaron"
    return t + (" · SIMULADO, no se escribió nada" if r["estado"] == "simulada" else "")
