"""Alertas operativas y salud del dato.

Solo fallos objetivos y arreglables. No opina sobre presupuesto.

La salud del tracking se mide sobre el denominador correcto: personas que entraron por
un formulario web. Medirla sobre todos los contactos del CRM mezclaba importaciones CSV y
altas manuales, que por definición no pueden tener UTMs, y producía un "91,4 % sin
atribución" que hacía parecer roto un tracking que funciona al 93,8 %.
"""

from ..config import UNRESOLVED_ALERT_PCT
from .stats import rate
from .windows import in_window


def quality(model: dict, w_from, w_to) -> dict:
    people = model["people"]
    forms = [p for p in people if p["entry_kind"] == "form"]
    forms_ok = [p for p in forms if p["campaign_id"] or p["adset_id"]
                or p["match_kind"] == "source_only"]

    appts = model["appointments"]
    in_win = [a for a in appts if in_window(a["booked_at"], w_from, w_to)]
    with_pixel = [a for a in in_win if a["calendar_has_pixel"]]
    no_pixel_cals = sorted({a["calendar_name"] for a in in_win if not a["calendar_has_pixel"]})

    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat()
    past = [a for a in appts if a["starts_at"] and a["starts_at"] < now
            and in_window(a["booked_at"], w_from, w_to)]
    unresolved = [a for a in past if not a["is_resolved"] and a["status"] != "cancelled"]

    manual = [a for a in in_win if not a["self_booked"]]
    schedule_meta = sum(a["schedule_meta"] or 0 for a in model["adsets"])

    alerts = []
    if no_pixel_cals:
        n_hidden = len(in_win) - len(with_pixel)
        alerts.append({
            "severity": "alta",
            "title": f"{len(no_pixel_cals)} calendarios sin píxel de Meta",
            "detail": f"{n_hidden} de {len(in_win)} citas del periodo son invisibles para "
                      f"Meta: {', '.join(no_pixel_cals)}. Añadir el píxel a esos "
                      f"calendarios mejora la optimización de las campañas.",
        })
    pct_unres = (len(unresolved) / len(past)) if past else 0
    if pct_unres > UNRESOLVED_ALERT_PCT:
        alerts.append({
            "severity": "alta",
            "title": f"{pct_unres:.0%} de las citas pasadas sin marcar resultado",
            "detail": f"{len(unresolved)} de {len(past)} citas ya celebradas siguen en "
                      f"Confirmed. Sin ese marcado no se puede saber quién asistió y la "
                      f"tasa de asistencia se calcula solo sobre las marcadas.",
        })
    macro = [p for p in people if p["match_kind"] == "macro_sin_renderizar"]
    if macro:
        alerts.append({
            "severity": "media",
            "title": f"{len(macro)} leads con macros de Meta sin sustituir en la URL",
            "detail": "Meta no reemplazó {{campaign.name}} / {{adset.name}} / "
                      "{{site_source_name}} en la URL de destino, así que llegaron "
                      "literales. Se cuentan como leads de Meta, pero no se pueden "
                      "imputar a ningún adset concreto: su gasto queda sin rendimiento "
                      "asignado en la tabla de adsets.",
        })

    no_lead_event = [a["campaign_name"] for a in model["adsets"]
                     if a["leads_meta"] is None and a["spend"] > 0]
    if no_lead_event:
        uniq = sorted(set(no_lead_event))
        alerts.append({
            "severity": "media",
            "title": f"{len(uniq)} campañas sin evento de lead configurado",
            "detail": "Meta no reporta ningún action_type de lead para: "
                      + ", ".join(uniq) + ". Su coste por lead no se puede contrastar "
                      "contra Ads Manager.",
        })

    return {
        "salud_tracking": rate(len(forms_ok), len(forms), kind="ratio",
                               pop_num="formularios_con_origen", pop_den="formularios"),
        "cobertura_pixel": rate(len(with_pixel), len(in_win), kind="ratio",
                                pop_num="citas_con_pixel", pop_den="citas"),
        "citas_sin_marcar": rate(len(unresolved), len(past), kind="ratio",
                                 pop_num="citas_sin_resolver", pop_den="citas_pasadas"),
        "citas_manuales": len(manual),
        "schedule_meta": schedule_meta,
        "citas_ghl": len(in_win),
        "alerts": alerts,
    }
