"""Escalera por adset: gasto → leads → citas → asistidas → inversores → capital.

Sin recomendación automática de escalar o pausar: la decisión de presupuesto la toma el
equipo. Lo que sí hace el módulo es separar los adsets con muestra suficiente de los que
no la tienen, para que nadie compare un 0 % con n=1 contra un 50 % con n=30.
"""

from ..config import MIN_N
from .stats import rate
from .windows import in_window


def ladder(model: dict, w_from, w_to) -> dict:
    people = model["people"]
    by_id = {p["contact_id"]: p for p in people}

    # personas de Meta con adset resuelto (las de match source_only no se pueden imputar)
    people_by_adset: dict[str, set] = {}
    for p in people:
        if p["origin_class"] == "captacion_nueva" and p["channel"] == "meta" and p["adset_id"]:
            people_by_adset.setdefault(p["adset_id"], set()).add(p["contact_id"])

    appts_by_contact: dict[str, list] = {}
    for a in model["appointments"]:
        if a["contact_id"]:
            appts_by_contact.setdefault(a["contact_id"], []).append(a)

    rows = []
    for ad in model["adsets"]:
        ids = people_by_adset.get(ad["adset_id"], set())
        leads = {c for c in ids if in_window(by_id[c]["created_at"], w_from, w_to)}
        booked = [a for c in ids for a in appts_by_contact.get(c, [])
                  if in_window(a["booked_at"], w_from, w_to)]
        attended = [a for c in ids for a in appts_by_contact.get(c, [])
                    if a["status"] == "showed" and in_window(a["starts_at"], w_from, w_to)]
        investors, capital = set(), 0.0
        for c in ids:
            for s in by_id[c]["sales"]:
                if in_window(s["closed_at"], w_from, w_to):
                    investors.add(c)
                    capital += s["amount"]
        spend = ad["spend"]
        rows.append({
            "adset_id": ad["adset_id"],
            "adset_name": ad["adset_name"],
            "campaign_name": ad["campaign_name"],
            "spend": spend,
            "leads": len(leads),
            "citas": len(booked),
            "asistidas": len(attended),
            "inversores": len(investors),
            "capital": round(capital, 2),
            "coste_lead": rate(spend, len(leads), kind="cost",
                               pop_num="gasto_adset", pop_den="leads_adset"),
            "coste_cita": rate(spend, len(booked), kind="cost",
                               pop_num="gasto_adset", pop_den="citas_adset"),
            "deepest": _deepest_stage(len(leads), len(booked), len(attended), len(investors)),
        })

    rows.sort(key=lambda r: -r["spend"])
    with_sample = [r for r in rows if r["deepest"] is not None]
    without = [r for r in rows if r["deepest"] is None]
    return {
        "rows": with_sample,
        "sin_muestra": {
            "n_adsets": len(without),
            "spend": round(sum(r["spend"] for r in without), 2),
            "rows": without,
        },
    }


def _deepest_stage(leads: int, citas: int, asistidas: int, inversores: int) -> str | None:
    """La etapa más profunda con muestra suficiente, o None si ninguna la tiene."""
    for n, name in ((inversores, "inversores"), (asistidas, "asistidas"),
                    (citas, "citas"), (leads, "leads")):
        if n >= MIN_N:
            return name
    return None
