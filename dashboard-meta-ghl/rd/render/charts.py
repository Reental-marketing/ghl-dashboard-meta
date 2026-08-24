"""Gráficos SVG embebidos: sin JavaScript, sin red, tooltips nativos con <title>."""

from .fmt import esc, fnum

W, H, PAD_L, PAD_B, PAD_T = 520, 180, 52, 26, 12


def line_chart(points, color, fmt=lambda v: fnum(v, 0), color2=None, points2=None,
               label1="", label2=""):
    """Una o dos series sobre el mismo eje. Nunca dos escalas: sería un dual-axis."""
    series = [(points, color, label1)]
    if points2:
        series.append((points2, color2 or color, label2))
    vals = [v for pts, _, _ in series for _, v in pts if v is not None]
    if not vals:
        return "<p class='muted'>Sin datos.</p>"
    vmax = max(vals) or 1
    n = max(len(points), 1)
    iw, ih = W - PAD_L - 12, H - PAD_T - PAD_B
    step = iw / max(n - 1, 1)

    def x(i):
        return PAD_L + i * step

    def y(v):
        return PAD_T + ih * (1 - v / vmax)

    p = [f'<svg viewBox="0 0 {W} {H}" role="img" '
         f'style="width:100%;max-width:{W}px;height:auto">']
    for frac in (0, .5, 1):
        gy = PAD_T + ih * (1 - frac)
        p.append(f'<line x1="{PAD_L}" y1="{gy:.1f}" x2="{W-12}" y2="{gy:.1f}" '
                 f'stroke="var(--grid)" stroke-width="1"/>')
        p.append(f'<text x="{PAD_L-7}" y="{gy+4:.1f}" text-anchor="end" font-size="10" '
                 f'fill="var(--muted)">{esc(fmt(vmax*frac))}</text>')
    for pts, col, lab in series:
        seg = []
        for i, (_, v) in enumerate(pts):
            if v is None:
                continue
            seg.append(f"{x(i):.1f},{y(v):.1f}")
        if seg:
            p.append(f'<polyline points="{" ".join(seg)}" fill="none" stroke="{col}" '
                     f'stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>')
        for i, (labx, v) in enumerate(pts):
            if v is not None:
                p.append(f'<circle cx="{x(i):.1f}" cy="{y(v):.1f}" r="3.5" fill="{col}" '
                         f'stroke="var(--surface)" stroke-width="1.5">'
                         f'<title>{esc(labx)} · {esc(lab)}: {esc(fmt(v))}</title></circle>')
    lab_step = max(1, n // 6)
    for i, (labx, _) in enumerate(points):
        if i % lab_step == 0 or i == n - 1:
            p.append(f'<text x="{x(i):.1f}" y="{H-8}" text-anchor="middle" font-size="10" '
                     f'fill="var(--muted)">{esc(labx)}</text>')
    p.append(f'<line x1="{PAD_L}" y1="{PAD_T+ih}" x2="{W-12}" y2="{PAD_T+ih}" '
             f'stroke="var(--axis)" stroke-width="1"/></svg>')
    return "".join(p)


def legend(items) -> str:
    return ('<div style="display:flex;gap:14px;font-size:11.5px;color:var(--muted);'
            'margin-top:6px">' + "".join(
                f'<span><span style="display:inline-block;width:9px;height:9px;'
                f'border-radius:2px;background:{c};margin-right:5px"></span>{esc(l)}</span>'
                for l, c in items) + "</div>")
