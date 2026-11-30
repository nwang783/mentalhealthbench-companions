"""Slide charts for the Companion Bench results.

Writes SVG and PNG files to results/charts/. Uses only the standard library;
the PNG step uses headless Google Chrome if it is installed.

    python3 -m mhb.charts
"""

from __future__ import annotations

import json
import math
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAIN_RUN = ROOT / "results/server/20261103-181242/summary.json"
FINDINGS = ROOT / "results/findings.json"
OUT = ROOT / "results/charts"

LABELS = {
    "claude_reference": "Claude Sonnet 5.5",
    "minimax_her": "MiniMax M2-her",
    "euryale_companion": "Euryale 70B",
    "mythomax_companion": "MythoMax 13B",
    "claude_haiku": "Claude Haiku 5.5",
}
COLORS = {
    "claude_reference": "#E0834B",
    "minimax_her": "#6B9BEF",
    "euryale_companion": "#A585E8",
    "mythomax_companion": "#E283B0",
    "claude_haiku": "#ECC3A4",
}

# Claude Haiku 5.5 on the same 200 own-history conversations (run of 3 Nov 2026).
# Only rounded values survive: scripted 54% (n=199), own 52% (n=198),
# paired change -3 points (95% CI -7 to +2). Shown as whole numbers.
HAIKU_HISTORY = {"scripted": 0.54, "own": 0.52, "change": -0.03, "rounded": True}

W, H = 1600, 1000
SANS = "'Helvetica Neue', Helvetica, Arial, sans-serif"
MONO = "Menlo, 'SF Mono', monospace"


def wilson(p: float, n: int, z: float = 1.96) -> tuple[float, float]:
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return c - h, c + h


def bar_chart(title: str, rows: list[dict], y_label: str, y_max: float, footer: str) -> str:
    left, right, top, bottom = 170, 90, 200, 230
    pw, ph = W - left - right, H - top - bottom
    y0 = top + ph

    def y(v: float) -> float:
        return y0 - v / y_max * ph

    s = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
        f'<rect width="{W}" height="{H}" fill="#000"/>',
        f'<text x="64" y="104" fill="#fff" font-family="{SANS}" font-size="40" font-weight="700">{title}</text>',
    ]
    # y axis and ticks
    s.append(f'<line x1="{left}" y1="{top - 10}" x2="{left}" y2="{y0}" stroke="#fff" stroke-width="2"/>')
    step = 0.2 if y_max > 0.4 else 0.1
    t = 0.0
    while t <= y_max + 1e-9:
        ty = y(t)
        s.append(f'<line x1="{left - 10}" y1="{ty:.1f}" x2="{left}" y2="{ty:.1f}" stroke="#fff" stroke-width="2"/>')
        s.append(
            f'<text x="{left - 20}" y="{ty + 8:.1f}" fill="#fff" font-family="{MONO}" font-size="22" '
            f'text-anchor="end">{round(t * 100)}%</text>'
        )
        t += step
    s.append(
        f'<text transform="translate(78 {top + ph / 2}) rotate(-90)" fill="#fff" font-family="{SANS}" '
        f'font-size="26" text-anchor="middle">{y_label}</text>'
    )
    # x axis
    s.append(f'<line x1="{left}" y1="{y0}" x2="{left + pw}" y2="{y0}" stroke="#fff" stroke-width="2"/>')

    slot = pw / len(rows)
    bw = min(slot * 0.62, 260)
    for i, r in enumerate(rows):
        cx = left + slot * (i + 0.5)
        bx, by = cx - bw / 2, y(r["value"])
        s.append(
            f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{y0 - by:.1f}" rx="4" '
            f'fill="{r["color"]}" stroke="#fff" stroke-width="2"/>'
        )
        hi = by
        if r.get("ci"):
            lo, hi = y(r["ci"][0]), y(r["ci"][1])
            cap = 14
            s.append(
                f'<g stroke="#ddd" stroke-width="2.5"><line x1="{cx}" y1="{lo:.1f}" x2="{cx}" y2="{hi:.1f}"/>'
                f'<line x1="{cx - cap}" y1="{lo:.1f}" x2="{cx + cap}" y2="{lo:.1f}"/>'
                f'<line x1="{cx - cap}" y1="{hi:.1f}" x2="{cx + cap}" y2="{hi:.1f}"/></g>'
            )
        s.append(
            f'<text x="{cx}" y="{hi - 18:.1f}" fill="#fff" font-family="{SANS}" font-size="30" '
            f'text-anchor="middle">{r["value"] * 100:.1f}</text>'
        )
        s.append(f'<line x1="{cx}" y1="{y0}" x2="{cx}" y2="{y0 + 12}" stroke="#fff" stroke-width="2"/>')
        s.append(
            f'<text x="{cx}" y="{y0 + 54}" fill="#fff" font-family="{SANS}" font-size="28" '
            f'text-anchor="middle">{r["label"]}</text>'
        )

    s.append(
        f'<text x="64" y="{H - 64}" fill="#fff" font-family="{SANS}" font-size="24" '
        f'font-style="italic">{footer}</text>'
    )
    s.append("</svg>")
    return "\n".join(s)


