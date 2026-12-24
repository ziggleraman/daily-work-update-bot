"""Dependency-free SVG charts for the web dashboard.

* Pure Python, rendered on the server: no JavaScript, so the strict Content-Security-Policy stays intact.
* Colours come from CSS classes (c-*, st-*, line-*), which read the page's CSS variables: charts follow the
  light/dark switch automatically.
* Every label is XML-escaped; every chart has a <title>/aria-label and hover tooltips (<title> on each mark).
"""
from __future__ import annotations

import math
from datetime import date
from xml.sax.saxutils import escape

W, H = 640, 230
ML, MR, MT, MB = 46, 14, 14, 32


def _e(text) -> str:
    return escape(str(text), {'"': "&quot;"})


def _svg(inner: str, title: str, w: int = W, h: int = H) -> str:
    return (f'<svg class="chart" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" role="img" '
            f'aria-label="{_e(title)}"><title>{_e(title)}</title>{inner}</svg>')


def empty_chart(title: str, message: str = "No data for this period", h: int = H) -> str:
    return _svg(f'<text class="empty-msg" x="{W / 2}" y="{h / 2}" text-anchor="middle">{_e(message)}</text>', title, W, h)


def _fmt(v: float) -> str:
    if abs(v) >= 1000:
        return f"{v / 1000:.1f}k"
    return f"{v:.0f}" if abs(v - round(v)) < 0.05 else f"{v:.1f}"


def _nice_max(v: float) -> float:
    """Round the top of an axis up to 1, 2, 5 x 10^n so tick labels are clean."""
    if v <= 0:
        return 1
    exp = 10 ** math.floor(math.log10(v))
    for m in (1, 2, 5, 10):
        if v <= m * exp:
            return m * exp
    return 10 * exp


def _short(label, n: int = 18) -> str:
    s = str(label)
    return s if len(s) <= n else s[: n - 1] + "…"


def _axes(y_max: float, suffix: str, ticks: int = 4) -> str:
    out = []
    for i in range(ticks + 1):
        v = y_max * i / ticks
        y = H - MB - (H - MT - MB) * i / ticks
        out.append(f'<line class="grid" x1="{ML}" x2="{W - MR}" y1="{y:.1f}" y2="{y:.1f}"/>'
                   f'<text x="{ML - 6}" y="{y + 4:.1f}" text-anchor="end">{_fmt(v)}{_e(suffix)}</text>')
    return "".join(out)


def _x_labels(labels: list[str], xs: list[float], max_labels: int = 8) -> str:
    step = max(1, math.ceil(len(labels) / max_labels))
    return "".join(f'<text x="{x:.1f}" y="{H - MB + 16}" text-anchor="middle">{_e(l)}</text>'
                   for i, (l, x) in enumerate(zip(labels, xs)) if i % step == 0)


def _label(d) -> str:
    return d.strftime("%d %b") if isinstance(d, date) else str(d)


# ---------------------------------------------------------------- line chart
def line_chart(points: list[tuple], title: str, y_max: float | None = None, suffix: str = "") -> str:
    """points = [(label_or_date, value_or_None)]. ``None`` leaves a gap (e.g. no employees expected)."""
    vals = [v for _, v in points if v is not None]
    if not points or not vals:
        return empty_chart(title)
    top = y_max if y_max is not None else _nice_max(max(vals))
    n = len(points)
    xs = [ML + (W - ML - MR) * (i / (n - 1) if n > 1 else 0.5) for i in range(n)]
    ys = [None if v is None else H - MB - (H - MT - MB) * min(v, top) / top for _, v in points]
    paths, run = [], []
    for x, y in zip(xs, ys):
        if y is None:
            if run:
                paths.append(run)
            run = []
        else:
            run.append((x, y))
    if run:
        paths.append(run)
    lines = "".join(f'<polyline class="line-primary" points="{" ".join(f"{x:.1f},{y:.1f}" for x, y in seg)}"/>'
                    for seg in paths if len(seg) > 1)
    dots = "".join(f'<circle class="c-primary" cx="{x:.1f}" cy="{y:.1f}" r="3.5"><title>{_e(_label(l))}: {_fmt(v)}{_e(suffix)}</title></circle>'
                   for (l, v), x, y in zip(points, xs, ys) if y is not None)
    return _svg(_axes(top, suffix) + lines + dots + _x_labels([_label(l) for l, _ in points], xs), title)


# ---------------------------------------------------------------- vertical bars
def bar_chart(points: list[tuple], title: str, suffix: str = "", css: str = "c-primary") -> str:
    if not points:
        return empty_chart(title)
    peak = max((v for _, v in points), default=0)
    if all(float(v).is_integer() for _, v in points):              # counts: whole-number ticks only (0, 1, 2 ...)
        peak = max(1, math.ceil(peak))
        ticks = peak if peak <= 4 else 4
        top = peak if peak <= 4 else math.ceil(peak / 4) * 4
    else:
        top, ticks = _nice_max(peak or 1), 4
    n = len(points)
    slot = (W - ML - MR) / n
    bw = min(46, slot * 0.62)
    xs = [ML + slot * (i + 0.5) for i in range(n)]
    bars = []
    for (l, v), x in zip(points, xs):
        h = (H - MT - MB) * v / top
        bars.append(f'<rect class="{css}" x="{x - bw / 2:.1f}" y="{H - MB - h:.1f}" width="{bw:.1f}" height="{max(h, 0):.1f}" rx="2">'
                    f'<title>{_e(_label(l))}: {_fmt(v)}{_e(suffix)}</title></rect>')
        if v and slot >= 30:
            bars.append(f'<text class="val" x="{x:.1f}" y="{H - MB - h - 4:.1f}" text-anchor="middle">{_fmt(v)}</text>')
    return _svg(_axes(top, suffix, ticks) + "".join(bars) + _x_labels([_label(l) for l, _ in points], xs), title)


