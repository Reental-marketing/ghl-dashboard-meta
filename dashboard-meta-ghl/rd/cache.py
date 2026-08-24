"""Caché en disco con TTL y marca de tiempo.

Sustituye a la caché anterior, que no sabía cuándo se había descargado el dato y cuyo
--no-cache borraba por glob todos los *.json del directorio (incluidos ajenos).
"""

import hashlib
import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger("rd.cache")

DEFAULT_TTL_S = 6 * 3600


class CacheStore:
    def __init__(self, root: Path, ttl_s: int = DEFAULT_TTL_S, enabled: bool = True):
        self.root = Path(root)
        self.ttl_s = ttl_s
        self.enabled = enabled
        if self.enabled:
            self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str, params: dict) -> Path:
        digest = hashlib.sha1(
            json.dumps(params, sort_keys=True, default=str).encode()).hexdigest()[:12]
        return self.root / f"{key}__{digest}.json"

    def get(self, key: str, params: dict):
        if not self.enabled or self.ttl_s <= 0:
            return None
        p = self._path(key, params)
        if not p.is_file():
            return None
        try:
            entry = json.loads(p.read_text())
        except (json.JSONDecodeError, OSError):
            return None
        age = time.time() - entry.get("fetched_at_epoch", 0)
        if age > self.ttl_s:
            log.info("Caché caducada para %s (%.0f min)", key, age / 60)
            return None
        log.info("Caché: %s (%.0f min de antigüedad, %d registros)",
                 key, age / 60, len(entry.get("payload") or []))
        return entry["payload"]

    def put(self, key: str, params: dict, payload):
        if not self.enabled:
            return payload
        entry = {
            "key": key,
            "params": {k: str(v) for k, v in params.items()},
            "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "fetched_at_epoch": time.time(),
            "ttl_s": self.ttl_s,
            "payload": payload,
        }
        self._path(key, params).write_text(json.dumps(entry))
        return payload

    def invalidate(self, key: str, params: dict):
        """Invalida UNA entrada. Nunca borra por patrón."""
        p = self._path(key, params)
        if p.is_file():
            p.unlink()

    def oldest_fetch(self) -> str | None:
        """La marca de tiempo más antigua en uso, para declararla en el HTML."""
        stamps = []
        for p in self.root.glob("*.json") if self.root.is_dir() else []:
            try:
                stamps.append(json.loads(p.read_text())["fetched_at"])
            except (json.JSONDecodeError, KeyError, OSError):
                continue
        return min(stamps) if stamps else None
