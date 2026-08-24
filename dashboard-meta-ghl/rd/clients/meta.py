"""Cliente de la Meta Marketing API.

Meta es la fuente ÚNICAMENTE del gasto y de las métricas de entrega. Los leads y las
citas se cuentan en GHL: Meta no ve los calendarios sin píxel ni las citas creadas a
mano, y además imputa sus conversiones a la fecha del clic.
"""

import json
import logging

from ..config import META_BASE, UA
from ..http import api_get

log = logging.getLogger("rd.meta")

# `schedule` NO existe en el campo `actions`; solo en `conversions` como schedule_total.
INSIGHT_FIELDS_BASE = ("campaign_id,campaign_name,spend,impressions,clicks,"
                       "actions,conversions")


class MetaClient:
    def __init__(self, token: str, account: str):
        self.token = token
        self.account = account if account.startswith("act_") else "act_" + account

    def get(self, path: str, params: dict):
        return api_get(f"{META_BASE}/{path}", dict(params, access_token=self.token),
                       {"User-Agent": UA})

    def paged(self, path: str, params: dict):
        out, res = [], self.get(path, params)
        while True:
            out.extend(res.get("data", []))
            nxt = res.get("paging", {}).get("next")
            if not nxt:
                return out
            res = api_get(nxt, None, {"User-Agent": UA})

    def account_info(self) -> dict:
        return self.get(self.account, {"fields": "name,currency"})

    def insights(self, level: str, since: str, until: str, extra_fields: str = "",
                 time_increment: str | int | None = None) -> list[dict]:
        params = {
            "level": level,
            "time_range": json.dumps({"since": since, "until": until}),
            "fields": INSIGHT_FIELDS_BASE + extra_fields,
            "limit": 500,
        }
        if time_increment is not None:
            params["time_increment"] = time_increment
        return self.paged(f"{self.account}/insights", params)

    def adset_insights(self, since: str, until: str) -> list[dict]:
        """Nivel adset: la unidad de decisión. La clave es adset_id, nunca el nombre."""
        return self.insights("adset", since, until, ",adset_id,adset_name")

    def daily_spend(self, since: str, until: str) -> list[dict]:
        return self.insights("account", since, until, time_increment=1)


def action_value(row: dict, field: str, names: tuple[str, ...]) -> float | None:
    """Primer action_type/conversion presente de la lista, o None si ninguno.

    Devolver None (y no 0) es deliberado: una campaña que no reporta ningún evento de
    lead no ha tenido cero leads, es que no lo mide. Confundirlos infló el CPL ×3,9 en
    la versión anterior.
    """
    found = {a["action_type"]: float(a["value"]) for a in row.get(field, [])}
    for n in names:
        if n in found:
            return found[n]
    return None


LEAD_ACTIONS = ("lead", "onsite_conversion.lead_grouped", "leadgen_grouped",
                "offsite_conversion.fb_pixel_lead")
SCHEDULE_CONVERSIONS = ("schedule_total", "schedule_website")
