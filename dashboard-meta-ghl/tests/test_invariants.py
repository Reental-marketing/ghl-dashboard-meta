"""Invariantes que bloquean la publicación.

Corren contra el report recién generado. Si alguno falla, el dashboard no se despliega:
es preferible no tener página a tener una que miente.
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rd.metrics.stats import delta, rate  # noqa: E402
from rd.report import validate_report  # noqa: E402

DATA = Path(__file__).resolve().parent.parent / "data"


def _latest_report():
    files = sorted(DATA.glob("report_*.json"))
    if not files:
        pytest.skip("sin report generado")
    return json.loads(files[-1].read_text())


def test_report_cumple_invariantes():
    rep = _latest_report()
    errs = validate_report(rep)
    assert not errs, "invariantes violados:\n" + "\n".join(f"  · {e}" for e in errs)


def test_report_es_json_puro():
    rep = _latest_report()
    json.dumps(rep)  # sin default=: falla si hay set, datetime o closures


def test_embudo_monotono():
    rep = _latest_report()
    steps = rep["funnel"]["steps"]
    for a, b in zip(steps, steps[1:]):
        assert b["n"] <= a["n"], f"{b['label']} supera a {a['label']}"


def test_capital_partes_suman_total():
    """Captación nueva y cartera son disjuntas por construcción."""
    rep = _latest_report()
    h = rep["headline"]
    assert h["capital_meta"]["value"] <= h["capital_nuevo"]["value"] + 0.01


# ---------------------------------------------------------------- unitarios

def test_rate_suprime_bajo_el_minimo():
    assert rate(5, 9)["suppressed"] is True
    assert rate(5, 10)["suppressed"] is False
    assert rate(5, 10)["value"] == 0.5


def test_rate_coste_sin_gasto_no_publica_cero():
    """0 € de gasto significa 'no hay dato', no 'cuesta cero'."""
    n = rate(0, 100, kind="cost", require_num=True)
    assert n["suppressed"] is True


def test_delta_ignora_bases_minusculas():
    """Pasar de 1 a 25 no es +2.400 %, es no tener con qué comparar."""
    curr = {"value": 25, "suppressed": False, "kind": "count"}
    prev = {"value": 1, "suppressed": False, "kind": "count"}
    assert delta(curr, prev) is None
    prev_ok = {"value": 20, "suppressed": False, "kind": "count"}
    assert delta(curr, prev_ok) is not None


def test_delta_no_se_inventa_sobre_suprimidos():
    curr = {"value": 0.5, "suppressed": False, "kind": "ratio"}
    prev = {"value": 0.2, "suppressed": True, "kind": "ratio"}
    assert delta(curr, prev) is None
