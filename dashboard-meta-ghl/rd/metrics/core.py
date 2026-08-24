"""Métricas de portada, embudo y capital.

Cada métrica declara su población. Reglas que gobiernan todo:

- Personas, no opportunities: cualquier denominador de "gente" es un conjunto de
  contact_id deduplicado.
- Un inversor se asigna al mes de su PRIMERA venta y a ninguno más, para que la suma
  mensual cuadre con el total (antes sumaba 414 contra un total de 320).
- El gasto de Meta se compara solo contra hechos originados en Meta. Nunca gasto total
  contra conversiones atribuidas, que producía tres "coste por reunión" distintos.
- Captación nueva y cartera preexistente jamás se suman en una misma ratio.
"""

from .stats import count, money, rate
from .windows import in_window


def _spend_in(daily: list[dict], w_from, w_to) -> float:
    return round(sum(r["spend"] for r in daily
                     if in_window((r["date"] or "") + "T00:00:00+00:00", w_from, w_to)), 2)


def populations(model: dict, w_from, w_to) -> dict:
    """Conjuntos de contact_id y listas de hechos de una ventana concreta."""
    people = model["people"]
    by_id = {p["contact_id"]: p for p in people}

    nueva = {p["contact_id"] for p in people if p["origin_class"] == "captacion_nueva"}
    cartera = {p["contact_id"] for p in people if p["origin_class"] == "cartera_preexistente"}
    meta_any = {p["contact_id"] for p in people
                if p["origin_class"] == "captacion_nueva" and p["channel"] == "meta"}

    leads_all = {c for c in nueva if in_window(by_id[c]["created_at"], w_from, w_to)}
    leads_meta = leads_all & meta_any

    # Citas: agendadas por fecha de RESERVA, asistidas por fecha de la CITA.
    appts = model["appointments"]
    booked = [a for a in appts if in_window(a["booked_at"], w_from, w_to)]
    attended = [a for a in appts
                if a["status"] == "showed" and in_window(a["starts_at"], w_from, w_to)]
    resolved = [a for a in appts
                if a["is_resolved"] and in_window(a["starts_at"], w_from, w_to)]

    booked_meta = [a for a in booked if a["contact_id"] in meta_any]
    attended_meta = [a for a in attended if a["contact_id"] in meta_any]
    resolved_meta = [a for a in resolved if a["contact_id"] in meta_any]

    # Ventas: por fecha de cierre. Un inversor cuenta en la ventana de su primera venta.
    def sales_in(ids):
        out = []
        for c in ids:
            for s in by_id[c]["sales"]:
                if in_window(s["closed_at"], w_from, w_to):
                    out.append((c, s))
        return out

    sales_nueva = sales_in(nueva)
    sales_cartera = sales_in(cartera)
    sales_meta = sales_in(meta_any)

    def first_sale_investors(ids):
        return {c for c in ids
                if by_id[c]["first_sale_at"]
                and in_window(by_id[c]["first_sale_at"], w_from, w_to)}

    return {
        "by_id": by_id,
        "nueva": nueva, "cartera": cartera, "meta_any": meta_any,
        "leads_all": leads_all, "leads_meta": leads_meta,
        "booked": booked, "booked_meta": booked_meta,
        "attended": attended, "attended_meta": attended_meta,
        "resolved": resolved, "resolved_meta": resolved_meta,
        "sales_nueva": sales_nueva, "sales_cartera": sales_cartera,
        "sales_meta": sales_meta,
        "investors_nueva": first_sale_investors(nueva),
        "investors_meta": first_sale_investors(meta_any),
        "investors_cartera": first_sale_investors(cartera),
        "people_with_appt_meta": {a["contact_id"] for a in booked_meta if a["contact_id"]},
        "people_attended_meta": {a["contact_id"] for a in attended_meta if a["contact_id"]},
    }


