"""Formateo en es-ES. Portado de dashboard.py sin cambios."""

import html as html_mod


def fnum(x, dec=2):
    if x is None:
        return "—"
    return f"{x:,.{dec}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def feur(x, dec=0):
    return "—" if x is None else fnum(x, dec) + " €"


def fpct(x, dec=1):
    return "—" if x is None else fnum(x * 100, dec) + " %"


def esc(s):
    return html_mod.escape(str(s if s is not None else "—"))


def div(a, b):
    if a is None or not b:
        return None
    return a / b


def metric(node: dict, dec: int | None = None) -> str:
    """Presenta un nodo de métrica según su kind, respetando la supresión.

    Nunca inventa: si la ratio está suprimida por muestra insuficiente, lo dice en vez de
    imprimir un 0,0 % que se leería como un dato real.
    """
    if node is None:
        return "—"
    kind = node.get("kind", "count")
    v = node.get("value")
    if node.get("suppressed"):
        return f'<span class="supp">n={node.get("n", 0)} · muestra insuficiente</span>'
    if v is None:
        return "—"
    if kind == "money":
        return feur(v, 0 if dec is None else dec)
    if kind == "cost":
        return feur(v, 2 if dec is None else dec)
    if kind == "ratio":
        return fpct(v, 1 if dec is None else dec)
    if kind == "per_euro":
        return fnum(v, 2) + " €/€"
    return fnum(v, 0 if dec is None else dec)


def delta_html(d: dict | None, *, lower_is_better: bool = False) -> str:
    """Flecha de variación. Sin delta publicable, no se pinta nada."""
    if not d or d.get("pct") is None:
        return ""
    pct = d["pct"]
    if abs(pct) < 0.005:
        return '<span class="delta flat">= igual</span>'
    up = pct > 0
    good = (not up) if lower_is_better else up
    cls = "up" if good else "down"
    arrow = "▲" if up else "▼"
    return f'<span class="delta {cls}">{arrow} {fpct(abs(pct), 0)}</span>'
