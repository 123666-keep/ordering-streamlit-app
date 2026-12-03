"""Lightweight charts that adapt to the size of their panel."""
import math
from html import escape


def _nice_max(value):
    if value <= 0:
        return 1
    magnitude = 10 ** math.floor(math.log10(value))
    return next(multiplier * magnitude for multiplier in (1, 2, 2.5, 5, 10)
                if value <= multiplier * magnitude)


def line_chart(labels, series, *, unit=""):
    if not labels or not series:
        return ""
    maximum = _nice_max(max((value or 0 for entry in series for value in entry["values"]), default=1))
    last = len(labels) - 1
    legend, paths, grid, scale, dates = [], [], [], [], []
    for entry in series:
        color = escape(entry["color"], quote=True)
        dashed = " is-dashed" if entry.get("dashed") else ""
        path = " ".join(
            f"{'L' if index else 'M'} {1000 * index / max(last, 1):.2f} {200 * (1 - (value or 0) / maximum):.2f}"
            for index, value in enumerate(entry["values"])
        )
        if last:
            paths.append(f'<path d="{path}" stroke="{color}" class="mis-trend-line{dashed}"/>')
        else:
            point = 200 * (1 - (entry["values"][0] or 0) / maximum)
            paths.append(f'<path d="M 495 {point:.2f} L 505 {point:.2f}" stroke="{color}" '
                         f'class="mis-trend-line{dashed}"/>')
        legend.append(f'<span><i class="{dashed.strip()}" style="--series-color:{color}"></i>'
                      f'{escape(entry["name"])}</span>')

    for index in range(5):
        grid.append(f'<line x1="0" x2="1000" y1="{50 * index}" y2="{50 * index}"/>')
        scale.append(f'<span style="--offset:{25 * index}%">{maximum * (1 - index / 4):,.0f}</span>')

    steps = min(last, 6)
    for step in range(steps + 1):
        index = round(last * step / max(steps, 1))
        position = 100 * index / last if last else 50
        extra = ' class="mis-extra-date"' if steps > 3 and step not in {0, steps // 3, 2 * steps // 3, steps} else ""
        dates.append(f'<span{extra} style="--offset:{position:.2f}%">{escape(labels[index])}</span>')

    return (
        '<div class="mis-trend" role="group" aria-label="每日销量与到货趋势">'
        '<div class="mis-trend-legend">' + "".join(legend) + f'<small>{escape(unit)}</small></div>'
        '<div class="mis-trend-body"><div class="mis-trend-scale">' + "".join(scale) + '</div>'
        '<div class="mis-trend-plot"><svg viewBox="0 0 1000 200" preserveAspectRatio="none" '
        'aria-hidden="true" xmlns="http://www.w3.org/2000/svg">' + "".join(grid + paths) + '</svg>'
        '<div class="mis-trend-dates">' + "".join(dates) + '</div></div></div></div>'
    )


def loss_chart(categories):
    maximum = max((category["waste_cost"] for category in categories), default=0) or 1
    rows = []
    for category in categories:
        name = escape(category["category"])
        ratio = 100 * category["waste_cost"] / maximum
        rows.append(
            f'<li><div><strong>{name}</strong><span>¥{category["waste_cost"]:,.2f}</span></div>'
            f'<span class="mis-loss-track" aria-hidden="true"><i style="--loss-width:{ratio:.2f}%"></i></span></li>'
        )
    return '<ul class="mis-loss-chart" aria-label="品类报损金额">' + "".join(rows) + '</ul>'
