"""Cliente HTTP con retry y backoff. Portado de dashboard.py sin cambios de comportamiento.

Cloudflare bloquea el User-Agent por defecto de Python en la API de GHL (error 1010),
por eso se envía uno de navegador.
"""

import json
import logging
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

try:
    import certifi
    SSL_CTX = ssl.create_default_context(cafile=certifi.where())
except ImportError:  # pragma: no cover
    SSL_CTX = ssl.create_default_context()

log = logging.getLogger("rd.http")

RETRY_CODES = (429, 500, 502, 503, 504)


def api_get(url: str, params: dict | None, headers: dict, retries: int = 6):
    """GET con retry + backoff exponencial para rate limits y errores 5xx."""
    full = url + (("?" + urllib.parse.urlencode(params)) if params else "")
    for attempt in range(retries):
        try:
            req = urllib.request.Request(full, headers=headers)
            with urllib.request.urlopen(req, timeout=90, context=SSL_CTX) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            body = e.read()[:400]
            if e.code in RETRY_CODES and attempt < retries - 1:
                wait = 2 ** attempt
                log.warning("HTTP %s en %s — retry en %ss", e.code, url, wait)
                time.sleep(wait)
                continue
            log.error("HTTP %s en %s: %s", e.code, full.split("?")[0], body)
            raise
        except (urllib.error.URLError, TimeoutError):
            if attempt < retries - 1:
                time.sleep(2 ** attempt)
                continue
            raise


def api_post(url: str, body: dict, headers: dict, retries: int = 6):
    """POST con la misma política de retry (GHL /contacts/search lo exige)."""
    data = json.dumps(body).encode()
    h = dict(headers, **{"Content-Type": "application/json"})
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, data=data, headers=h, method="POST")
            with urllib.request.urlopen(req, timeout=90, context=SSL_CTX) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            body_txt = e.read()[:400]
            if e.code in RETRY_CODES and attempt < retries - 1:
                time.sleep(2 ** attempt)
                continue
            log.error("HTTP %s en POST %s: %s", e.code, url, body_txt)
            raise
        except (urllib.error.URLError, TimeoutError):
            if attempt < retries - 1:
                time.sleep(2 ** attempt)
                continue
            raise