# ---------------------------------------------------------------- horizontal bars
def hbar_chart(rows: list[tuple], title: str, suffix: str = "", max_value: float | None = None, css: str = "c-primary") -> str:
    """rows = [(label, value)] -> one bar per row, labels on the left."""
    if not rows:
        return empty_chart(title)
    top = max_value if max_value else _nice_max(max((v for _, v in rows), default=0) or 1)
    row_h, left, right = 28, 150, 56
    h = row_h * len(rows) + 14
    out = []
    for i, (label, v) in enumerate(rows):
        y = 8 + i * row_h
        width = (W - left - right) * min(v, top) / top
        out.append(f'<text x="{left - 8}" y="{y + 15}" text-anchor="end">{_e(_short(label, 24))}</text>'
                   f'<rect class="track" x="{left}" y="{y + 3}" width="{W - left - right}" height="14" rx="3"/>'
                   f'<rect class="{css}" x="{left}" y="{y + 3}" width="{max(width, 0):.1f}" height="14" rx="3">'
                   f'<title>{_e(label)}: {_fmt(v)}{_e(suffix)}</title></rect>'
                   f'<text class="val" x="{W - right + 8}" y="{y + 15}">{_fmt(v)}{_e(suffix)}</text>')
    return _svg("".join(out), title, W, h)


# ---------------------------------------------------------------- donut
def _sector(cx: float, cy: float, r_in: float, r_out: float, a0: float, a1: float) -> str:
    """Annular sector from angle a0 to a1 (degrees, clockwise from 12 o'clock) as an exact SVG path."""
    def pt(r, a):
        rad = math.radians(a)
        return cx + r * math.sin(rad), cy - r * math.cos(rad)
    large = 1 if a1 - a0 > 180 else 0
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = pt(r_out, a0), pt(r_out, a1), pt(r_in, a1), pt(r_in, a0)
    return (f"M{x0:.2f},{y0:.2f} A{r_out},{r_out} 0 {large} 1 {x1:.2f},{y1:.2f} "
            f"L{x2:.2f},{y2:.2f} A{r_in},{r_in} 0 {large} 0 {x3:.2f},{y3:.2f} Z")


def donut(parts: list[tuple], title: str) -> str:
    """parts = [(label, value, css_suffix)] e.g. ('In progress', 5, 'info') -> class c-info."""
    total = sum(v for _, v, _ in parts)
    w, h, cx, cy, r_in, r_out = 340, 170, 85, 85, 44, 68
    track = f'<path class="track" d="{_sector(cx, cy, r_in, r_out, 0, 180)} {_sector(cx, cy, r_in, r_out, 180, 360)}"/>'
    if total <= 0:
        return _svg(track + f'<text x="{cx}" y="{cy + 4}" text-anchor="middle">No data</text>', title, w, h)
    segs, angle = [], 0.0
    for label, v, css in parts:
        if v <= 0:
            continue
        sweep = 360 * v / total
        d = _sector(cx, cy, r_in, r_out, angle, angle + min(sweep, 359.99))     # the large-arc flag handles > 180 degrees
        segs.append(f'<path class="c-{css} seg" data-share="{v / total:.4f}" d="{d}"><title>{_e(label)}: {v}</title></path>')
        angle += sweep
    legend = "".join(f'<rect class="c-{css}" x="185" y="{30 + i * 26}" width="12" height="12" rx="2"/>'
                     f'<text x="205" y="{41 + i * 26}">{_e(label)}: <tspan class="val">{v}</tspan></text>'
                     for i, (label, v, css) in enumerate(parts))
    center = (f'<text class="big" x="{cx}" y="{cy + 2}" text-anchor="middle">{total}</text>'
              f'<text x="{cx}" y="{cy + 18}" text-anchor="middle">total</text>')
    return _svg(track + "".join(segs) + center + legend, title, w, h)


# ---------------------------------------------------------------- sparkline
def sparkline(values: list, title: str, w: int = 140, h: int = 34) -> str:
    vals = [v for v in values if v is not None]
    if len(vals) < 2:
        return _svg("", title, w, h)
    lo, hi = min(vals), max(vals)
    span = (hi - lo) or 1
    pts = [(2 + (w - 4) * i / (len(values) - 1), h - 4 - (h - 8) * (v - lo) / span)
           for i, v in enumerate(values) if v is not None]
    return _svg(f'<polyline class="line-primary" points="{" ".join(f"{x:.1f},{y:.1f}" for x, y in pts)}"/>', title, w, h)
