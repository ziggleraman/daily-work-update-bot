"""Matplotlib charts for the PDF report (print-friendly, light palette)."""
from __future__ import annotations

import io

import matplotlib.dates as mdates
from matplotlib.figure import Figure

from .analytics import Report

PETROL, DEEP, ORANGE, BLUE, GREEN, RED, GREY = "#009999", "#000028", "#FF9000", "#1E5AA8", "#00A878", "#D72300", "#8A97A3"
STATUS_COLORS = {"todo": GREY, "in_progress": BLUE, "blocked": RED, "done": GREEN}
STATUS_LABELS = {"todo": "To do", "in_progress": "In progress", "blocked": "Blocked", "done": "Done"}
FULL, HALF = (7.2, 2.5), (3.55, 2.5)


def _fig(size, title):
    fig = Figure(figsize=size, dpi=100, facecolor="white")
    fig.set_layout_engine("constrained")
    ax = fig.subplots()
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color("#D3DCE1")
    ax.tick_params(colors="#5B6B7C", labelsize=7, length=2)
    ax.grid(axis="y", color="#E3E9EC", linewidth=0.7)
    ax.set_axisbelow(True)
    ax.set_title(title, loc="left", fontsize=9, fontweight="bold", color=DEEP, pad=6)
    return fig, ax


def _empty(size, title):
    fig, ax = _fig(size, title)
    ax.text(0.5, 0.5, "No data for this period", ha="center", va="center", color="#5B6B7C", transform=ax.transAxes)
    ax.set_xticks([]); ax.set_yticks([])
    return fig


def _dates(ax):
    loc = mdates.AutoDateLocator(minticks=3, maxticks=7)
    ax.xaxis.set_major_locator(loc)
    ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(loc))


def submissions(r: Report, size=FULL):
    pts = [(p.day, p.rate) for p in r.series if p.rate is not None]
    if not pts:
        return _empty(size, "Daily update submission rate")
    fig, ax = _fig(size, "Daily update submission rate (%)")
    ax.plot([d for d, _ in pts], [v for _, v in pts], color=PETROL, linewidth=1.8, marker="o", markersize=3)
    ax.set_ylim(0, 105)
    _dates(ax)
    return fig


def completions(r: Report, size=HALF):
    if not any(c for _, c in r.completions):
        return _empty(size, "Tasks completed per day")
    fig, ax = _fig(size, "Tasks completed per day")
    ax.bar([d for d, _ in r.completions], [c for _, c in r.completions], color=PETROL, width=0.7)
    ax.yaxis.get_major_locator().set_params(integer=True)
    _dates(ax)
    return fig


def status(r: Report, size=HALF):
    total = sum(r.status_counts.values())
    if not total:
        return _empty(size, "Assignments by status")
    fig, ax = _fig(size, "Assignments by status")
    ax.grid(False)
    keys = [k for k in r.status_counts if r.status_counts[k]]
    wedges, _ = ax.pie([r.status_counts[k] for k in keys], colors=[STATUS_COLORS[k] for k in keys],
                       wedgeprops=dict(width=0.38, edgecolor="white"), startangle=90, counterclock=False)
    ax.legend(wedges, [f"{STATUS_LABELS[k]}: {r.status_counts[k]}" for k in keys], loc="center left",
              bbox_to_anchor=(1.0, 0.5), frameon=False, fontsize=7)
    ax.text(0, 0, str(total), ha="center", va="center", fontsize=13, fontweight="bold", color=DEEP)
    return fig


def workload(r: Report, size=FULL):
    rows = [a for a in r.activity if a.open_tasks]
    if not rows:
        return _empty(size, "Open tasks per person")
    rows = sorted(rows, key=lambda a: a.open_tasks)[-10:]
    fig, ax = _fig((size[0], max(2.0, 0.3 * len(rows) + 0.9)), "Open tasks per person (red = overdue)")
    ax.grid(axis="y", visible=False); ax.grid(axis="x", color="#E3E9EC", linewidth=0.7)
    names = [a.employee.name for a in rows]
    ax.barh(names, [a.open_tasks - a.overdue for a in rows], color=PETROL, label="On track")
    ax.barh(names, [a.overdue for a in rows], left=[a.open_tasks - a.overdue for a in rows], color=RED, label="Overdue")
    ax.xaxis.get_major_locator().set_params(integer=True)
    ax.legend(frameon=False, fontsize=7, loc="lower right", bbox_to_anchor=(1, 1), ncol=2)
    return fig


def to_png(fig, dpi: int = 200) -> io.BytesIO:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=dpi, facecolor="white")
    buf.seek(0)
    return buf
