# -*- coding: utf-8 -*-
"""Bajadas de solo lectura, con el certificado validado contra el almacén de Windows.

Los lectores más viejos usan `verify=False` para camarco.org.ar. Acá se
intenta primero la validación normal; solo si falla se pasa al `curl.exe` de
Windows, que valida y completa la cadena intermedia. Nunca se desactiva.
"""
from __future__ import annotations

import os
import shutil
import ssl
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request

AGENTE = {"User-Agent": "Mozilla/5.0"}


def _curl(url: str, segundos: int) -> bytes:
    exe = r"C:\Windows\System32\curl.exe"
    r = subprocess.run([exe if os.path.exists(exe) else shutil.which("curl") or "curl", "-sSfL", "-m", str(segundos),
                        "-A", AGENTE["User-Agent"], "--", url], capture_output=True)
    if r.returncode:
        raise RuntimeError(f"no se pudo bajar {url}: {r.stderr.decode('utf8', 'replace').strip()}")
    return r.stdout


def bajar(url: str, segundos: int = 60, rango: tuple[int, int] | None = None, intentos: int = 3) -> bytes:
    """El contenido de `url`. Con `rango=(a, b)` pide solo esos bytes (b incluido)."""
    if urllib.parse.urlsplit(url).scheme != "https":
        raise ValueError(f"solo https: {url}")
    cab = dict(AGENTE)
    if rango:
        cab["Range"] = f"bytes={rango[0]}-{rango[1]}"
    for i in range(intentos):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=cab), timeout=segundos) as r:
                if rango and r.status != 206:
                    raise RuntimeError("el servidor no respetó el rango: se corta para no bajar todo el archivo")
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code < 500 or i == intentos - 1:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if isinstance(getattr(e, "reason", None), ssl.SSLCertVerificationError) and not rango:
                return _curl(url, segundos)
            if i == intentos - 1:
                raise
        time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"no se pudo bajar {url}")
