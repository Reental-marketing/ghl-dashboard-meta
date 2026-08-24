"""Entidades canónicas y normalización.

Regla de oro: la unidad de análisis es la PERSONA, nunca la opportunity. En la caché hay
6.654 opportunities sobre 6.080 contactos, con hasta 11 por persona; contar opportunities
como si fueran leads rompía todos los denominadores de la versión anterior.

Imputación temporal de cada hecho (Meta imputa a fecha de clic; nosotros no):
  - cita agendada  -> dateAdded  (fecha de reserva)
  - cita asistida  -> startTime  (fecha de la cita)
  - venta          -> lastStatusChangeAt
"""

import logging
from datetime import datetime, timezone

from .attribution import classify_origin, extract_origin, resolve_meta

log = logging.getLogger("rd.model")


def parse_iso(s):
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None


def _iso(dt) -> str | None:
    return dt.isoformat() if dt else None


def build_indexes(adset_rows: list[dict], ad_rows: list[dict],
                  campaign_rows: list[dict]) -> dict:
    """Índices de Meta por ID. Las campañas se resuelven a ID en extracción, para que
    renombrar una campaña no rompa la serie histórica."""
    return {
        "adset": {r["adset_id"]: r for r in adset_rows if r.get("adset_id")},
        "ad": {r["ad_id"]: r for r in ad_rows if r.get("ad_id")},
        "campaign_by_name": {r["campaign_name"].strip().lower(): r["campaign_id"]
                             for r in campaign_rows if r.get("campaign_name")},
        "campaign_name": {r["campaign_id"]: r["campaign_name"] for r in campaign_rows},
    }


def build_people(contacts: list[dict], opportunities: list[dict], idx: dict) -> list[dict]:
    """Una fila por persona, con su origen y sus ventas agregadas."""
    sales_by_contact: dict[str, list] = {}
    for o in opportunities:
        cid = (o.get("contact") or {}).get("id") or o.get("contactId")
        if not cid:
            continue
        sales_by_contact.setdefault(cid, []).append(o)

    people = []
    for c in contacts:
        cid = c.get("id")
        if not cid:
            continue
        created = parse_iso(c.get("dateAdded"))
        origin = extract_origin(c)
        origin_class, entry_kind = classify_origin(c, origin, created)
        meta = resolve_meta(origin, idx["adset"], idx["ad"], idx["campaign_by_name"])

        opps = sales_by_contact.get(cid, [])
        wins = []
        for o in opps:
            if (o.get("status") or "").lower() != "won":
                continue
            d = parse_iso(o.get("lastStatusChangeAt")) or parse_iso(o.get("createdAt"))
            wins.append({"opportunity_id": o.get("id"),
                         "closed_at": _iso(d),
                         "amount": float(o.get("monetaryValue") or 0)})
        wins.sort(key=lambda w: w["closed_at"] or "")
        people.append({
            "contact_id": cid,
            "created_at": _iso(created),
            "tags": [t.lower() for t in (c.get("tags") or [])],
            "origin_class": origin_class,
            "entry_kind": entry_kind,
            "channel": meta["channel"],
            "adset_id": meta["adset_id"],
            "campaign_id": meta["campaign_id"],
            "match_kind": meta["match_kind"],
            "utm_source": origin.get("utm_source"),
            "n_opportunities": len(opps),
            "sales": wins,
            "capital_won": round(sum(w["amount"] for w in wins), 2),
            "first_sale_at": wins[0]["closed_at"] if wins else None,
        })
    log.info("Personas: %d (de %d opportunities)", len(people), len(opportunities))
    return people


def build_appointments(events: list[dict], calendars: list[dict]) -> list[dict]:
    """Una fila por cita no borrada.

    Campos que la versión anterior ignoraba y aquí sí se usan: createdBy.source (separa
    la reserva self-service del alta manual del comercial), rescheduledAt, y la
    distinción entre dateAdded (reserva) y startTime (cita).
    """
    cal_by_id = {c["id"]: c for c in calendars}
    out = []
    for e in events:
        if e.get("deleted"):
            continue
        cal = cal_by_id.get(e.get("calendarId"), {})
        created_by = e.get("createdBy") or {}
        status = (e.get("appointmentStatus") or "").lower()
        out.append({
            "event_id": e.get("id"),
            "contact_id": e.get("contactId"),
            "calendar_id": e.get("calendarId"),
            "calendar_name": cal.get("name") or e.get("calendarId"),
            "calendar_has_pixel": bool(cal.get("pixelId")),
            "assigned_user_id": e.get("assignedUserId"),
            "booked_at": _iso(parse_iso(e.get("dateAdded"))),
            "starts_at": _iso(parse_iso(e.get("startTime"))),
            "status": status,
            "is_resolved": status in ("showed", "noshow"),
            "rescheduled": bool(e.get("rescheduledAt")),
            "created_source": created_by.get("source") or "unknown",
            "self_booked": (created_by.get("source") == "booking_widget"),
        })
    log.info("Citas: %d no borradas de %d eventos", len(out), len(events))
    return out


