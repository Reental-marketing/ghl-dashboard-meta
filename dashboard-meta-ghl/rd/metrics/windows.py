"""Ventanas temporales.

Aritmética de calendario real. La versión anterior calculaba "N meses" como
`timedelta(days=31*N)`, que daba 7 meses o 6 según el mes en que se ejecutara y arrastraba
la clave de caché con ella.
"""

from datetime import datetime, timedelta, timezone


def _utc(d: datetime) -> datetime:
    return d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d


def make_windows(dt_from: datetime, dt_to: datetime, history_days: int = 365,
                 trend_weeks: int = 12) -> dict:
    """Ventana actual, la anterior de idéntica duración, y la ventana de extracción.

    La ventana anterior nunca se solapa con la actual: termina un segundo antes.
    """
    dt_from, dt_to = _utc(dt_from), _utc(dt_to)
    span = dt_to - dt_from
    prev_to = dt_from - timedelta(seconds=1)
    prev_from = prev_to - span
    return {
        "from": dt_from,
        "to": dt_to,
        "prev_from": prev_from,
        "prev_to": prev_to,
        "history_from": dt_from - timedelta(days=history_days),
        "trend_from": dt_to - timedelta(weeks=trend_weeks),
        "days": span.days + 1,
    }


def in_window(iso: str | None, w_from: datetime, w_to: datetime) -> bool:
    if not iso:
        return False
    try:
        d = datetime.fromisoformat(iso)
    except ValueError:
        return False
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return w_from <= d <= w_to


def iso_window(w: dict) -> dict:
    return {
        "from": w["from"].isoformat(),
        "to": w["to"].isoformat(),
        "prev_from": w["prev_from"].isoformat(),
        "prev_to": w["prev_to"].isoformat(),
        "days": w["days"],
    }
