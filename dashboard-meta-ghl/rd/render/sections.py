"""Una función por sección. Cada una recibe el report y devuelve HTML."""

from datetime import datetime

from .charts import legend, line_chart
from .fmt import delta_html, esc, feur, fnum, fpct, metric

# Métricas donde bajar es bueno: la flecha verde apunta hacia abajo.
LOWER_IS_BETTER = {"coste_por_lead_meta", "coste_por_cita_agendada"}

TILES_META = [
    ("inversion_meta", "Invertido en Meta"),
    ("leads_meta", "Leads de Meta"),
    ("coste_por_lead_meta", "Coste por lead"),
    ("citas_agendadas_meta", "Citas agendadas"),
    ("citas_asistidas_meta", "Citas asistidas"),
    ("coste_por_cita_agendada", "Coste por cita"),
    ("capital_meta", "Capital captado vía Meta"),
]
TILES_TOTAL = [
    ("leads_totales", "Leads totales"),
    ("inversores_nuevos", "Inversores nuevos"),
    ("capital_nuevo", "Capital de captación nueva"),
]


def _fecha(iso: str) -> str:
    try:
        return datetime.fromisoformat(iso).strftime("%d/%m/%Y")
    except (ValueError, TypeError):
        return "—"


def header(rep: dict) -> str:
    w = rep["window"]
    gen = _fecha(rep["generated_at"])
    hora = rep["generated_at"][11:16]
    return (f'<h1>Reental · Meta Ads × CRM</h1>'
            f'<p class="sub">{_fecha(w["from"])} → {_fecha(w["to"])} '
            f'({w["days"]} días) · comparado con {_fecha(w["prev_from"])} → '
            f'{_fecha(w["prev_to"])} · generado el {gen} a las {hora}</p>')


def _tile(rep: dict, key: str, label: str) -> str:
    node = rep["headline"].get(key)
    d = rep["deltas"].get(key)
    return (f'<div class="tile"><div class="v">{metric(node)}</div>'
            f'<div class="l">{esc(label)}</div>'
            f'{delta_html(d, lower_is_better=key in LOWER_IS_BETTER)}</div>')


def portada(rep: dict) -> str:
    h = rep["headline"]
    meta_tiles = "".join(_tile(rep, k, l) for k, l in TILES_META)
    total_tiles = "".join(_tile(rep, k, l) for k, l in TILES_TOTAL)
    pct = h["pct_meta_sobre_nuevo"]
    pct_txt = metric(pct) if not pct["suppressed"] else "—"
    return (
        '<div class="rowlabel">Meta — lo que controlas con presupuesto</div>'
        f'<div class="tiles">{meta_tiles}</div>'
        '<div class="rowlabel">Negocio total — todos los orígenes</div>'
        f'<div class="tiles">{total_tiles}'
        f'<div class="tile"><div class="v">{pct_txt}</div>'
        f'<div class="l">Del capital nuevo lo aporta Meta</div></div></div>')


def embudo(rep: dict) -> str:
    f = rep["funnel"]
    steps = f["steps"]
    base = max((s["n"] for s in steps), default=0) or 1
    rates = [None, f["tasa_lead_cita"], None, f["tasa_cita_inversion"]]
    out = ['<h2>Embudo de Meta</h2>'
           '<p class="sub">Cuenta <b>personas</b> de la cohorte captada en el periodo, '
           'no citas: quien agendó dos reuniones aparece una vez. Por eso los números no '
           'coinciden con las burbujas de arriba, que cuentan citas.</p>'
           '<div class="funnel">']
    for i, s in enumerate(steps):
        pct_w = max(s["n"] / base * 100, 0.6)
        out.append(f'<div class="fstep"><div class="lab">{esc(s["label"])}</div>'
                   f'<div class="fbar" style="width:{pct_w:.1f}%"></div>'
                   f'<div class="n">{fnum(s["n"], 0)}</div></div>')
        if i + 1 < len(steps) and rates[i + 1]:
            r = rates[i + 1]
            out.append(f'<div class="frate">↳ {metric(r)} '
                       f'{"" if r["suppressed"] else f"pasa al siguiente paso"}</div>')
    ta = f["tasa_asistencia"]
    out.append(f'<div class="frate" style="margin-top:12px">Tasa de asistencia a las '
               f'citas ya celebradas: <b>{metric(ta)}</b> '
               f'<abbr title="Solo cuenta citas pasadas cuyo resultado se marcó como '
               f'asistida o no presentado">ⓘ</abbr></div>')
    out.append("</div>")
    return "".join(out)