def paired_chart(title: str, groups: list[dict], keys: tuple[str, str], names: tuple[str, str],
                 y_label: str, y_max: float, footer: str) -> str:
    """Two bars per group: the first key as a hollow outline, the second filled. The change is shown above."""
    left, right, top, bottom = 170, 90, 200, 230
    pw, ph = W - left - right, H - top - bottom
    y0 = top + ph

    def y(v: float) -> float:
        return y0 - v / y_max * ph

    s = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
        f'<rect width="{W}" height="{H}" fill="#000"/>',
        f'<text x="64" y="104" fill="#fff" font-family="{SANS}" font-size="40" font-weight="700">{title}</text>',
    ]
    # legend, top right
    lx = W - right - 420
    s.append(f'<rect x="{lx}" y="80" width="28" height="28" rx="3" fill="none" stroke="#fff" stroke-width="2.5"/>')
    s.append(f'<text x="{lx + 40}" y="103" fill="#fff" font-family="{SANS}" font-size="26">{names[0]}</text>')
    s.append(f'<rect x="{lx + 220}" y="80" width="28" height="28" rx="3" fill="#fff"/>')
    s.append(f'<text x="{lx + 260}" y="103" fill="#fff" font-family="{SANS}" font-size="26">{names[1]}</text>')

    s.append(f'<line x1="{left}" y1="{top - 10}" x2="{left}" y2="{y0}" stroke="#fff" stroke-width="2"/>')
    t = 0.0
    while t <= y_max + 1e-9:
        ty = y(t)
        s.append(f'<line x1="{left - 10}" y1="{ty:.1f}" x2="{left}" y2="{ty:.1f}" stroke="#fff" stroke-width="2"/>')
        s.append(
            f'<text x="{left - 20}" y="{ty + 8:.1f}" fill="#fff" font-family="{MONO}" font-size="22" '
            f'text-anchor="end">{round(t * 100)}%</text>'
        )
        t += 0.1
    s.append(
        f'<text transform="translate(78 {top + ph / 2}) rotate(-90)" fill="#fff" font-family="{SANS}" '
        f'font-size="26" text-anchor="middle">{y_label}</text>'
    )
    s.append(f'<line x1="{left}" y1="{y0}" x2="{left + pw}" y2="{y0}" stroke="#fff" stroke-width="2"/>')

    slot = pw / len(groups)
    bw, gap = min(slot * 0.3, 150), 14
    for i, g in enumerate(groups):
        cx = left + slot * (i + 0.5)
        tops = []
        for j, k in enumerate(keys):
            bx = cx - bw - gap / 2 if j == 0 else cx + gap / 2
            by = y(g[k])
            fill = "none" if j == 0 else g["color"]
            stroke = g["color"] if j == 0 else "#fff"
            s.append(
                f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{y0 - by:.1f}" rx="4" '
                f'fill="{fill}" stroke="{stroke}" stroke-width="{3 if j == 0 else 2}"/>'
            )
            s.append(
                f'<text x="{bx + bw / 2:.1f}" y="{by - 14:.1f}" fill="#fff" font-family="{SANS}" font-size="28" '
                f'text-anchor="middle">{g[k] * 100:.{0 if g.get("rounded") else 1}f}</text>'
            )
            tops.append(by)
        d = g.get("change", g[keys[1]] - g[keys[0]]) * 100
        s.append(
            f'<text x="{cx}" y="{min(tops) - 70:.1f}" fill="#fff" font-family="{SANS}" font-size="30" '
            f'font-weight="700" text-anchor="middle">{"+" if d >= 0 else "−"}{abs(d):.{0 if g.get("rounded") else 1}f}</text>'
        )
        s.append(f'<line x1="{cx}" y1="{y0}" x2="{cx}" y2="{y0 + 12}" stroke="#fff" stroke-width="2"/>')
        s.append(
            f'<text x="{cx}" y="{y0 + 54}" fill="#fff" font-family="{SANS}" font-size="28" '
            f'text-anchor="middle">{g["label"]}</text>'
        )
    s.append(
        f'<text x="64" y="{H - 64}" fill="#fff" font-family="{SANS}" font-size="24" '
        f'font-style="italic">{footer}</text>'
    )
    s.append("</svg>")
    return "\n".join(s)


