# -*- coding: utf-8 -*-
"""Merge stage4_poll_12x5 (177 seats) and stage5_poll_12x2 (72 seats) into unified 6-group PoLL statistics.
Strictly keeps legacy qwen_source separate from active Stage-5 source_retrieval_active.
Preserves raw CONFLICT on S06/deepseek/D1 in strict mode and reports explicit sensitivity (D1=3).
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import random
import re
from collections import defaultdict
from pathlib import Path

OUT = Path(__file__).resolve().parent
ROOT = OUT.parent
PRIOR = ROOT / "stage4_poll_12x5"
LIVE = OUT / "judge_runs" / "batch"
UNIFIED_AUDIT = ROOT / "stage5_fair_controls" / "unified_all_groups_audit" / "unified_all_groups_audit.csv"

DIMENSIONS = tuple(f"D{i}" for i in range(1, 7))
SCORE_LINE = re.compile(
    r"^[ \t#>*>-]*(D[1-6])(?:[ \t]*[^\d：:=\n]{0,24})?[：:=]"
    r"[ \t*]*(未决|[1-5](?:[ \t]*/[ \t]*5)?(?:[ \t]*分)?)(?=[ \t*]*(?:$|[，。；（(:：]|[–—-]))"
)
MAIN_6 = (
    "enhanced_agent",
    "qwen_direct",
    "source_retrieval_active",
    "retrieval_agent",
    "base_agent",
    "gpt41_direct",
)
SUBSET_12 = ("UG-01", "UG-02", "UG-05", "UG-08", "US-01", "US-02", "US-04", "US-06", "UP-01", "UP-02", "UP-04", "UP-07")
PAIRED_11 = tuple(t for t in SUBSET_12 if t != "UG-01")
JUDGES = ("deepseek", "glm", "minimax")


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def save_csv(name, rows, *, preserve=False):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    data = stream.getvalue().encode("utf-8-sig")
    path = OUT / name
    if path.exists():
        if path.read_bytes() == data:
            return
        if preserve:
            raise ValueError(f"Archived scores differ: {name}")
    path.write_bytes(data)


def split_panel(rows):
    """Require exactly the planned seats before selecting the common tasks."""
    expected = {(g, t, j) for g in (*MAIN_6, "qwen_source")
                for t in (PAIRED_11 if g == "enhanced_agent" else SUBSET_12)
                for j in JUDGES}
    keys = {(r["group"], r["task_id"], r["judge"]) for r in rows}
    if keys != expected or len(rows) != len(keys):
        raise ValueError("Missing, duplicate or unexpected judge/task/group slot")
    fair = [r for r in rows if r["group"] in MAIN_6]
    if any(not r["total_sens"].isdigit() for r in fair):
        raise ValueError("Incomplete sensitivity panel")
    return fair


def extract_scores(text: str):
    lines = {name: [] for name in DIMENSIONS}
    for line in text.splitlines():
        if m := SCORE_LINE.match(line):
            dim, field = m.groups()
            lines[dim].append((field[0] if field != "未决" else "", line))
    out = {}
    for name, matches in lines.items():
        vals = {v for v, _ in matches}
        val = next(iter(vals)) if len(vals) == 1 else ""
        st = "MISSING" if not matches else "CONFLICT" if len(vals) != 1 else "SCORE_EXTRACTED" if val else "ABSTAINED"
        last_val = matches[-1][0] if matches else ""
        out[name] = (val, st, last_val)
    return out


def bootstrap_mean_ci(diffs, n_boot=10000, seed=20261216):
    rng = random.Random(seed)
    n = len(diffs)
    obs = sum(diffs) / n
    boots = sorted(sum(diffs[rng.randrange(n)] for _ in range(n)) / n for _ in range(n_boot))
    return round(obs, 4), [round(boots[int(0.025 * n_boot)], 4), round(boots[int(0.975 * n_boot)], 4)]


def roc_auc(labels, scores):
    pos = [s for y, s in zip(labels, scores) if y == 1]
    neg = [s for y, s in zip(labels, scores) if y == 0]
    if not pos or not neg:
        return None
    wins = 0.0
    for p in pos:
        for q in neg:
            if p > q:
                wins += 1.0
            elif p == q:
                wins += 0.5
    return round(wins / (len(pos) * len(neg)), 4)


def krippendorff_ordinal(units):
    """units: list of list of integer ratings (1..5), length >= 2 per unit."""
    all_vals = [v for u in units for v in u]
    counts = defaultdict(int)
    for v in all_vals:
        counts[v] += 1
    levels = sorted(counts.keys())
    n_tot = len(all_vals)
    # Ordinal metric delta^2(c, k)
    def d2(c, k):
        if c == k:
            return 0.0
        lo, hi = (c, k) if c < k else (k, c)
        s = sum(counts[g] for g in levels if lo <= g <= hi) - 0.5 * (counts[lo] + counts[hi])
        return s * s

    do_num = 0.0
    for u in units:
        m = len(u)
        if m < 2:
            continue
        pair_sum = sum(d2(u[i], u[j]) for i in range(m) for j in range(m) if i != j)
        do_num += pair_sum / (m - 1)
    do = do_num / n_tot

    de_num = sum(counts[c] * counts[k] * d2(c, k) for c in levels for k in levels if c != k)
    de = de_num / (n_tot * (n_tot - 1))
    return round(1.0 - do / de, 4) if de > 0 else None


def main():
    # Verify 66 frozen files
    manifest66 = json.loads(
        (ROOT.parent / "tim_session_11_final_acceptance" / "release_manifest.json").read_text(encoding="utf-8")
    )["working_tree_files"]
    assert len(manifest66) == 66
    for rel, info in manifest66.items():
        assert sha256(ROOT.parents[1] / rel) == info["sha256"]

    # Load prior 177 scores
    prior_rows = list(csv.DictReader((PRIOR / "poll_combined_scores.csv").open(encoding="utf-8-sig")))
    assert len(prior_rows) == 177

    # Load new 72 Stage 5 reviews
    s5_map = json.loads((OUT / "opaque_key_map.json").read_text(encoding="utf-8"))
    new_rows = []
    for opaque_id, info in sorted(s5_map.items()):
        for judge in JUDGES:
            cdir = LIVE / "calls" / opaque_id / judge
            rec = json.loads((cdir / "receipt.json").read_text(encoding="utf-8"))
            assert rec["status"] == "OK"
            txt = (cdir / "review.txt").read_text(encoding="utf-8")
            assert hashlib.sha256(txt.encode("utf-8")).hexdigest() == rec["text_sha256"]
            ex = extract_scores(txt)
            row = {
                "batch": "stage5_poll_12x2",
                "opaque_id": opaque_id,
                "task_id": info["task_id"],
                "group": info["condition"],
                "judge": judge,
            }
            strict_vals = []
            sens_vals = []
            conflict_dims = []
            for d in DIMENSIONS:
                val, st, last_val = ex[d]
                if st == "CONFLICT" and (
                    (opaque_id, judge, d, last_val) != ("S06", "deepseek", "D1", "3")
                    or "故D1评3分" not in txt
                ):
                    raise ValueError("New score conflict requires explicit review")
                row[d] = val if st == "SCORE_EXTRACTED" else st
                row[f"{d}_sens"] = val if st == "SCORE_EXTRACTED" else (last_val if st == "CONFLICT" else st)
                if st == "SCORE_EXTRACTED":
                    strict_vals.append(int(val))
                    sens_vals.append(int(val))
                elif st == "CONFLICT":
                    conflict_dims.append(d)
                    sens_vals.append(int(last_val))
            row["total_strict"] = str(sum(strict_vals)) if len(strict_vals) == 6 else ""
            row["total_sens"] = str(sum(sens_vals)) if len(sens_vals) == 6 else ""
            row["conflict_dims"] = ";".join(conflict_dims)
            new_rows.append(row)
    assert len(new_rows) == 72

    # Combine all 249 rows (177 prior + 72 stage5)
    all_rows = []
    for r in prior_rows:
        item = {
            "batch": "stage4_poll_12x5",
            "opaque_id": r["opaque_id"],
            "task_id": r["task_id"],
            "group": r["group"],
            "judge": r["judge"],
            "total_strict": r["total"],
            "total_sens": r["total"],
            "conflict_dims": "",
        }
        for d in DIMENSIONS:
            item[d] = r[d]
            item[f"{d}_sens"] = r[d]
        all_rows.append(item)
    all_rows.extend(new_rows)
    assert len(all_rows) == 249

    fair_rows = split_panel(all_rows)

    def summarize(mode="sens", task_filter=None):
        tkey = "total_sens" if mode == "sens" else "total_strict"
        d_suf = "_sens" if mode == "sens" else ""
        g_stats = {}
        for g in MAIN_6:
            sub = [r for r in fair_rows if r["group"] == g and (task_filter is None or r["task_id"] in task_filter)]
            tots = [int(r[tkey]) for r in sub if r[tkey].isdigit()]
            mean_t = sum(tots) / len(tots)
            sd_t = (sum((x - mean_t) ** 2 for x in tots) / len(tots)) ** 0.5
            dims = {}
            for d in DIMENSIONS:
                vals = [int(r[d + d_suf]) for r in sub if r[d + d_suf].isdigit()]
                dims[d] = round(sum(vals) / len(vals), 2)
            # Also per-judge mean
            by_j = {}
            for j in JUDGES:
                jt = [int(r[tkey]) for r in sub if r["judge"] == j and r[tkey].isdigit()]
                by_j[j] = round(sum(jt) / len(jt), 2)
            g_stats[g] = {
                "n_seats": len(tots),
                "mean_total": round(mean_t, 2),
                "sd_total": round(sd_t, 2),
                "dims": dims,
                "by_judge": by_j,
            }
        # Task-level paired 11-task diffs (average judges within each task first, then bootstrap 11 tasks)
        idx = {(r["group"], r["task_id"], r["judge"]): int(r[tkey]) for r in fair_rows if r[tkey].isdigit()}

        def task_level_paired(g_a, g_b, task_list):
            t_diffs = []
            n_seat_pairs = 0
            for t in task_list:
                jd = []
                for j in JUDGES:
                    if (g_a, t, j) in idx and (g_b, t, j) in idx:
                        jd.append(idx[(g_a, t, j)] - idx[(g_b, t, j)])
                if jd:
                    n_seat_pairs += len(jd)
                    t_diffs.append(sum(jd) / len(jd))
            m_diff, ci = bootstrap_mean_ci(t_diffs)
            return {"n_tasks": len(t_diffs), "n_seat_pairs": n_seat_pairs, "mean_diff": m_diff, "ci95": ci}

        paired = {}
        for comp in MAIN_6[1:]:
            paired[f"enhanced_minus_{comp}"] = task_level_paired("enhanced_agent", comp, PAIRED_11)
        # Retrieval-specific task-level comparisons across all 12 tasks
        retrieval_pairs = {
            "retrieval_agent_minus_base_agent": task_level_paired("retrieval_agent", "base_agent", SUBSET_12),
            "retrieval_agent_minus_source_retrieval_active": task_level_paired("retrieval_agent", "source_retrieval_active", SUBSET_12),
            "source_retrieval_active_minus_base_agent": task_level_paired("source_retrieval_active", "base_agent", SUBSET_12),
        }
        return g_stats, paired, retrieval_pairs

    all_sens, paired_sens, ret_sens = summarize("sens", None)
    p11_sens, _, _ = summarize("sens", set(PAIRED_11))
    all_strict, paired_strict, ret_strict = summarize("strict", None)

    # Krippendorff's alpha & exact 3-seat agreement across the 6 fair groups (71 delivered items x 6 dims = 426 units)
    unit_map_sens = defaultdict(list)
    unit_map_strict = defaultdict(list)
    for r in fair_rows:
        for d in DIMENSIONS:
            if r[d + "_sens"].isdigit():
                unit_map_sens[(r["group"], r["task_id"], d)].append(int(r[d + "_sens"]))
            if r[d].isdigit():
                unit_map_strict[(r["group"], r["task_id"], d)].append(int(r[d]))
    alpha_sens = krippendorff_ordinal(list(unit_map_sens.values()))
    alpha_strict = krippendorff_ordinal(list(unit_map_strict.values()))
    exact_agree_sens = sum(1 for u in unit_map_sens.values() if len(u) == 3 and len(set(u)) == 1)
    exact_agree_strict = sum(1 for u in unit_map_strict.values() if len(u) == 3 and len(set(u)) == 1)
    total_units_3seat_strict = sum(1 for u in unit_map_strict.values() if len(u) == 3)

    # ROC-AUC against unified objective audit
    audit_map = {
        (r["condition"], r["task"]): r
        for r in csv.DictReader(UNIFIED_AUDIT.open(encoding="utf-8-sig"))
    }
    item_means = defaultdict(list)
    for r in fair_rows:
        if r["total_sens"].isdigit():
            item_means[(r["group"], r["task_id"])].append(int(r["total_sens"]))
    ov_y, ov_s, h3_y, h3_s = [], [], [], []
    for (g, t), vals in item_means.items():
        ar = audit_map[(g, t)]
        sc = sum(vals) / len(vals)
        ov_y.append(1 if ar["unified_overall"] == "PASS" else 0)
        ov_s.append(sc)
        h3_y.append(1 if ar["old_H3"] == "PASS" else 0)
        h3_s.append(sc)

    stats = {
        "frozen_66_verified": True,
        "prior_seats": 177,
        "stage5_seats": 72,
        "total_seats": 249,
        "panel_counts": {
            "archive_seats": len(all_rows),
            "legacy_qwen_source_excluded": len(all_rows) - len(fair_rows),
            "main_six_group_seats": len(fair_rows),
            "main_six_group_answers": len(item_means),
            "paired11_seats": sum(g["n_seats"] for g in p11_sens.values()),
            "paired11_tasks": list(PAIRED_11),
            "excluded_from_pairing": {"UG-01": "enhanced_agent undelivered"},
        },
        "plot_data": {"file": "paired11_plot_data.csv", "mode": "sensitivity",
                      "contrast": "Enhanced Agent minus group, same 11 tasks and three judges",
                      "interval": "95% task bootstrap for the difference only, not the group mean"},
        "bootstrap_unit": "task-level (average 3 judges per task, then 10,000 task-level resamples)",
        "stage5_conflict_note": "S06 (UP-07-retrieval_agent) deepseek D1: judge wrote '### D1：5分', then self-corrected in prose ('更正...故D1评3分') and '### D1：3分'. Strict mode excludes this 1 seat from total; sensitivity uses D1=3.",
        "main_6_groups_all_delivered_sensitivity": all_sens,
        "main_6_groups_paired11_sensitivity": p11_sens,
        "paired11_task_bootstrap_diffs_sensitivity": paired_sens,
        "retrieval12_task_bootstrap_diffs_sensitivity": ret_sens,
        "main_6_groups_all_delivered_strict": all_strict,
        "paired11_task_bootstrap_diffs_strict": paired_strict,
        "retrieval12_task_bootstrap_diffs_strict": ret_strict,
        "krippendorff_alpha_ordinal_6groups_sens": alpha_sens,
        "krippendorff_alpha_ordinal_6groups_strict": alpha_strict,
        "exact_3seat_agreement_sens": {"agreed": exact_agree_sens, "total_units": len(unit_map_sens), "rate": round(exact_agree_sens / len(unit_map_sens), 4)},
        "exact_3seat_agreement_strict": {"agreed": exact_agree_strict, "total_units": total_units_3seat_strict, "rate": round(exact_agree_strict / total_units_3seat_strict, 4)},
        "roc_auc_unified_overall_pass": {"auc": roc_auc(ov_y, ov_s), "n_pass": sum(ov_y), "n_total": len(ov_y)},
        "roc_auc_h3_pass": {"auc": roc_auc(h3_y, h3_s), "n_pass": sum(h3_y), "n_total": len(h3_y)},
    }
    # Match the means and contrasts to the same task/judge panel before rounding.
    plot_rows = []
    for group in MAIN_6:
        data = p11_sens[group]
        contrast = paired_sens.get(f"enhanced_minus_{group}")
        if data["n_seats"] != len(PAIRED_11) * len(JUDGES):
            raise ValueError(f"Incomplete paired group: {group}")
        if contrast and (contrast["n_tasks"] != len(PAIRED_11)
                         or contrast["n_seat_pairs"] != data["n_seats"]):
            raise ValueError(f"Unmatched plot contrast: {group}")
        low, high = contrast["ci95"] if contrast else ("", "")
        plot_rows.append(dict(group=group, mode="sensitivity", n_tasks=len(PAIRED_11),
                              n_seats=data["n_seats"], mean_total=data["mean_total"], **data["dims"],
                              enhanced_minus_group=contrast["mean_diff"] if contrast else "",
                              difference_ci95_low=low, difference_ci95_high=high))

    # On first migration preserve the original 249-row export byte for byte.
    combined = OUT / "combined_6group_poll_scores.csv"
    archive = OUT / "combined_all_249_poll_scores.csv"
    if combined.exists() and not archive.exists():
        save_csv(combined.name, all_rows, preserve=True)
    save_csv(archive.name, all_rows, preserve=True)
    save_csv("stage5_poll_scores_72.csv", new_rows, preserve=True)
    save_csv(combined.name, fair_rows)
    save_csv("paired11_plot_data.csv", plot_rows)
    stats_path = OUT / "combined_6group_poll_stats.json"
    stats_path.write_text(json.dumps(stats, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Never hash the previous revision of the manifest into the new revision.
    manifest_path = OUT / "combined_sha256.json"
    manifest = {
        p.name: {"size": p.stat().st_size, "sha256": sha256(p)}
        for p in sorted(OUT.iterdir()) if p.is_file() and p != manifest_path
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print("=== 6-GROUP PoLL SUMMARY (ALL DELIVERED, SENSITIVITY S06/D1=3) ===")
    for g in MAIN_6:
        s = all_sens[g]
        dstr = " ".join(f"{k}={v:.2f}" for k, v in s["dims"].items())
        print(f"{g:24s} n={s['n_seats']:2d} mean={s['mean_total']:5.2f} ± {s['sd_total']:4.2f} | {dstr}")
    print("\n=== 11-TASK TASK-LEVEL BOOTSTRAP DIFFS (ENHANCED MINUS COMPARATOR, 95% CI) ===")
    for k, v in paired_sens.items():
        print(f"  {k:38s} tasks={v['n_tasks']:2d} diff={v['mean_diff']:+6.2f} CI={v['ci95']}")
    print("\n=== 12-TASK RETRIEVAL COMPARISONS (TASK-LEVEL 95% CI) ===")
    for k, v in ret_sens.items():
        print(f"  {k:46s} tasks={v['n_tasks']:2d} diff={v['mean_diff']:+6.2f} CI={v['ci95']}")
    print("\n=== STRICT CHECK (EXCLUDING S06/deepseek, TASK-LEVEL EQUAL WEIGHT) ===")
    print("  enhanced_minus_retrieval_agent strict:", paired_strict["enhanced_minus_retrieval_agent"])
    print(f"\nKrippendorff alpha (ordinal, 6 groups): sens={alpha_sens}, strict={alpha_strict}")
    print(f"Exact 3-seat agreement: {exact_agree_sens}/{len(unit_map_sens)} ({100*exact_agree_sens/len(unit_map_sens):.1f}%)")
    print(f"ROC-AUC: unified_overall={stats['roc_auc_unified_overall_pass']}, H3={stats['roc_auc_h3_pass']}")


if __name__ == "__main__":
    main()
