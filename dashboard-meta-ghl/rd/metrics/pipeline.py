"""Estado del pipeline y fricción comercial.

Esto NO es un embudo de conversión: GHL no expone el historial de cambios de etapa, así
que es imposible saber por dónde pasó cada lead. Lo que sí son hechos son dos cosas:
dónde está cada oportunidad abierta AHORA, y cuánto tiempo lleva ahí sin moverse
(lastStageChangeAt, que existe en la API y la versión anterior nunca usaba).

De ahí sale la pregunta que importa: dónde se acumulan leads y capital parados.
"""

from collections import defaultdict

from ..config import MIN_N
from .stats import rate
from .windows import in_window

STUCK_DAYS = 30


def snapshot(model: dict) -> dict:
    """Foto del pipeline abierto, por etapa, con antigüedad y capital potencial."""
    pipe = model.get("pipeline") or {"stage_order": [], "rows": []}
    rows = pipe["rows"]
    by_stage = defaultdict(list)
    for r in rows:
        by_stage[r["stage"]].append(r)

    stages = []
    for name in pipe["stage_order"]:
        items = by_stage.get(name, [])
        if not items:
            continue
        ages = sorted(i["days_in_stage"] for i in items
                      if i["days_in_stage"] is not None)
        stuck = [i for i in items
                 if i["days_in_stage"] is not None and i["days_in_stage"] > STUCK_DAYS]
        stages.append({
            "stage": name,
            "n": len(items),
            "capital_potencial": round(sum(i["amount"] for i in items), 2),
            "dias_mediana": ages[len(ages) // 2] if ages else None,
            "estancados": len(stuck),
            "capital_estancado": round(sum(i["amount"] for i in stuck), 2),
            "pct_estancado": (len(stuck) / len(items)) if items else None,
            "de_meta": sum(1 for i in items if i["channel"] == "meta"),
        })
    total_n = sum(s["n"] for s in stages)
    total_cap = round(sum(s["capital_potencial"] for s in stages), 2)
    total_stuck = sum(s["estancados"] for s in stages)
    return {
        "stages": stages,
        "total_abiertas": total_n,
        "capital_potencial": total_cap,
        "estancadas": total_stuck,
        "capital_estancado": round(sum(s["capital_estancado"] for s in stages), 2),
        "pct_estancado": rate(total_stuck, total_n, min_n=1, kind="ratio",
                              pop_num="oportunidades_estancadas",
                              pop_den="oportunidades_abiertas"),
        "stuck_days": STUCK_DAYS,
    }


def by_manager(model: dict, w_from, w_to) -> list[dict]:
    """Reuniones y cierres por gestor.

    Cuenta PERSONAS, no citas, y solo cuenta como cierre la venta posterior a la primera
    reunión asistida: una venta anterior no la causó esa reunión. La tasa de cierre solo
    se publica si el gestor supera la muestra mínima.
    """
    people = {p["contact_id"]: p for p in model["people"]}
    users = model.get("users") or {}

    first_attended = {}
    for a in model["appointments"]:
        if a["status"] != "showed" or not a["contact_id"] or not a["starts_at"]:
            continue
        cur = first_attended.get(a["contact_id"])
        if cur is None or a["starts_at"] < cur:
            first_attended[a["contact_id"]] = a["starts_at"]

    agg = defaultdict(lambda: {"citas": 0, "personas": set(), "asistieron": set(),
                               "noshow": set(), "cerraron": set(), "capital": 0.0})
    for a in model["appointments"]:
        if not in_window(a["booked_at"], w_from, w_to):
            continue
        u = agg[a["assigned_user_id"] or "—"]
        u["citas"] += 1
        cid = a["contact_id"]
        if not cid:
            continue
        u["personas"].add(cid)
        if a["status"] == "showed":
            u["asistieron"].add(cid)
            ref = first_attended.get(cid)
            person = people.get(cid)
            if ref and person:
                ventas = [s for s in person["sales"]
                          if s["closed_at"] and s["closed_at"] >= ref]
                if ventas:
                    u["cerraron"].add(cid)
                    u["capital"] += sum(s["amount"] for s in ventas)
        elif a["status"] == "noshow":
            u["noshow"].add(cid)

    out = []
    for uid, u in agg.items():
        resueltas = len(u["asistieron"]) + len(u["noshow"])
        out.append({
            "gestor": users.get(uid) or uid,
            "citas": u["citas"],
            "personas": len(u["personas"]),
            "asistieron": len(u["asistieron"]),
            "noshow": len(u["noshow"]),
            "cerraron": len(u["cerraron"]),
            "capital": round(u["capital"], 2),
            "tasa_asistencia": rate(len(u["asistieron"]), resueltas, kind="ratio",
                                    pop_num="asistieron", pop_den="citas_resueltas"),
            "tasa_cierre": rate(len(u["cerraron"]), len(u["asistieron"]), kind="ratio",
                                pop_num="cerraron", pop_den="asistieron"),
        })
    out.sort(key=lambda r: -r["citas"])
    return out


def min_n() -> int:
    return MIN_N