def build_adsets(adset_rows: list[dict], idx: dict) -> list[dict]:
    """Gasto por adset. La clave es adset_id; el nombre es solo etiqueta de display."""
    from .clients.meta import LEAD_ACTIONS, SCHEDULE_CONVERSIONS, action_value

    out = []
    for r in adset_rows:
        if not r.get("adset_id"):
            continue
        out.append({
            "adset_id": r["adset_id"],
            "adset_name": r.get("adset_name") or r["adset_id"],
            "campaign_id": r.get("campaign_id"),
            "campaign_name": r.get("campaign_name") or "",
            "spend": round(float(r.get("spend") or 0), 2),
            "impressions": int(float(r.get("impressions") or 0)),
            "clicks": int(float(r.get("clicks") or 0)),
            "leads_meta": action_value(r, "actions", LEAD_ACTIONS),
            "schedule_meta": action_value(r, "conversions", SCHEDULE_CONVERSIONS),
        })
    return out


def build_open_opportunities(opportunities: list[dict], pipeline: dict,
                             people: list[dict], now: datetime) -> dict:
    """Foto del pipeline: dónde está cada oportunidad ABIERTA ahora mismo.

    Esto no es un embudo de conversión — GHL no expone el historial de etapas, así que
    no se puede saber por dónde pasó nadie. Es la posición actual y cuánto tiempo lleva
    ahí, que sí son hechos y sí responden dónde se atasca el pipeline.
    """
    stages = pipeline.get("stages", [])
    stage_name = {s["id"]: s["name"] for s in stages}
    origin_by_contact = {p["contact_id"]: p["origin_class"] for p in people}
    channel_by_contact = {p["contact_id"]: p["channel"] for p in people}

    rows = []
    for o in opportunities:
        if (o.get("status") or "").lower() != "open":
            continue
        cid = (o.get("contact") or {}).get("id") or o.get("contactId")
        changed = parse_iso(o.get("lastStageChangeAt")) or parse_iso(o.get("createdAt"))
        rows.append({
            "contact_id": cid,
            "stage": stage_name.get(o.get("pipelineStageId"), "?"),
            "amount": float(o.get("monetaryValue") or 0),
            "days_in_stage": (now - changed).days if changed else None,
            "origin_class": origin_by_contact.get(cid),
            "channel": channel_by_contact.get(cid),
        })
    return {
        "stage_order": [s["name"] for s in sorted(stages, key=lambda s: s.get("position", 0))],
        "rows": rows,
    }


def build_model(raw: dict) -> dict:
    # El índice de matching cubre el histórico; el gasto, solo la ventana.
    idx = build_indexes(raw.get("meta_adsets_idx") or raw["meta_adsets"],
                        raw["meta_ads"],
                        raw.get("meta_campaigns_idx") or raw["meta_campaigns"])
    people = build_people(raw["ghl_contacts"], raw["ghl_opportunities"], idx)
    return {
        "people": people,
        "appointments": build_appointments(raw["ghl_events"], raw["ghl_calendars"]),
        "adsets": build_adsets(raw["meta_adsets"], idx),
        "daily_spend": [{"date": r.get("date_start"),
                         "spend": round(float(r.get("spend") or 0), 2)}
                        for r in raw["meta_daily"]],
        "calendars": [{"id": c["id"], "name": c.get("name"),
                       "has_pixel": bool(c.get("pixelId"))} for c in raw["ghl_calendars"]],
        "users": {u.get("id"): (u.get("name") or
                                f"{u.get('firstName', '')} {u.get('lastName', '')}".strip())
                  for u in raw["ghl_users"]},
        "campaign_names": idx["campaign_name"],
        "account": raw["meta_account"],
        "pipeline": build_open_opportunities(
            raw["ghl_opportunities"], raw.get("ghl_pipeline") or {},
            people, datetime.now(timezone.utc)),
    }