def capital(rep: dict) -> str:
    h = rep["headline"]
    cpe = rep["capital_por_euro"]
    return (
        '<h2>Capital captado</h2><div class="split">'
        '<div class="card"><h3>Captación nueva — atribuible a marketing</h3>'
        f'<div class="big">{metric(h["capital_nuevo"])}</div>'
        f'<div class="row"><span>Inversores nuevos</span>'
        f'<b>{metric(h["inversores_nuevos"])}</b></div>'
        f'<div class="row"><span>De ellos, vía Meta</span>'
        f'<b>{metric(h["capital_meta"])}</b></div>'
        f'<div class="row"><span>Capital por euro invertido en Meta</span>'
        f'<b>{metric(cpe)}</b></div>'
        '<p>Personas que entraron como lead nuevo después de la migración del CRM. '
        'Es lo único cuyo origen se puede atribuir a un canal.</p></div>'
        '<div class="sep"></div>'
        '<div class="card"><h3>Cartera preexistente — trabajada por el equipo</h3>'
        f'<div class="big">{metric(h["capital_cartera"])}</div>'
        f'<div class="row"><span>Inversores</span>'
        f'<b>{metric(h["inversores_cartera"])}</b></div>'
        '<p>Cartera cargada en el CRM en abril de 2026 (altas manuales e importación '
        'CSV). No tiene origen registrable, así que no se puede atribuir a ningún canal '
        'ni dividir por el gasto publicitario. Se muestra aparte a propósito: sumarla '
        'a la izquierda daría un rendimiento de marketing falso.</p></div></div>')


def adsets(rep: dict) -> str:
    a = rep["adsets"]
    cols = ["Adset", "Campaña", "Gasto", "Leads", "Citas", "Asistidas", "Inversores",
            "Capital", "€/lead", "€/cita"]
    out = ['<h2>Adsets</h2>'
           '<p class="sub">Ordenados por gasto. Cada ratio indica su tamaño de muestra; '
           'las que no llegan al mínimo no se publican.</p>'
           '<div class="tablewrap"><table><thead><tr>'
           + "".join(f"<th>{c}</th>" for c in cols) + "</tr></thead><tbody>"]
    for r in a["rows"]:
        out.append("<tr>" + "".join(f"<td>{c}</td>" for c in [
            esc(r["adset_name"]), esc(r["campaign_name"]), feur(r["spend"], 0),
            fnum(r["leads"], 0), fnum(r["citas"], 0), fnum(r["asistidas"], 0),
            fnum(r["inversores"], 0), feur(r["capital"], 0),
            metric(r["coste_lead"]), metric(r["coste_cita"])]) + "</tr>")
    out.append("</tbody></table></div>")
    sm = a["sin_muestra"]
    if sm["n_adsets"]:
        rows = "".join(
            f'<tr><td>{esc(r["adset_name"])}</td><td>{esc(r["campaign_name"])}</td>'
            f'<td>{feur(r["spend"], 0)}</td><td>{fnum(r["leads"], 0)}</td>'
            f'<td>{fnum(r["citas"], 0)}</td></tr>' for r in sm["rows"])
        out.append(
            f'<details><summary>{sm["n_adsets"]} adsets sin muestra suficiente '
            f'({feur(sm["spend"], 0)} de gasto) — no se rankean</summary>'
            '<div class="tablewrap"><table><thead><tr><th>Adset</th><th>Campaña</th>'
            '<th>Gasto</th><th>Leads</th><th>Citas</th></tr></thead><tbody>'
            + rows + "</tbody></table></div></details>")
    return "".join(out)


def pipeline(rep: dict) -> str:
    """Estado actual del pipeline y dónde se acumula el capital parado."""
    p = rep.get("pipeline")
    if not p or not p["stages"]:
        return ""
    peor = max(p["stages"], key=lambda s: s["capital_estancado"], default=None)
    out = [
        '<h2>Pipeline — dónde están los leads ahora</h2>',
        '<p class="sub">Foto de las oportunidades <b>abiertas</b> a día de hoy y cuánto '
        'llevan sin moverse de etapa. No son tasas de conversión: GHL no guarda el '
        'historial de etapas, así que no se puede saber por dónde pasó cada lead. Lo que '
        'sí es un hecho es dónde está parado y desde cuándo.</p>',
        '<div class="tablewrap"><table><thead><tr><th>Etapa</th><th>Abiertas</th>'
        '<th>Capital potencial</th><th>Días en etapa (mediana)</th>'
        f'<th>Parados +{p["stuck_days"]}d</th><th>Capital parado</th>'
        '<th>De Meta</th></tr></thead><tbody>']
    for s in p["stages"]:
        alarma = ' style="color:var(--bad);font-weight:600"' if (
            s["pct_estancado"] or 0) > 0.5 else ""
        out.append("<tr>" + "".join(f"<td>{c}</td>" for c in [
            esc(s["stage"]), fnum(s["n"], 0), feur(s["capital_potencial"], 0),
            f'{fnum(s["dias_mediana"], 0)} d' if s["dias_mediana"] is not None else "—",
            f'<span{alarma}>{fnum(s["estancados"], 0)}</span>',
            feur(s["capital_estancado"], 0), fnum(s["de_meta"], 0)]) + "</tr>")
    out.append(
        f'<tr class="total"><td><b>TOTAL</b></td><td>{fnum(p["total_abiertas"], 0)}</td>'
        f'<td>{feur(p["capital_potencial"], 0)}</td><td>—</td>'
        f'<td>{fnum(p["estancadas"], 0)}</td>'
        f'<td>{feur(p["capital_estancado"], 0)}</td><td>—</td></tr>'
        "</tbody></table></div>")
    if peor and peor["capital_estancado"]:
        out.append(f'<p class="sub">La mayor bolsa de capital parado está en '
                   f'<b>{esc(peor["stage"])}</b>: {fnum(peor["estancados"], 0)} '
                   f'oportunidades sin moverse en más de {p["stuck_days"]} días, '
                   f'{feur(peor["capital_estancado"], 0)} de valor potencial.</p>')
    return "".join(out)


