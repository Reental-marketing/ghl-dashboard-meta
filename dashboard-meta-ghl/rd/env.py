"""Carga de credenciales. Prioriza os.environ para que en CI no haga falta ningún .env."""

import logging
import os
import sys
from pathlib import Path

from .config import DEFAULT_AD_ACCOUNT

log = logging.getLogger("rd.env")
ROOT = Path(__file__).resolve().parent.parent
REQUIRED = ("META_ACCESS_TOKEN", "GOHIGHLEVEL_API_KEY", "GOHIGHLEVEL_LOCATION_ID")


def load_env(explicit: str | None = None) -> dict:
    """Credenciales: primero el entorno (para CI), después el fichero.

    Si una variable existe en ambos sitios con valores distintos, se avisa: un token
    caducado exportado en el ~/.zshrc pisa silenciosamente el .env actualizado, y el
    síntoma es un 400 opaco de la API media hora después.
    """
    env = {k: os.environ[k] for k in
           (*REQUIRED, "META_AD_ACCOUNT_ID") if os.environ.get(k)}
    from_env = set(env)
    for p in ([Path(explicit)] if explicit else []) + [
            ROOT / ".env", ROOT / ".env.local",
            ROOT.parent / "reental-growth" / ".env.local"]:
        if p.is_file():
            for line in p.read_text().splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    k, v = k.strip(), v.strip().strip('"').strip("'")
                    if k in from_env and env[k] != v:
                        log.warning(
                            "%s difiere entre el entorno y %s — gana el entorno. "
                            "Si la API rechaza las credenciales, revisa tu ~/.zshrc.",
                            k, p.name)
                    env.setdefault(k, v)
            log.info("Credenciales de %s%s", p,
                     f" (+{len(from_env)} del entorno)" if from_env else "")
            break
    missing = [k for k in REQUIRED if not env.get(k)]
    if missing:
        sys.exit(f"Faltan credenciales: {', '.join(missing)} "
                 "(pon un .env o exporta las variables)")
    env.setdefault("META_AD_ACCOUNT_ID", DEFAULT_AD_ACCOUNT)
    return env
