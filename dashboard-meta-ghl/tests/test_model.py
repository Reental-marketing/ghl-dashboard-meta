"""Verificación del modelo contra los datos reales de la caché.

Estos tests reproducen las cifras que se verificaron a mano contra las APIs. Si alguna
cambia, o el CRM cambió o el modelo se rompió: en ambos casos hay que mirarlo.

Se saltan solos si no hay caché disponible (p.ej. en un CI limpio).
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rd.config import MIGRATION_CUTOVER  # noqa: E402
from rd.model import build_model, parse_iso  # noqa: E402

CACHE = Path(__file__).resolve().parent.parent / "output" / ".cache"


def _load(pattern):
    files = sorted(CACHE.glob(pattern))
    if not files:
        pytest.skip(f"sin caché para {pattern}")
    return json.loads(files[0].read_text())


@pytest.fixture(scope="module")
def model():
    contacts = _load("contacts_2*.json")
    opps = _load("opps_2*.json")
    events = _load("events_2*.json")
    raw = {
        "meta_account": {"name": "Reental Co", "currency": "EUR"},
        "meta_campaigns": [], "meta_adsets": [], "meta_ads": [], "meta_daily": [],
        "ghl_pipeline": {}, "ghl_contacts": contacts, "ghl_opportunities": opps,
        "ghl_calendars": [], "ghl_events": events, "ghl_users": [],
    }
    return build_model(raw)


def test_personas_no_opportunities(model):
    """Una persona es una persona, aunque tenga 11 opportunities."""
    people = model["people"]
    ids = {p["contact_id"] for p in people}
    assert len(ids) == len(people), "hay contact_id duplicados"
    con_opp = [p for p in people if p["n_opportunities"]]
    total_opps = sum(p["n_opportunities"] for p in people)
    # Verificado: 6.654 opportunities repartidas entre ~6.080 personas
    assert total_opps > len(con_opp), (
        f"{total_opps} opportunities sobre {len(con_opp)} personas: sin personas "
        "multi-opportunity el dedup no estaría haciendo nada")
    assert max(p["n_opportunities"] for p in people) > 1


def test_migration_cutover_sigue_vigente(model):
    """La fecha de corte debe seguir siendo la primera opportunity del pipeline."""
    fechas = [parse_iso(s["closed_at"]) for p in model["people"] for s in p["sales"]
              if s["closed_at"]]
    assert fechas, "sin ventas en la caché"
    assert min(fechas).date() >= MIGRATION_CUTOVER, (
        f"hay ventas anteriores a MIGRATION_CUTOVER ({MIGRATION_CUTOVER}); "
        "revisar la constante en rd/config.py")


def test_clasificacion_cartera_vs_captacion(model):
    """La cartera migrada debe concentrar la inmensa mayoría del capital."""
    people = model["people"]
    cartera = [p for p in people if p["origin_class"] == "cartera_preexistente"]
    nueva = [p for p in people if p["origin_class"] == "captacion_nueva"]
    assert cartera and nueva, "ambas clases deben existir"

    inv_cartera = [p for p in cartera if p["capital_won"] > 0]
    inv_nueva = [p for p in nueva if p["capital_won"] > 0]
    cap_cartera = sum(p["capital_won"] for p in cartera)
    cap_nueva = sum(p["capital_won"] for p in nueva)

    # Verificado a mano: ~306 inversores de cartera con ~7,02 M€ de 7,22 M€ (97%)
    assert len(inv_cartera) > len(inv_nueva) * 5
    assert cap_cartera / (cap_cartera + cap_nueva) > 0.85, (
        "la cartera debería concentrar más del 85 % del capital; "
        f"ahora {cap_cartera:,.0f} vs {cap_nueva:,.0f}")


def test_salud_tracking_sobre_formularios(model):
    """El denominador correcto son los leads de formulario, no todo el CRM."""
    forms = [p for p in model["people"] if p["entry_kind"] == "form"]
    assert len(forms) > 100, "se esperan cientos de leads de formulario"
    con_origen = [p for p in forms if p["channel"] in ("meta", "otro")]
    ratio = len(con_origen) / len(forms)
    assert ratio > 0.85, (
        f"la atribución de los formularios debería superar el 85 %; ahora {ratio:.1%}")


def test_citas_excluyen_borradas(model):
    appts = model["appointments"]
    assert appts, "sin citas en la caché"
    assert all(a["event_id"] for a in appts)
    # los estados posibles son minúsculas en la API, no "Showed"/"No Show"
    assert set(a["status"] for a in appts) <= {
        "confirmed", "showed", "noshow", "cancelled", "invalid", "unconfirmed", ""}


def test_capital_won_solo_cuenta_ventas_ganadas(model):
    for p in model["people"]:
        assert p["capital_won"] == pytest.approx(
            sum(s["amount"] for s in p["sales"]), abs=0.01)
