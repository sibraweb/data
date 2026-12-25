# -*- coding: utf-8 -*-
"""Que los pedidos a Obra digan qué programa los hace (S1a de EST-EB-SIS-004, 22/12/2026; S1b, 25/12/2026).

Obra (8000) deja de atender a cualquiera: entra la puerta, con su firma, y cada bot o job con su token
(`X-Servicio: <nombre>:<token>`). El token lo crea Obra al arrancar en `C:\\SIBRA\\servicios\\<nombre>.token`; en otra
PC va en la variable `SIBRA_TOKEN_<NOMBRE>` (p. ej. `SIBRA_TOKEN_BOTS`).

    import obra_servicio
    obra_servicio.instalar("bots")     # una vez, al arrancar el programa

Desde ahí todo `requests` a Obra (127.0.0.1:8000, localhost:8000 o lo que diga OBRA_API_BASE / AVISOS_API_BASE /
SIBRA_OBRA_URL / OBRA_URL) lleva la cabecera, sin tocar cada llamada. Para `urllib`:

    with obra_servicio.abrir(url_o_request, timeout=10, nombre="jobs") as r: ...

que pone la cabecera si el destino es Obra y **no sigue redirecciones** (urllib las sigue y reenvía las cabeceras al
destino nuevo: el token se iba con ellas; especialista, 22/12). `cabecera()` queda para quien arma el pedido a mano.

S1b: el token viaja solo a esta máquina (127.0.0.1, localhost, ::1) o a Tailscale (100.64.0.0/10, `*.ts.net`), que
van cifrados. A una dirección de la red de la oficina (192.168…, 10…) no, aunque la diga el `.env`: por la LAN iría en
texto plano.

Este archivo es el mismo en cada repo que habla con Obra: si se cambia, se cambia en todos (ver `pruebas_reforma/
ataques/LEEME.md` de Obra).
"""

from __future__ import annotations

import ipaddress
import os
from pathlib import Path
from urllib.parse import urlsplit

_nombre: str | None = None


def _token(nombre: str) -> str:
    v = (os.environ.get("SIBRA_TOKEN_" + nombre.upper().replace("-", "_")) or "").strip()
    if v:
        return v
    try:
        return (Path(os.environ.get("SIBRA_RUNTIME", r"C:\SIBRA")) / "servicios" / (nombre + ".token")).read_text(
            encoding="ascii").strip()
    except OSError:
        return ""


def cabecera(nombre: str | None = None) -> dict:
    """{"X-Servicio": "<nombre>:<token>"}, o {} si no hay token (Obra lo deja pasar mientras dure el aviso)."""
    n = nombre or _nombre
    t = _token(n) if n else ""
    return {"X-Servicio": n + ":" + t} if t else {}


def _host_puerto(url: str):
    """(host, puerto) como los ve urllib3, que es quien conecta (urlsplit y urllib3 leen distinto «http://malo\\@127…»:
    especialista, 22/12). Una URL con «\\» o con usuario («@») no es de Obra, nunca."""
    url = str(url)
    if "\\" in url or "@" in url.split("?")[0].split("#")[0]:
        return None
    try:
        from urllib3.util import parse_url
        p = parse_url(url if "://" in url else "http://" + url)
        host, puerto, esquema = p.host, p.port, p.scheme
    except Exception:
        try:
            p = urlsplit(url if "://" in url else "http://" + url)
            host, puerto, esquema = p.hostname, p.port, p.scheme
        except ValueError:
            return None
    return ((host or "").lower().strip("[]"), puerto or (443 if esquema == "https" else 80))


def host_seguro(host: str) -> bool:
    """Esta máquina o Tailscale: por donde el token no viaja en texto plano."""
    host = (host or "").lower().strip("[]").rstrip(".")
    if host == "localhost" or host.endswith(".ts.net"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_loopback or ip in ipaddress.ip_network("100.64.0.0/10")


def _destinos() -> set:
    d = {("127.0.0.1", 8000), ("localhost", 8000)}
    for var in ("OBRA_API_BASE", "AVISOS_API_BASE", "SIBRA_OBRA_URL", "OBRA_URL"):
        u = (os.environ.get(var) or "").strip()
        hp = _host_puerto(u) if u else None
        if hp and host_seguro(hp[0]):
            d.add(hp)
    return d


def es_de_obra(url: str) -> bool:
    hp = _host_puerto(url)
    return bool(hp) and host_seguro(hp[0]) and hp in _destinos()


def instalar(nombre: str) -> None:
    """Pone el token en todo pedido de `requests` a Obra. Se puede llamar más de una vez."""
    global _nombre
    _nombre = nombre
    try:
        import requests
    except ImportError:
        return
    Sesion = requests.sessions.Session
    if getattr(Sesion.request, "_obra_servicio", False):
        return
    original = Sesion.request

    def request(self, method, url, *args, **kwargs):
        if es_de_obra(url):
            cab = cabecera()
            if cab:
                h = dict(kwargs.get("headers") or {})
                h.setdefault("X-Servicio", cab["X-Servicio"])
                kwargs["headers"] = h
                # Obra no redirige a otro lado; si una respuesta lo hiciera, requests reenviaría el token
                kwargs["allow_redirects"] = False
        return original(self, method, url, *args, **kwargs)

    request._obra_servicio = True
    Sesion.request = request


def abrir(pedido, timeout=30, nombre: str | None = None):
    """`urllib.request.urlopen` para Obra: con el token si el destino es Obra, y sin seguir redirecciones (una 3xx
    vuelve como HTTPError, como cualquier otro error). `pedido` es una URL o un `urllib.request.Request`."""
    import urllib.request

    class _SinRedirigir(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None

    req = pedido if isinstance(pedido, urllib.request.Request) else urllib.request.Request(str(pedido))
    if es_de_obra(req.full_url):
        cab = cabecera(nombre)
        if cab and not req.has_header("X-servicio"):
            req.add_header("X-Servicio", cab["X-Servicio"])
    return urllib.request.build_opener(_SinRedirigir).open(req, timeout=timeout)
