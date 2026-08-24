"""Composición de la página. Sin JavaScript, sin peticiones de red."""

from pathlib import Path

from . import sections

CSS_PATH = Path(__file__).parent / "style.css"


def render(rep: dict) -> str:
    css = CSS_PATH.read_text(encoding="utf-8")
    body = "".join([
        sections.header(rep),
        sections.portada(rep),
        sections.embudo(rep),
        sections.capital(rep),
        sections.adsets(rep),
        sections.pipeline(rep),
        sections.gestores(rep),
        sections.tendencia(rep),
        sections.alertas(rep),
        sections.footer(rep),
    ])
    return (f'<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>Reental · Meta × CRM</title><style>{css}</style></head>'
            f'<body><main>{body}</main></body></html>')