def headline(model: dict, w_from, w_to) -> dict:
    """Las burbujas. Fila META y fila NEGOCIO TOTAL."""
    p = populations(model, w_from, w_to)
    spend = _spend_in(model["daily_spend"], w_from, w_to)

    capital_meta = round(sum(s["amount"] for _, s in p["sales_meta"]), 2)
    capital_nueva = round(sum(s["amount"] for _, s in p["sales_nueva"]), 2)
    capital_cartera = round(sum(s["amount"] for _, s in p["sales_cartera"]), 2)

    return {
        # --- fila META
        "inversion_meta": money(spend, "Inversión en Meta"),
        "leads_meta": count(len(p["leads_meta"]), "Leads de Meta"),
        "coste_por_lead_meta": rate(spend, len(p["leads_meta"]), kind="cost",
                                    pop_num="gasto_meta", pop_den="leads_meta",
                                    require_num=True),
        "citas_agendadas_meta": count(len(p["booked_meta"]), "Citas agendadas"),
        "citas_asistidas_meta": count(len(p["attended_meta"]), "Citas asistidas"),
        "coste_por_cita_agendada": rate(spend, len(p["booked_meta"]), kind="cost",
                                        pop_num="gasto_meta", pop_den="citas_meta",
                                        require_num=True),
        "capital_meta": money(capital_meta, "Capital captado vía Meta"),
        # --- fila NEGOCIO TOTAL
        "leads_totales": count(len(p["leads_all"]), "Leads totales"),
        "inversores_nuevos": count(len(p["investors_nueva"]), "Inversores nuevos"),
        "capital_nuevo": money(capital_nueva, "Capital de captación nueva"),
        "pct_meta_sobre_nuevo": rate(capital_meta, capital_nueva, min_n=1, kind="ratio",
                                     pop_num="capital_meta", pop_den="capital_nuevo"),
        # --- contextual, nunca en una ratio con gasto
        "capital_cartera": money(capital_cartera, "Cartera preexistente trabajada"),
        "inversores_cartera": count(len(p["investors_cartera"]), "Inversores de cartera"),
        "_spend": spend,
    }


def funnel(model: dict, w_from, w_to) -> dict:
    """Embudo de hechos verificables. Ninguna etapa del pipeline participa.

    Cada numerador es un subconjunto del denominador por construcción (se filtra el
    mismo conjunto de personas), lo que hace imposible una tasa mayor que 1.
    """
    p = populations(model, w_from, w_to)
    leads = p["leads_meta"]
    # De los leads captados en la ventana, cuáles agendaron (en cualquier momento)
    all_booked_ids = {a["contact_id"] for a in model["appointments"] if a["contact_id"]}
    all_attended_ids = {a["contact_id"] for a in model["appointments"]
                        if a["status"] == "showed" and a["contact_id"]}
    cohort_booked = leads & all_booked_ids
    cohort_attended = leads & all_attended_ids

    # Inversión posterior a la primera cita asistida: una venta anterior no la causó la cita.
    first_attended: dict[str, str] = {}
    for a in model["appointments"]:
        if a["status"] != "showed" or not a["contact_id"] or not a["starts_at"]:
            continue
        cur = first_attended.get(a["contact_id"])
        if cur is None or a["starts_at"] < cur:
            first_attended[a["contact_id"]] = a["starts_at"]

    invested_after = set()
    for c in cohort_attended:
        ref = first_attended.get(c)
        person = p["by_id"][c]
        if ref and any(s["closed_at"] and s["closed_at"] >= ref for s in person["sales"]):
            invested_after.add(c)

    return {
        "steps": [
            {"key": "leads", "label": "Leads de Meta", "n": len(leads)},
            {"key": "agendaron", "label": "Agendaron reunión", "n": len(cohort_booked)},
            {"key": "asistieron", "label": "Asistieron", "n": len(cohort_attended)},
            {"key": "invirtieron", "label": "Invirtieron", "n": len(invested_after)},
        ],
        "tasa_lead_cita": rate(len(cohort_booked), len(leads), kind="ratio",
                               pop_num="leads_meta_con_cita", pop_den="leads_meta"),
        "tasa_asistencia": rate(len(p["attended_meta"]), len(p["resolved_meta"]),
                                kind="ratio", pop_num="citas_asistidas_meta",
                                pop_den="citas_resueltas_meta"),
        "tasa_cita_inversion": rate(len(invested_after), len(cohort_attended),
                                    kind="ratio", pop_num="asistieron_e_invirtieron",
                                    pop_den="leads_meta_que_asistieron"),
    }


def capital_por_euro(headline_curr: dict) -> dict:
    """Capital captado por euro invertido. NUNCA se llama ROAS: el monetaryValue es
    capital que aporta el cliente, no ingreso de Reental."""
    return rate(headline_curr["capital_meta"]["value"], headline_curr["_spend"],
                min_n=1, kind="per_euro", pop_num="capital_meta", pop_den="gasto_meta")
