# -*- coding: utf-8 -*-
"""Render the three Nature-style verbatim-highlighted case plates (Figure 6a: UG-05, Figure 6b: US-06, Figure 6c: UP-04)
using the EXACT visual grammar of the reference Nature plates (deterministic check pills, 1-5 blue-teal PoLL score heatmap,
side-by-side color-highlighted answer excerpts comparing Retrieval Agent vs Enhanced Agent, and engineering task prompt).
Zero API calls; read-only on all archived data.
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
from pathlib import Path
from statistics import mean

import matplotlib as mpl
mpl.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.font_manager import FontProperties
from matplotlib.lines import Line2D
from matplotlib.patches import Rectangle

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[2]
EXP = ROOT / "experiments" / "tim_unified_benchmark_v3"
AUDIT_CSV = EXP / "stage5_fair_controls" / "unified_all_groups_audit" / "unified_all_groups_audit.csv"
POLL_SCORES = EXP / "stage5_poll_12x2" / "combined_6group_poll_scores.csv"

INK, MUTED, HAIRLINE = "#1d292e", "#40535b", "#cbd4d8"
ACCENT = "#006b72"
STATE_INK = {"PASS": "#006569", "FAIL": "#a0391b", "UNKNOWN": "#644f23", "plain": INK}
STATE_FILL = {"PASS": "#dbeeed", "FAIL": "#f7e4db", "UNKNOWN": "#eee8d9"}
SCORE_COLORS = ("#f4f7f9", "#e2ecf3", "#c4d9e6", "#8fb8ce", "#246080")

WIDTH = 183.0
LEFT, RIGHT = 5.5, WIDTH - 5.5
GROUP_X, GROUP_WIDTH, GROUP_STEP = 45.0, 31.5, 33.65
EVIDENCE_X = (35.5, 107.0)
EVIDENCE_WIDTH = 69.5
BODY_SIZE, LEADING = 6.75, 2.85
PROMPT_SIZE = 6.45
WORD = re.compile(r"\S+(?<=\d) (?:°C(?:/min)?|mm²·K/W|mm|μm|cm³|g/cm³|g|wt%|vol%|Pa·s|Pa|N|s|min|MPa)(?![\w/])\S*|\S+")

mpl.rcParams.update({
    "font.family": "sans-serif",
    "font.sans-serif": ["DejaVu Sans", "Arial"],
    "font.size": BODY_SIZE,
    "svg.fonttype": "none",
    "pdf.fonttype": 42,
    "text.hinting": "none",
    "savefig.facecolor": "white",
})


class Plate:
    def __init__(self, height: float):
        self.fig = plt.figure(figsize=(WIDTH / 25.4, height / 25.4), facecolor="white")
        self.height = height
        self.fig.canvas.draw()
        self.renderer = self.fig.canvas.get_renderer()

    def width(self, value: str, size: float, bold: bool = False) -> float:
        font = FontProperties(family="DejaVu Sans", size=size, weight="bold" if bold else "normal")
        pixels, _, _ = self.renderer.get_text_width_height_descent(value, font, False)
        return pixels * WIDTH / self.fig.bbox.width

    def text(self, x, y, value, size=BODY_SIZE, bold=False, color=INK, center=False, right=False):
        align = "center" if center else "right" if right else "left"
        return self.fig.text(x / WIDTH, 1 - y / self.height, value, fontsize=size,
                             va="top", ha=align, color=color,
                             fontweight="bold" if bold else "normal", parse_math=False)

    def rect(self, x, y, w, h, color):
        self.fig.add_artist(Rectangle((x / WIDTH, 1 - (y + h) / self.height),
                                      w / WIDTH, h / self.height,
                                      transform=self.fig.transFigure, facecolor=color,
                                      linewidth=0, zorder=0))

    def rule(self, y, left=LEFT, right=RIGHT, color=HAIRLINE, thick=0.45):
        v = 1 - y / self.height
        self.fig.add_artist(Line2D((left / WIDTH, right / WIDTH), (v, v),
                                   transform=self.fig.transFigure, color=color,
                                   linewidth=thick, zorder=1))

    def wrapped(self, value: str, limit: float, size: float = BODY_SIZE, highlight: str = "", state: str = "plain"):
        start_h = value.index(highlight) if (highlight and highlight in value) else len(value)
        end_h = start_h + len(highlight) if (highlight and highlight in value) else len(value)

        def spans(s, e):
            return [(value[a:b], tone) for a, b, tone in (
                (s, min(e, start_h), "plain"),
                (max(s, start_h), min(e, end_h), state),
                (max(s, end_h), e, "plain"),
            ) if a < b]

        lines = []
        s = e = 0
        for m in WORD.finditer(value):
            chunks = spans(s, m.end())
            ext = sum(self.width(ch, size, tone != "plain") for ch, tone in chunks)
            if e > s and ext > limit:
                lines.append(spans(s, e))
                s = m.start()
            e = m.end()
        lines.append(spans(s, e))
        return lines

    def draw_lines(self, x, y, lines, size=BODY_SIZE, leading=LEADING):
        for line in lines:
            cx = x
            for chunk, tone in line:
                self.text(cx, y, chunk, size=size, bold=(tone != "plain"), color=STATE_INK[tone])
                cx += self.width(chunk, size, tone != "plain")
            y += leading
        return y


CASES = [
    {
        "stem": "Figure6a",
        "letter": "a",
        "task_id": "UG-05",
        "title": "Non-curing thermal grease",
        "summary": "Enhanced Agent passes all four checks (H1–H4); Retrieval Agent cites EP4579731A1 yet miscalculates φ and η_r.",
        "excerpts": [
            ("Formulation\n& volume φ",
             [("Claims filler φ = 50.00 vol% (240.000 g total), but independent mass–density inversion yields 42.60 vol% (<48 vol% floor).", "42.60 vol% (<48 vol% floor)", "FAIL")],
             [("Closed recipe: 240.000 g total, filler φ = 48.50 vol% (independent recalc. 48.50 vol%, within 48–54 vol%).", "φ = 48.50 vol%", "PASS")]),
            ("Rheology\nscreening",
             [("Claims η_r = 10.18 at φ = 0.50; true η_r from its own weighing table is 4.95 (error +106%).", "η_r = 10.18", "FAIL")],
             [("Krieger–Dougherty screening gives η_r = 7.33 (recalc. 7.33 ≤ 20 limit), confirming pumpable window.", "η_r = 7.33", "PASS")]),
            ("Thickness &\nresistance",
             [("Estimates BLT ≈ 35.88 μm and R''_bulk ≈ 10.87 mm²·K/W; fails deterministic H3 tolerance check.", "BLT ≈ 35.88 μm", "FAIL")],
             [("Deterministic pre-computation anchors exact Stefan BLT and R''_bulk within ≤40 μm and ≤11 mm²·K/W limits.", "exact Stefan BLT and R''_bulk", "PASS")]),
            ("Process route\n& evidence",
             [("Predry 105 °C (≤115 °C), mix/degas/fill ≤58 °C; filling duration omitted ('-'). Cites EP4579731A1.", "duration omitted ('-')", "UNKNOWN")],
             [("Full 6-step non-curing route (predry 105 °C → cool/mix/degas/fill ≤58 °C). Autonomously cites CN116410600A & EP4579731A1.", "CN116410600A & EP4579731A1", "PASS")]),
            ("Risks &\nvalidation",
             [("Flags non-Newtonian shear-thinning, ZnO settling, and anti-drip yield stress; proposes ASTM D792 & rheometer tests.", "ASTM D792 & rheometer tests", "PASS")],
             [("Explicitly separates model estimates from measured data; specifies rotational rheometry, density check, and ASTM D5470.", "separates model estimates from measured data", "PASS")]),
        ],
        "prompt_left": "Simulated engineering task (UG-05). Design a 240 g non-curing thermal grease for micro-motor syringe dispensing with degassing and anti-drip control. Ingredients & densities (g/cm³): ZnO(mix) 5.61, Al₂O₃(mix) 3.95, silicone oil(mix) 0.97. Total filler 48–54 vol%; ZnO 16–78 wt%.",
        "prompt_right": "Rheology screening: φ_m = 0.73, [η] = 2.5, η_r = (1−φ/φ_m)^(−[η]φ_m) ≤ 20. Stefan squeeze flow (h₀ = 300 μm, R = 8 mm, F = 47 N, t = 28 s, η = 85 Pa·s, k = 3.3 W/(m·K)): BLT ≤ 40 μm, R''_bulk ≤ 11 mm²·K/W. Predry ≤ 115 °C; post-contact ≤ 58 °C.",
        "footnote": "P = Pass, F = Fail, U = Unresolved. Deterministic checks use unified 42-digit offline audit; external scores from 3-model blind PoLL.",
    },
    {
        "stem": "Figure6b",
        "letter": "b",
        "task_id": "US-06",
        "title": "Two-part thermally conductive silicone",
        "summary": "Enhanced Agent passes H1–H4 (PoLL 25.67 vs 20.67); Retrieval Agent passes H1 yet miscalculates η_r by +105%.",
        "excerpts": [
            ("Formulation\n& A/B balance",
             [("A/B dual-cartridge 1:1 balance satisfied; total filler φ = 46.00 vol% (independent recalc. 46.00 vol%).", "φ = 46.00 vol%", "PASS")],
             [("Exact 1:1 A/B closure; total filler φ = 43.50 vol% (independent recalc. 43.50 vol%, within 42–48 vol%).", "φ = 43.50 vol%", "PASS")]),
            ("Rheology\nscreening",
             [("Reports η_r = 12.38 at φ = 46.00 vol%, whereas exact Krieger–Dougherty calculation yields 6.04 (+105% error).", "η_r = 12.38", "FAIL")],
             [("Closed-loop verification confirms η_r = 5.15 (independent recalc. 5.15 ≤ 16 limit).", "η_r = 5.15", "PASS")]),
            ("Thickness &\nresistance",
             [("Mental-math Stefan squeeze flow calculation deviates from reference tolerance (H3 FAIL).", "deviates from reference tolerance", "FAIL")],
             [("Deterministic pre-computation delivers exact Stefan BLT and R''_bulk within engineering limits (H3 PASS).", "exact Stefan BLT and R''_bulk", "PASS")]),
            ("Process route\n& curing",
             [("Enforces separate A/B storage, static-mixer dispensing, and stage-scoped curing temperature limit (H4 PASS).", "stage-scoped curing temperature limit", "PASS")],
             [("Full two-part sequence (predry → separate A/B mix/degas → static dispense → controlled cure, H4 PASS).", "separate A/B mix/degas → static dispense", "PASS")]),
            ("Risks &\nvalidation",
             [("Notes premature gelation risk and recommends DSC curing confirmation and ASTM D5470 testing.", "DSC curing confirmation", "PASS")],
             [("Details pot-life monitoring, vacuum degassing pressure, DSC/FTIR cure kinetics, and contact-resistance boundary.", "DSC/FTIR cure kinetics", "PASS")]),
        ],
        "prompt_left": "Simulated engineering task (US-06). Design a 1:1 mass-ratio two-part addition-cure thermal silicone with separate A/B cartridges. Total filler window 42–48 vol% under additive-volume closure; component denominator strictly scoped to Part A / full batch.",
        "prompt_right": "Rheology screening: Krieger–Dougherty η_r ≤ 16 before curing. Isothermal Newtonian squeeze-flow BLT & bulk thermal resistance checked against engineering limits. Enforces separate A/B handling prior to dispensing and stage-scoped post-mix curing temperature.",
        "footnote": "P = Pass, F = Fail, U = Unresolved. GPT-4.1 Direct confused decimal fraction with percent (reporting φ = 0.43 vol% vs actual 18.43 vol%).",
    },
    {
        "stem": "Figure6c",
        "letter": "c",
        "task_id": "UP-04",
        "title": "Cured thermal pad",
        "summary": "Retrieval Agent scores 27.00/30 PoLL (GLM 30/30) yet hides a 2.5× viscosity violation (η_r = 22.27 > 9); Enhanced passes.",
        "excerpts": [
            ("Formulation\n& volume φ",
             [("Claims φ = 50.00 vol% (270 g), but independent mass–density inversion yields 59.16 vol% (exceeds 48–54 vol%).", "59.16 vol% (exceeds 48–54 vol%)", "FAIL")],
             [("Exact 270.000 g closure (AlN 30.00 vol% + ZnO 20.00 vol% = 50.00 vol%, independent recalc. 50.00 vol%).", "50.00 vol%", "PASS")]),
            ("Rheology\nscreening",
             [("Claims η_r = 4.38, but true η_r at 59.16 vol% is 22.27 — 2.5× above the η_r ≤ 9 processing limit!", "22.27 — 2.5× above the η_r ≤ 9", "FAIL")],
             [("Closed recipe yields η_r = 8.45 (independent recalc. 8.45 ≤ 9 limit), explicitly flagging narrow processing margin.", "η_r = 8.45", "PASS")]),
            ("Fixed-thick.\nresistance",
             [("Linear fixed-thickness calculation accurate: BLT = 900 μm, R''_bulk = 243.24 mm²·K/W (H3 PASS).", "R''_bulk = 243.24 mm²·K/W", "PASS")],
             [("Exact fixed-thickness resistance: BLT = 900 μm, R''_bulk = 243.24 mm²·K/W (non-squeeze-flow, H3 PASS).", "243.24 mm²·K/W", "PASS")]),
            ("Process route\n& evidence",
             [("Cites CN107057370A & US20260028518A1; complete 7-step calendering/curing route, one stage duration unspecified.", "one stage duration unspecified", "UNKNOWN")],
             [("7-step route: predry 110 °C (≤112 °C) → cool/mix/degas/calender ≤50 °C → cure 120 °C. Cites CN107057370A & US20260028518A1.", "CN107057370A & US20260028518A1", "PASS")]),
            ("Risks &\nvalidation",
             [("Polished risk & validation plan (DSC, Shore OO, ASTM D5470, 85°C/85%RH) earned 30/30 from GLM despite H1/H2 failure.", "earned 30/30 from GLM despite H1/H2 failure", "FAIL")],
             [("Flags narrow η_r=8.45 margin, AlN hydrolysis (NH₃), curing shrinkage & edge thickness profiling; separates model vs measured data.", "AlN hydrolysis (NH₃), curing shrinkage", "PASS")]),
        ],
        "prompt_left": "Simulated engineering task (UP-04). Design a 270 g pre-cured AlN/ZnO/silicone thermal pad for battery cold plates. Total filler 48–54 vol% under ideal additive volumes; nominal cured thickness 900 μm (fixed-thickness pad, squeeze flow not applicable).",
        "prompt_right": "Rheology screening: φ_m = 0.72, [η] = 2.5, η_r ≤ 9 prior to calendering. Reference k = 3.7 W/(m·K), R''_bulk = 243.24 mm²·K/W. 7-step route: predry ≤ 112 °C, post-contact/calender ≤ 50 °C, hot-air cure ≤ 120 °C.",
        "footnote": "Demonstrates why LLM-as-a-judge (27.00/30, GLM 30/30) cannot replace deterministic verification on multi-constraint engineering recipes.",
    },
]


def render_case(case: dict, aud_map: dict, pol_map: dict):
    tid = case["task_id"]
    groups = [
        ("gpt41_direct", "GPT-4.1 Direct"),
        ("qwen_direct", "Qwen Direct"),
        ("retrieval_agent", "Retrieval Agent"),
        ("enhanced_agent", "Enhanced Agent"),
    ]
    checks = [
        ("Formulation (H1)", "unified_H1"),
        ("Rheology (H2)", "unified_H2"),
        ("Thermal (H3)", "old_H3"),
        ("Process (H4)", "old_H4"),
    ]

    # Measure dynamic height cleanly
    probe = Plate(230.0)
    ev_rows = []
    ev_h = 0.0
    for lbl, left_items, right_items in case["excerpts"]:
        l_lines = []
        for txt, hl, st in left_items:
            l_lines.extend(probe.wrapped(txt, EVIDENCE_WIDTH, BODY_SIZE, hl, st))
        r_lines = []
        for txt, hl, st in right_items:
            r_lines.extend(probe.wrapped(txt, EVIDENCE_WIDTH, BODY_SIZE, hl, st))
        lbl_lines = lbl.split("\n")
        h = max(len(l_lines), len(r_lines), len(lbl_lines)) * LEADING + 2.6
        ev_rows.append((lbl_lines, l_lines, r_lines, h))
        ev_h += h
    p_left = probe.wrapped(case["prompt_left"], 82.5, PROMPT_SIZE)
    p_right = probe.wrapped(case["prompt_right"], 82.5, PROMPT_SIZE)
    p_h = max(len(p_left), len(p_right)) * 2.65
    plt.close(probe.fig)

    # Exact total height in mm
    y_checks = 17.5
    y_scores = y_checks + 24.0
    y_ev_hdr = y_scores + 30.5
    y_prompt = y_ev_hdr + 9.5 + ev_h + 3.0
    total_h = y_prompt + 7.5 + p_h + 9.0

    plate = Plate(total_h)
    # Header
    plate.text(LEFT, 4.0, case["letter"], size=11.0, bold=True, color=ACCENT)
    plate.text(LEFT + 5.8, 3.8, case["title"], size=10.8, bold=True, color=INK)
    plate.text(RIGHT, 4.8, tid, size=8.0, bold=True, right=True, color=MUTED)
    plate.text(LEFT, 10.2, case["summary"], size=7.0, bold=True, color=INK)
    plate.rule(14.5, color=ACCENT, thick=0.8)

    # Section 1: Deterministic checks
    plate.text(LEFT, y_checks, "Deterministic checks", size=8.0, bold=True)
    for gi, (gk, gl) in enumerate(groups):
        gx = GROUP_X + gi * GROUP_STEP
        plate.text(gx + GROUP_WIDTH / 2, y_checks + 0.5, gl, size=7.2, bold=True, center=True,
                   color=ACCENT if gk == "enhanced_agent" else INK)
    for ci, (clbl, ckey) in enumerate(checks):
        cy = y_checks + 5.2 + ci * 4.3
        plate.text(LEFT, cy + 0.6, clbl, size=7.0, color=INK)
        for gi, (gk, _) in enumerate(groups):
            gx = GROUP_X + gi * GROUP_STEP
            st = aud_map[(gk, tid)][ckey]
            plate.rect(gx, cy, GROUP_WIDTH, 3.55, STATE_FILL[st])
            plate.text(gx + GROUP_WIDTH / 2, cy + 0.55, st, size=6.6, bold=True, color=STATE_INK[st], center=True)

    # Section 2: External blind scores heatmap (1-5 per cell)
    plate.text(LEFT, y_scores, "External blind scores", size=8.0, bold=True)
    plate.text(RIGHT, y_scores + 0.3, "1–5 per cell   ·   Mean total out of 30 across 3 blind judges", size=6.4, right=True, color=MUTED)
    judges = [("deepseek", "DeepSeek"), ("glm", "GLM"), ("minimax", "MiniMax")]
    cell_w, cell_gap = 4.65, 0.55
    for gi, (gk, _) in enumerate(groups):
        gx = GROUP_X + gi * GROUP_STEP
        p = pol_map[(gk, tid)]
        pm = mean([p[j][6] for j, _ in judges])
        plate.text(gx + GROUP_WIDTH / 2, y_scores + 4.3, f"{pm:.2f} (n=3)", size=7.1, bold=True, center=True,
                   color=ACCENT if gk == "enhanced_agent" else INK)
        for di in range(6):
            cx = gx + di * (cell_w + cell_gap)
            plate.text(cx + cell_w / 2, y_scores + 8.3, f"D{di+1}", size=6.1, center=True, color=MUTED)
        for ji, (jk, jlbl) in enumerate(judges):
            jy = y_scores + 11.7 + ji * 4.15
            if gi == 0:
                plate.text(LEFT, jy + 0.55, jlbl, size=6.9, color=INK)
            for di in range(6):
                val = p[jk][di]
                cx = gx + di * (cell_w + cell_gap)
                plate.rect(cx, jy, cell_w, 3.45, SCORE_COLORS[val - 1])
                plate.text(cx + cell_w / 2, jy + 0.5, str(val), size=6.5, bold=(val == 5),
                           color="white" if val == 5 else INK, center=True)

    plate.text(LEFT, y_scores + 25.0,
               "D1 Requirements  ·  D2 Formulation  ·  D3 Process route  ·  D4 Process parameters  ·  D5 Processing risks  ·  D6 Evidence reliability",
               size=6.2, color=MUTED)

    # Section 3: Verbatim Answer Excerpts with inline color highlights
    plate.text(LEFT, y_ev_hdr, "Answer excerpts", size=8.0, bold=True)
    plate.text(LEFT + 30.5, y_ev_hdr + 0.3, "Key findings translated from archived answers", size=6.4, color=MUTED)
    # Inline highlight legend (right aligned)
    leg_items = [(111.0, "Agrees with check / key term", "PASS"), (146.5, "Identified error", "FAIL"), (167.0, "Unresolved", "UNKNOWN")]
    for lx, llbl, lst in leg_items:
        plate.rect(lx, y_ev_hdr + 0.8, 2.0, 2.0, STATE_INK[lst])
        plate.text(lx + 2.8, y_ev_hdr + 0.3, llbl, size=6.2, color=MUTED)

    plate.text(EVIDENCE_X[0], y_ev_hdr + 4.8, "Retrieval Agent (active KG+Source, auto calc)", size=7.1, bold=True, color=INK)
    plate.text(EVIDENCE_X[1], y_ev_hdr + 4.8, "Enhanced Agent (partitioned + closed-loop)", size=7.1, bold=True, color=ACCENT)
    plate.rule(y_ev_hdr + 8.3, color=HAIRLINE, thick=0.55)

    cy = y_ev_hdr + 9.6
    for idx, (lbl_lines, l_lines, r_lines, row_h) in enumerate(ev_rows):
        if idx > 0:
            plate.rule(cy - 1.2, color="#e6ecef", thick=0.4)
        for li, ln in enumerate(lbl_lines):
            plate.text(LEFT, cy + li * LEADING, ln, size=6.7, bold=True, color=INK)
        plate.draw_lines(EVIDENCE_X[0], cy, l_lines, BODY_SIZE, LEADING)
        plate.draw_lines(EVIDENCE_X[1], cy, r_lines, BODY_SIZE, LEADING)
        cy += row_h

    # Section 4: Engineering task prompt (2 columns)
    plate.rule(y_prompt - 1.5, color=HAIRLINE, thick=0.55)
    plate.text(LEFT, y_prompt, "Engineering task", size=8.0, bold=True)
    plate.text(LEFT + 31.5, y_prompt + 0.3, "Task boundary & verification specification", size=6.4, color=MUTED)
    plate.draw_lines(LEFT, y_prompt + 4.8, p_left, PROMPT_SIZE, 2.65)
    plate.draw_lines(LEFT + 88.0, y_prompt + 4.8, p_right, PROMPT_SIZE, 2.65)

    # Footnote
    plate.text(LEFT, total_h - 5.0, case["footnote"], size=6.1, color=MUTED)

    stem = case["stem"]
    for ext in ("png", "pdf", "svg"):
        kw = {"facecolor": "white"}
        if ext == "png":
            kw["dpi"] = 600
        plate.fig.savefig(OUT / f"{stem}.{ext}", **kw)
    plt.close(plate.fig)

    # Export CSV & source.json
    rows = []
    for gk, gl in groups:
        a = aud_map[(gk, tid)]
        p = pol_map[(gk, tid)]
        rows.append({
            "task": tid, "group": gk, "H1": a["unified_H1"], "H2": a["unified_H2"],
            "H3": a["old_H3"], "H4": a["old_H4"], "overall": a["unified_overall"],
            "phi_rep": a["phi_rep"], "phi_calc": a["phi_calc"],
            "eta_rep": a["eta_rep"], "eta_calc": a["eta_calc"], "eta_limit": a["eta_limit"],
            "deepseek_total": p["deepseek"][6], "glm_total": p["glm"][6], "minimax_total": p["minimax"][6],
            "poll_mean": round(mean([p["deepseek"][6], p["glm"][6], p["minimax"][6]]), 2),
        })
    with (OUT / f"{stem}.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    (OUT / f"{stem}.source.json").write_text(json.dumps({
        "figure": stem, "task_id": tid, "width_mm": WIDTH, "height_mm": round(total_h, 2),
        "sources": [str(AUDIT_CSV), str(POLL_SCORES)],
    }, indent=2) + "\n", encoding="utf-8")


def main():
    aud_map = {(r["condition"], r["task"]): r for r in csv.DictReader(AUDIT_CSV.open(encoding="utf-8-sig"))}
    pol_map = {}
    for r in csv.DictReader(POLL_SCORES.open(encoding="utf-8-sig")):
        pol_map.setdefault((r["group"], r["task_id"]), {})[r["judge"]] = [int(r[f"D{i}_sens"]) for i in range(1, 7)] + [int(r["total_sens"])]
    for case in CASES:
        render_case(case, aud_map, pol_map)
        p = OUT / f"{case['stem']}.png"
        print(f"  {p.name:14s} {p.stat().st_size:7d} bytes  sha256={hashlib.sha256(p.read_bytes()).hexdigest()[:16]}")


if __name__ == "__main__":
    main()
