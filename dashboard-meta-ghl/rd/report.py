"""Construcción y validación del Report.

El Report es un dict JSON puro: sin set, sin datetime, sin closures. Eso lo hace
serializable, cacheable, testeable y diffeable entre semanas — la versión anterior
devolvía una closure dentro del dict de resultados y no se podía exportar nada.

validate_report() implementa los invariantes que bloquean el despliegue. Si alguno falla,
el build no publica: es preferible no tener dashboard que tener uno que miente.
"""

import json
import logging
from datetime import datetime, timezone

from .metrics import adsets as m_adsets
from .metrics import core, pipeline, quality
from .metrics.stats import delta
from .metrics.windows import in_window, iso_window

log = logging.getLogger("rd.report")


def build_report(model: dict, w: dict, generated_at: datetime | None = None,
                 data_as_of: str | None = None) -> dict:
    curr = core.headline(model, w["from"], w["to"])
    prev = core.headline(model, w["prev_from"], w["prev_to"])

    deltas = {k: delta(curr[k], prev[k]) for k in curr
              if not k.startswith("_") and isinstance(curr.get(k), dict)}

    rep = {
        "generated_at": (generated_at or datetime.now(timezone.utc)).isoformat(
            timespec="seconds"),
        "data_as_of": data_as_of,
        "window": iso_window(w),
        "account": {"name": model["account"].get("name"),
                    "currency": model["account"].get("currency", "EUR")},
        "headline": {k: v for k, v in curr.items() if not k.startswith("_")},
        "headline_prev": {k: v for k, v in prev.items() if not k.startswith("_")},
        "deltas": deltas,
        "capital_por_euro": core.capital_por_euro(curr),
        "funnel": core.funnel(model, w["from"], w["to"]),
        "adsets": m_adsets.ladder(model, w["from"], w["to"]),
        "pipeline": pipeline.snapshot(model),
        "gestores": pipeline.by_manager(model, w["from"], w["to"]),
        "quality": quality.quality(model, w["from"], w["to"]),
        "trend": _trend(model, w),
        "totales": {
            "personas": len(model["people"]),
            "opportunities": sum(p["n_opportunities"] for p in model["people"]),
            "citas": len(model["appointments"]),
        },
    }
    return rep


def _trend(model: dict, w: dict, weeks: int = 12) -> list[dict]:
    """Serie semanal para los dos gráficos de tendencia."""
    from datetime import timedelta

    out = []
    end = w["to"]
    for i in range(weeks - 1, -1, -1):
        wk_to = end - timedelta(days=7 * i)
        wk_from = wk_to - timedelta(days=6)
        p = core.populations(model, wk_from, wk_to)
        spend = round(sum(r["spend"] for r in model["daily_spend"]
                          if in_window((r["date"] or "") + "T00:00:00+00:00",
                                       wk_from, wk_to)), 2)
        n_leads = len(p["leads_meta"])
        out.append({
            "label": wk_from.strftime("%d/%m"),
            "spend": spend,
            "leads": n_leads,
            "coste_lead": round(spend / n_leads, 2) if n_leads else None,
            "citas": len(p["booked_meta"]),
            "asistidas": len(p["attended_meta"]),
        })
    return out


# ---------------------------------------------------------------- invariantes

SUBSET_PAIRS = [
    ("headline.leads_meta", "headline.leads_totales"),
    ("headline.citas_asistidas_meta", "headline.citas_agendadas_meta"),
    ("headline.capital_meta", "headline.capital_nuevo"),
]


def _get(rep: dict, path: str):
    node = rep
    for part in path.split("."):
        node = node[part]
    return node.get("value") if isinstance(node, dict) else node


def validate_report(rep: dict) -> list[str]:
    """Devuelve la lista de invariantes violados. Vacía = se puede publicar."""
    errs: list[str] = []

    # 1 — subconjunto <= superconjunto
    for sub, sup in SUBSET_PAIRS:
        a, b = _get(rep, sub), _get(rep, sup)
        if a is not None and b is not None and a > b + 1e-6:
            errs.append(f"{sub} ({a}) > {sup} ({b})")

    # 2 — ninguna tasa fuera de [0, 1]
    for name, node in _iter_rates(rep):
        if node["kind"] != "ratio":
            continue
        v = node.get("raw_value")
        if v is not None and (v < -1e-9 or v > 1 + 1e-9):
            errs.append(f"tasa fuera de rango en {name}: {v}")

    # 3 — el embudo es monótono decreciente
    steps = rep["funnel"]["steps"]
    for a, b in zip(steps, steps[1:]):
        if b["n"] > a["n"]:
            errs.append(f"embudo no monótono: {b['label']} ({b['n']}) > {a['label']} ({a['n']})")

    # 4 — suma de gasto por adset == gasto total declarado
    total_adsets = round(sum(r["spend"] for r in rep["adsets"]["rows"])
                         + rep["adsets"]["sin_muestra"]["spend"], 2)
    total_headline = rep["headline"]["inversion_meta"]["value"]
    if total_headline and abs(total_adsets - total_headline) > max(1.0, total_headline * 0.02):
        errs.append(f"gasto por adset ({total_adsets}) != gasto total ({total_headline})")

    # 5 — numerador y denominador de cada ratio declaran su población
    for name, node in _iter_rates(rep):
        if not node.get("pop_num") or not node.get("pop_den"):
            errs.append(f"ratio sin linaje de población: {name}")

    # 6 — el report es JSON puro
    try:
        json.dumps(rep)
    except TypeError as e:
        errs.append(f"report no serializable: {e}")

    # 7 — ventanas de igual duración y sin solape
    w = rep["window"]
    if w["prev_to"] >= w["from"]:
        errs.append("la ventana anterior se solapa con la actual")

    # 8 — todo adset se identifica por id numérico
    for r in rep["adsets"]["rows"] + rep["adsets"]["sin_muestra"]["rows"]:
        if not str(r["adset_id"]).isdigit():
            errs.append(f"adset_id no numérico: {r['adset_id']!r}")

    return errs


def _iter_rates(rep: dict):
    """Recorre el report y produce (ruta, nodo) de cada ratio construida con rate()."""
    def walk(node, path):
        if isinstance(node, dict):
            if "suppressed" in node and "kind" in node and "n" in node:
                yield path, node
                return
            for k, v in node.items():
                yield from walk(v, f"{path}.{k}" if path else k)
        elif isinstance(node, list):
            for i, v in enumerate(node):
                yield from walk(v, f"{path}[{i}]")
    yield from walk(rep, "")