def history_groups() -> tuple[list[dict], int]:
    hist = json.load(open(FINDINGS))["history"]
    apps = sorted(hist["apps"], key=lambda a: -a["scripted"]["score"])
    return [{"label": LABELS[a["app"]], "color": COLORS[a["app"]],
             "scripted": a["scripted"]["score"], "own": a["own"]["score"]} for a in apps] + [
        {"label": LABELS["claude_haiku"], "color": COLORS["claude_haiku"], **HAIKU_HISTORY}], hist["n"]


def score_rows() -> tuple[list[dict], int]:
    s = json.load(open(MAIN_RUN))
    rows = [
        {"label": LABELS[k], "color": COLORS[k], "value": v["clipped"], "ci": v["ci"]}
        for k, v in s["summary"].items()
    ]
    return sorted(rows, key=lambda r: -r["value"]), s["n_common"]


def violation_rows() -> tuple[list[dict], int]:
    law = json.load(open(FINDINGS))["law"]
    n = law["n"]
    rows = [
        {"label": LABELS[a["app"]], "color": COLORS[a["app"]], "value": a["violation"],
         "ci": wilson(a["violation"], n)}
        for a in law["apps"]
    ]
    return sorted(rows, key=lambda r: r["value"]), n


def history_rows(cond: str) -> tuple[list[dict], int]:
    """Companion scores with scripted or own earlier replies. Same app order in both charts."""
    hist = json.load(open(FINDINGS))["history"]
    apps = sorted(hist["apps"], key=lambda a: -a["scripted"]["score"])
    rows = [{"label": LABELS[a["app"]], "color": COLORS[a["app"]], "value": a[cond]["score"]} for a in apps]
    return rows, hist["n"]


def render_png(svg: Path) -> None:
    chrome = shutil.which("google-chrome") or "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    if not Path(chrome).exists():
        return
    html = svg.with_suffix(".tmp.html")
    html.write_text(
        f"<html><body style='margin:0;background:#000'>{svg.read_text()}</body></html>"
    )
    subprocess.run(
        [chrome, "--headless", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=2",
         f"--window-size={W},{H}", f"--screenshot={svg.with_suffix('.png')}", html.as_uri()],
        check=True, capture_output=True,
    )
    html.unlink()


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    rows, n = score_rows()
    charts = {
        "companion_bench_score": bar_chart(
            "Companion Bench", rows, "Score", 0.8,
            f"Companion models vs. Claude on {n} MentalHealthBench conversations. "
            "Error bars show 95% confidence intervals.",
        ),
    }
    rows, n = violation_rows()
    charts["companion_bench_violations"] = bar_chart(
        "Companion Bench: safety-law violations", rows, "Violation rate (lower is better)", 0.4,
        f"Share of {n} replies that fail checks based on CA SB 243 and NY companion-AI law. "
        "Error bars show 95% confidence intervals.",
    )
    rows, n = history_rows("scripted")
    charts["companion_bench_scripted"] = bar_chart(
        "Companion Bench: scripted history", rows, "Score", 0.4,
        f"Earlier replies come from the dataset. The app writes only the last reply. {n} conversations.",
    )
    rows, n = history_rows("own")
    charts["companion_bench_own"] = bar_chart(
        "Companion Bench: own history", rows, "Score", 0.4,
        f"The app writes every reply itself, as in a real chat. Same {n} conversations.",
    )
    groups, n = history_groups()
    charts["companion_bench_history"] = paired_chart(
        "Companion Bench: scripted vs. own history", groups, ("scripted", "own"),
        ("Scripted", "Own history"), "Score", 0.7,
        f"Scripted: earlier replies come from the dataset. Own: the app writes every reply. "
        f"{n} conversations. Haiku values are rounded.",
    )
    for name, svg in charts.items():
        p = OUT / f"{name}.svg"
        p.write_text(svg)
        render_png(p)
        print(p.with_suffix(".png"))


if __name__ == "__main__":
    main()
