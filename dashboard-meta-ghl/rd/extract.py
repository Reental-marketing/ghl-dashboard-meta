"""Descarga de datos crudos. I/O puro: aquí no se calcula nada.

La ventana de extracción es más ancha que la de análisis, porque una venta cerrada hoy
puede pertenecer a un contacto creado hace meses.
"""

import logging
import time

from .cache import CacheStore
from .config import PIPELINE_NAME_PREFIX

log = logging.getLogger("rd.extract")


def fetch_raw(meta, ghl, w: dict, cache: CacheStore) -> dict:
    """Devuelve el RawBundle. `w` es la ventana con from/to/history_from (datetimes)."""
    t0 = time.time()
    hist_since = w["history_from"].strftime("%Y-%m-%d")
    since = w["from"].strftime("%Y-%m-%d")
    until = w["to"].strftime("%Y-%m-%d")
    key_params = {"since": since, "until": until}
    hist_params = {"since": hist_since, "until": until}
    trend_params = {"since": w["trend_from"].strftime("%Y-%m-%d"), "until": until}

    account = cache.get("meta_account", {}) or cache.put(
        "meta_account", {}, meta.account_info())

    # Gasto: SOLO la ventana de análisis. Si se mezclara con el histórico, la suma por
    # adset no cuadraría con el total y el invariante lo rechazaría (y con razón).
    meta_campaigns = cache.get("meta_campaigns", key_params) or cache.put(
        "meta_campaigns", key_params, meta.insights("campaign", since, until))
    meta_adsets = cache.get("meta_adsets", key_params) or cache.put(
        "meta_adsets", key_params, meta.adset_insights(since, until))

    # Índices de matching: ventana amplia, porque un lead de hace meses trae en su UTM
    # el id de un adset que hoy ya no gasta. De aquí solo se usan los IDs, nunca el gasto.
    idx_adsets = cache.get("meta_adsets_idx", hist_params) or cache.put(
        "meta_adsets_idx", hist_params, meta.adset_insights(hist_since, until))
    meta_ads = cache.get("meta_ads", hist_params) or cache.put(
        "meta_ads", hist_params, meta.insights("ad", hist_since, until,
                                               ",adset_id,adset_name,ad_id,ad_name"))
    idx_campaigns = cache.get("meta_campaigns_idx", hist_params) or cache.put(
        "meta_campaigns_idx", hist_params, meta.insights("campaign", hist_since, until))

    # Serie diaria: 12 semanas, lo que necesita el gráfico de tendencia.
    meta_daily = cache.get("meta_daily", trend_params) or cache.put(
        "meta_daily", trend_params,
        meta.daily_spend(trend_params["since"], until))
    log.info("Meta: %d campañas y %d adsets en ventana · índice de %d adsets y %d ads · "
             "%d días de serie (%.0fs)", len(meta_campaigns), len(meta_adsets),
             len(idx_adsets), len(meta_ads), len(meta_daily), time.time() - t0)

    pipeline = cache.get("ghl_pipeline", {}) or cache.put(
        "ghl_pipeline", {}, ghl.pipeline(PIPELINE_NAME_PREFIX))

    contacts = cache.get("ghl_contacts", key_params) or cache.put(
        "ghl_contacts", key_params,
        ghl.contacts_in_range(w["history_from"], w["to"]))
    opportunities = cache.get("ghl_opportunities", key_params) or cache.put(
        "ghl_opportunities", key_params,
        ghl.opportunities_since(pipeline["id"], w["history_from"]))

    calendars = cache.get("ghl_calendars", {}) or cache.put(
        "ghl_calendars", {}, ghl.calendars())
    events = cache.get("ghl_events", key_params)
    if events is None:
        events = []
        for c in calendars:
            evs = ghl.events(c["id"], w["history_from"], w["to"])
            events.extend(evs)
            time.sleep(0.08)
        cache.put("ghl_events", key_params, events)
    users = cache.get("ghl_users", {})
    if users is None:
        users = cache.put("ghl_users", {}, ghl.users())

    log.info("Extracción completa en %.0fs", time.time() - t0)
    return {
        "meta_account": account, "meta_campaigns": meta_campaigns,
        "meta_adsets": meta_adsets, "meta_ads": meta_ads, "meta_daily": meta_daily,
        "meta_adsets_idx": idx_adsets, "meta_campaigns_idx": idx_campaigns,
        "ghl_pipeline": pipeline, "ghl_contacts": contacts,
        "ghl_opportunities": opportunities, "ghl_calendars": calendars,
        "ghl_events": events, "ghl_users": users,
    }
