"""Construcción de ratios con supresión por muestra mínima.

TODA ratio del dashboard pasa por rate(). El render nunca recibe un float suelto: recibe
{"value", "n", "suppressed", ...} y decide cómo presentarlo. Así es estructuralmente
imposible que la guarda de muestra se aplique en una sección y se olvide en otra, que es
lo que pasaba antes (existía en 1 de 7 secciones).

Los conteos absolutos y el gasto NUNCA se suprimen: son hechos. Lo que se suprime es
siempre una división.
"""

from ..config import MIN_N


def rate(numerator, denominator, *, min_n: int = MIN_N, kind: str = "ratio",
         pop_num: str = "", pop_den: str = "", require_num: bool = False) -> dict:
    """Una ratio con su tamaño de muestra y su linaje de poblaciones.

    kind: "ratio" (0-1, se pinta como %), "cost" (€ por unidad), "per_euro" (€/€).
    pop_num / pop_den documentan la población de cada lado; validate_report() los usa
    para comprobar que el numerador es subconjunto del denominador.

    require_num: para costes, un numerador de 0 significa "no hay dato de gasto", no
    "cuesta cero". Publicar "0,00 € por lead" sería peor que no publicar nada.
    """
    n = int(denominator or 0)
    ok = n >= min_n and n > 0
    if require_num and not numerator:
        ok = False
    value = (numerator / denominator) if (denominator and numerator is not None) else None
    return {
        "value": value if ok else None,
        "raw_value": value,
        "numerator": numerator,
        "denominator": denominator,
        "n": n,
        "min_n": min_n,
        "suppressed": not ok,
        "kind": kind,
        "pop_num": pop_num,
        "pop_den": pop_den,
    }


def count(value: int | float, label: str = "") -> dict:
    """Un conteo absoluto: nunca se suprime."""
    return {"value": value, "suppressed": False, "kind": "count", "label": label}


def money(value: float, label: str = "") -> dict:
    return {"value": round(value or 0, 2), "suppressed": False, "kind": "money",
            "label": label}


MIN_DELTA_BASE = 5


def delta(curr: dict, prev: dict) -> dict | None:
    """Variación relativa frente al periodo anterior.

    No se publica si alguno de los dos periodos está suprimido, si la base anterior es
    cero, o si la base anterior es tan pequeña que el porcentaje sería ruido: pasar de
    1 cita a 25 no es "+2.400 %", es no tener con qué comparar.
    """
    if curr is None or prev is None:
        return None
    if curr.get("suppressed") or prev.get("suppressed"):
        return None
    a, b = curr.get("value"), prev.get("value")
    if a is None or b is None or not b:
        return None
    if prev.get("kind") in ("count", "money") and abs(b) < MIN_DELTA_BASE:
        return None
    return {"pct": (a - b) / abs(b), "abs": a - b, "prev": b}