def gestores(rep: dict) -> str:
    """Reuniones por gestor. Cuenta personas, no citas."""
    rows = rep.get("gestores") or []
    rows = [r for r in rows if r["citas"]]
    if not rows:
        return ""
    out = ['<h2>Equipo comercial</h2>',
           '<p class="sub">Citas del periodo por gestor. Cuenta <b>personas</b>: quien '
           'agendó dos veces se cuenta una. Solo cuenta como cierre la venta posterior a '
           'la reunión. Las tasas con muestra corta no se publican.</p>',
           '<div class="tablewrap"><table><thead><tr><th>Gestor</th><th>Citas</th>'
           '<th>Personas</th><th>Asistieron</th><th>No Show</th><th>Asistencia</th>'
           '<th>Cerraron</th><th>Cierre</th><th>Capital</th></tr></thead><tbody>']
    for r in rows:
        out.append("<tr>" + "".join(f"<td>{c}</td>" for c in [
            esc(r["gestor"]), fnum(r["citas"], 0), fnum(r["personas"], 0),
            fnum(r["asistieron"], 0), fnum(r["noshow"], 0),
            metric(r["tasa_asistencia"]), fnum(r["cerraron"], 0),
            metric(r["tasa_cierre"]), feur(r["capital"], 0)]) + "</tr>")
    out.append("</tbody></table></div>")
    return "".join(out)


def tendencia(rep: dict) -> str:
    t = rep["trend"]
    if not t:
        return ""
    spend = [(r["label"], r["spend"]) for r in t]
    cpl = [(r["label"], r["coste_lead"]) for r in t]
    citas = [(r["label"], r["citas"]) for r in t]
    asis = [(r["label"], r["asistidas"]) for r in t]
    return (
        '<h2>Tendencia — 12 semanas</h2><div class="charts">'
        '<div class="chart"><h3>Gasto y coste por lead</h3>'
        + line_chart(spend, "var(--s1)", lambda v: feur(v, 0),
                     color2="var(--s2)", points2=cpl, label1="Gasto", label2="€/lead")
        + legend([("Gasto semanal", "var(--s1)"), ("Coste por lead", "var(--s2)")])
        + '</div><div class="chart"><h3>Citas agendadas y asistidas</h3>'
        + line_chart(citas, "var(--s3)", lambda v: fnum(v, 0),
                     color2="var(--s4)", points2=asis,
                     label1="Agendadas", label2="Asistidas")
        + legend([("Agendadas", "var(--s3)"), ("Asistidas", "var(--s4)")])
        + "</div></div>")


def alertas(rep: dict) -> str:
    q = rep["quality"]
    out = ['<h2>Alertas operativas</h2>']
    if not q["alerts"]:
        out.append('<p class="sub">Sin incidencias detectadas en el periodo.</p>')
    for a in q["alerts"]:
        out.append(f'<div class="alert {esc(a["severity"])}"><b>{esc(a["title"])}</b>'
                   f'<p>{esc(a["detail"])}</p></div>')
    out.append(
        '<details><summary>Salud del dato</summary><div class="card">'
        f'<div class="row"><span>Leads de formulario con origen identificado</span>'
        f'<b>{metric(q["salud_tracking"])}</b></div>'
        f'<div class="row"><span>Citas en calendarios con píxel de Meta</span>'
        f'<b>{metric(q["cobertura_pixel"])}</b></div>'
        f'<div class="row"><span>Citas pasadas sin resultado marcado</span>'
        f'<b>{metric(q["citas_sin_marcar"])}</b></div>'
        f'<div class="row"><span>Citas creadas a mano (sin píxel)</span>'
        f'<b>{fnum(q["citas_manuales"], 0)}</b></div>'
        f'<p>Meta reporta {fnum(q["schedule_meta"], 0)} reservas en el periodo y el CRM '
        f'tiene {fnum(q["citas_ghl"], 0)} citas. La diferencia es esperable: Meta imputa '
        f'a la fecha del clic y no ve los calendarios sin píxel. Sirve para optimizar '
        f'pujas, no para contar citas.</p></div></details>')
    return "".join(out)


def footer(rep: dict) -> str:
    t = rep["totales"]
    return (f'<footer>Base del cálculo: {fnum(t["personas"], 0)} personas, '
            f'{fnum(t["opportunities"], 0)} oportunidades y {fnum(t["citas"], 0)} citas. '
            f'Fuente de gasto: Meta Marketing API. Fuente de leads, citas y ventas: '
            f'GoHighLevel. Página estática sin llamadas de red.</footer>')
