"""Cliente de GoHighLevel v2.

GHL es la fuente de verdad de personas, citas y ventas. Todas las descargas usan
endpoints en bloque: /contacts/search trae tags, customFields, attributionSource y las
opportunities embebidas, así que NUNCA hace falta un GET por contacto (eso costaba 136
de los 229 segundos de la versión anterior).
"""

import logging
import time
from datetime import datetime

from ..config import GHL_BASE, UA
from ..http import api_get, api_post

log = logging.getLogger("rd.ghl")


class GHLClient:
    def __init__(self, token: str, location: str):
        self.location = location
        self.h = {"Authorization": f"Bearer {token}", "Version": "2021-07-28",
                  "Accept": "application/json", "User-Agent": UA}
        self._custom_fields = None

    def get(self, path: str, params: dict | None = None):
        return api_get(GHL_BASE + path, params, self.h)

    def post(self, path: str, body: dict):
        return api_post(GHL_BASE + path, body, self.h)

    def custom_fields(self) -> list[dict]:
        """Memoizado: el esquema es estático y antes se pedía 3 veces por ejecución."""
        if self._custom_fields is None:
            self._custom_fields = self.get(
                f"/locations/{self.location}/customFields").get("customFields", [])
        return self._custom_fields

    def pipeline(self, name_prefix: str) -> dict:
        pls = self.get("/opportunities/pipelines",
                       {"locationId": self.location}).get("pipelines", [])
        for p in pls:
            if p["name"].lower().startswith(name_prefix.lower()):
                return p
        raise SystemExit(f"No hay pipeline que empiece por '{name_prefix}'. "
                         f"Disponibles: {[p['name'] for p in pls]}")

    def contacts_in_range(self, dt_from: datetime, dt_to: datetime) -> list[dict]:
        """Todos los contactos creados en el rango, paginación completa."""
        out: list[dict] = []
        body = {"locationId": self.location, "pageLimit": 100,
                "filters": [{"field": "dateAdded", "operator": "range", "value": {
                    "gte": dt_from.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "lte": dt_to.strftime("%Y-%m-%dT%H:%M:%SZ")}}],
                "sort": [{"field": "dateAdded", "direction": "desc"}]}
        total = 0
        while True:
            res = self.post("/contacts/search", body)
            batch = res.get("contacts", [])
            total = res.get("total", 0)
            out.extend(batch)
            if not batch or len(out) >= total or len(batch) < 100:
                break
            after = batch[-1].get("searchAfter")
            if not after:
                log.warning("Paginación de contactos cortada en %d/%d", len(out), total)
                break
            body["searchAfter"] = after
            time.sleep(0.08)
        log.info("Contactos: %d descargados (la API declara %d)", len(out), total)
        if total and len(out) < total:
            log.warning("Faltan %d contactos por paginación incompleta", total - len(out))
        return out

    def opportunities_since(self, pipeline_id: str, dt_from: datetime) -> list[dict]:
        """Opportunities creadas desde dt_from.

        Nota: el early-stop se hace DESPUÉS de extender, así que el conjunto incluye el
        resto de la página que cruzó el umbral. build_model filtra por fecha, de modo
        que el excedente es inofensivo y el resultado es determinista.
        """
        from ..model import parse_iso  # import local para evitar ciclo

        out, params = [], {"location_id": self.location, "pipeline_id": pipeline_id,
                           "limit": 100, "order": "added_desc"}
        while True:
            res = self.get("/opportunities/search", params)
            batch = res.get("opportunities", [])
            if not batch:
                break
            out.extend(batch)
            oldest = min((d for d in (parse_iso(o.get("createdAt")) for o in batch) if d),
                         default=None)
            if oldest and oldest < dt_from:
                break
            meta = res.get("meta", {})
            if not meta.get("startAfterId"):
                break
            params.update(startAfter=meta["startAfter"], startAfterId=meta["startAfterId"])
            time.sleep(0.1)
        log.info("Opportunities: %d desde %s", len(out), dt_from.date())
        return out

    def calendars(self) -> list[dict]:
        return self.get("/calendars/", {"locationId": self.location}).get("calendars", [])

    def events(self, calendar_id: str, dt_from: datetime, dt_to: datetime) -> list[dict]:
        return self.get("/calendars/events", {
            "locationId": self.location, "calendarId": calendar_id,
            "startTime": int(dt_from.timestamp() * 1000),
            "endTime": int(dt_to.timestamp() * 1000),
        }).get("events", [])

    def users(self) -> list[dict]:
        try:
            return self.get("/users/", {"locationId": self.location}).get("users", [])
        except Exception as e:  # scope opcional
            log.warning("No se pudieron leer usuarios (%s)", e)
            return []
