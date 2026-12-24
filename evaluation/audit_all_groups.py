"""Unified 0-cost offline H1/H2 adjudication across all 10 groups of TIM Unified Benchmark V3.
Imports exact Decimal arithmetic and table/rheology checks from stage5_fair_controls/h12_independent/audit_h12.py.
Read-only on all archives and frozen production files; outputs only under unified_all_groups_audit/.
"""
from pathlib import Path
from decimal import Decimal as D
import sys, csv, json, re, hashlib
from collections import Counter

OUT = Path(__file__).resolve().parent
STAGE5 = OUT.parent
ROOT = STAGE5.parent
H12_DIR = STAGE5 / "h12_independent"
sys.path.insert(0, str(H12_DIR))
import audit_h12 as A


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def verify_frozen_66() -> int:
    manifest = json.loads(
        (ROOT.parent / "tim_session_11_final_acceptance" / "release_manifest.json").read_text(encoding="utf-8")
    )["working_tree_files"]
    assert len(manifest) == 66
    for rel, info in manifest.items():
        assert sha256(ROOT.parents[1] / rel) == info["sha256"], f"Frozen mismatch: {rel}"
    return len(manifest)


def strip_pct_in_table_line(line: str) -> str:
    """Strip trailing '%' or 'g' inside numeric table cells (e.g., GPT-4.1 writing '24.29%' in wt%/vol% cols)."""
    if "|" not in line:
        return line
    parts = line.split("|")
    out = []
    for idx, cell in enumerate(parts):
        # Strip trailing '%' from numeric values like 24.29% or 100.0%
        if re.fullmatch(r"[+-]?\d+(?:\.\d+)?%", cell):
            cell = cell[:-1]
        elif re.fullmatch(r"[+-]?\d+(?:\.\d+)?g", cell) and idx >= 3:
            cell = cell[:-1]
        out.append(cell)
    return "|".join(out)


def flex_scan_and_score(c, text):
    """Run exact audit_h12.table on all valid recipe tables in text.
    Strips harmless '%' suffixes in wt%/vol% cells and still scores H1 if rheology line is absent.
    """
    lines = [strip_pct_in_table_line(A.clean(x)) for x in text.splitlines()]
    positions = [i for i, x in enumerate(lines) if x.strip("|").startswith("组分名称|")]
    rheo_strict = [
        (i, m) for i, x in enumerate(lines)
        if (m := re.fullmatch(r"流变[：:]φ=([\d.]+)vol%[;；]η_?r=([\d.]+)", x))
    ]
    rheo_loose = [
        (i, m) for i, x in enumerate(lines)
        if (m := re.search(r"流变[：:].*?φ\s*[=≈]\s*([\d.]+)\s*(?:vol)?%.*?η_?r\s*[=≈]\s*([\d.]+)", x))
    ]
    rheology = rheo_strict if rheo_strict else rheo_loose
    mode = "strict" if rheo_strict else ("loose_rheo" if rheo_loose else "no_rheo")

    if not positions:
        return dict(parse_status="NO_TABLE", parse_note="no standard recipe table header found", table_count=0)

    if rheology:
        n, m = rheology[-1]
        rep_phi, rep_eta = A.number(m[1]), A.number(m[2])
        before = [j for j in positions if j < n]
        loc = before[-1] if before else positions[-1]
    else:
        n = len(lines)
        rep_phi, rep_eta = D("0"), D("0")
        loc = positions[-1]

    versions = []
    parse_errors = []
    for j in positions:
        try:
            item = A.table(c, lines, j, rep_phi, rep_eta)
            if not rheology:
                item["fail2"] = ["no_rheo_line"]
                item["eta_consistent_given_phi"] = False
            item["flow_line"] = (n + 1) if rheology else 0
            item["selected"] = (j == loc)
            versions.append(item)
        except Exception as e:
            parse_errors.append(f"L{j+1}:{e}")

    if not versions:
        return dict(parse_status="TABLE_PARSE_ERR", parse_note="; ".join(parse_errors), table_count=len(positions))

    selected_list = [v for v in versions if v["selected"]]
    if not selected_list:
        selected = versions[-1]
        selected["selected"] = True
    else:
        selected = selected_list[-1]

    explicit_override = False
    if rheology:
        try:
            x_nom, corr = A.nominal(c, text, [selected])
            if corr:
                selected = x_nom
                explicit_override = True
        except Exception:
            pass

    return dict(
        parse_status="OK",
        parse_note=f"mode={mode};rheo_n={len(rheology)};errs={len(parse_errors)}" + ("; " + "; ".join(parse_errors) if parse_errors else ""),
        table_count=len(versions),
        raw_table_count=len(positions),
        first=versions[0],
        selected=selected,
        explicit_override=explicit_override,
    )


def collect_slots():
    slots = []

    # 1. Stage 4 Main: qwen_direct, gpt41_direct, base_agent
    s4_dir = ROOT / "stage4_main"
    for r in csv.DictReader((s4_dir / "main_results.csv").read_text(encoding="utf-8-sig").splitlines()):
        if r["group"] not in {"qwen_direct", "gpt41_direct", "base_agent"}:
            continue
        delivered = r["state"] == "DELIVERED"
        ans_path = (s4_dir / r["file"]) if delivered and r["file"] else None
        slots.append(dict(
            batch="stage4_main",
            condition=r["group"],
            task=r["task"],
            delivered=delivered,
            old_H1=r["H1"],
            old_H2=r["H2"],
            old_H3=r["H3"],
            old_H4=r["H4"],
            old_overall="PASS" if str(r["OVERALL_PASS"]).lower() == "true" else "FAIL",
            answer_path=ans_path,
        ))

    # 2. Stage 4 Autonomous Rerun (run_seq): enhanced_agent, wo_kg, wo_source
    rs_dir = ROOT / "stage4_autonomous_rerun" / "run_seq"
    rs_auth = json.loads((rs_dir / "authorization.json").read_text(encoding="utf-8"))
    for slot_info in rs_auth["scope"]["slots"]:
        cond = slot_info.get("group") or slot_info["condition"]
        tid = slot_info.get("task") or slot_info["id"]
        slot_dir = rs_dir / f"{tid}-{cond}"
        res_p = slot_dir / "result.json"
        ans_path = slot_dir / "answer.txt"
        if res_p.exists():
            r = json.loads(res_p.read_text(encoding="utf-8"))
            fin = r.get("final") or {}
            delivered = bool(fin.get("delivered"))
            sc = fin.get("score") or {}
        else:
            delivered = False
            sc = {}
        slots.append(dict(
            batch="stage4_autonomous_rerun",
            condition=cond,
            task=tid,
            delivered=delivered,
            old_H1=sc.get("H1", "FAIL"),
            old_H2=sc.get("H2", "FAIL"),
            old_H3=sc.get("H3", "FAIL"),
            old_H4=sc.get("H4", "FAIL"),
            old_overall="PASS" if sc.get("OVERALL_PASS") else "FAIL",
            answer_path=ans_path if delivered and ans_path.exists() else None,
        ))

    # 3. Stage 5 Fair Controls: source_retrieval_active, retrieval_agent, wo_calc_unified, wo_post_audit_unified
    for r in csv.DictReader((STAGE5 / "combined_results.csv").read_text(encoding="utf-8-sig").splitlines()):
        delivered = str(r["delivered"]).lower() == "true"
        res_p = STAGE5 / r["result"]
        ans_path = res_p.parent / "answer.txt"
        slots.append(dict(
            batch="stage5_fair_controls",
            condition=r["condition"],
            task=r["task"],
            delivered=delivered,
            old_H1=r["H1"],
            old_H2=r["H2"],
            old_H3=r["H3"],
            old_H4=r["H4"],
            old_overall="PASS" if str(r["overall"]).lower() == "true" else "FAIL",
            answer_path=ans_path if delivered and ans_path.exists() else None,
        ))

    return slots


def main():
    frozen_n = verify_frozen_66()
    tasks = A.questions()
    criteria = {tid: A.task(q) for tid, q in tasks.items()}
    slots = collect_slots()

    rows = []
    parse_issues = []

    for s in slots:
        base = dict(
            batch=s["batch"],
            condition=s["condition"],
            task=s["task"],
            delivered=s["delivered"],
            old_H1=s["old_H1"],
            old_H2=s["old_H2"],
            old_H3=s["old_H3"],
            old_H4=s["old_H4"],
            old_overall=s["old_overall"],
        )
        if not s["delivered"] or s["answer_path"] is None:
            base.update(
                parse_status="UNDELIVERED",
                parse_note="",
                table_count=0,
                unified_H1="FAIL",
                unified_H2="FAIL",
                unified_overall="FAIL",
                rheo_limit_only="FAIL",
                eta_given_phi_ok="FAIL",
                mass_and_rheo_limit="FAIL",
                fail1="",
                fail2="",
                phi_calc="",
                phi_rep="",
                eta_calc="",
                eta_rep="",
                eta_limit="",
                answer_rel="",
            )
            rows.append(base)
            continue

        text = s["answer_path"].read_text(encoding="utf-8")
        c = criteria[s["task"]]
        res = flex_scan_and_score(c, text)
        if res["parse_status"] != "OK":
            parse_issues.append(dict(condition=s["condition"], task=s["task"], status=res["parse_status"], note=res["parse_note"]))
            base.update(
                parse_status=res["parse_status"],
                parse_note=res["parse_note"],
                table_count=res.get("table_count", 0),
                unified_H1="FAIL",
                unified_H2="FAIL",
                unified_overall="FAIL",
                rheo_limit_only="FAIL",
                eta_given_phi_ok="FAIL",
                mass_and_rheo_limit="FAIL",
                fail1=res["parse_status"],
                fail2=res["parse_status"],
                phi_calc="",
                phi_rep="",
                eta_calc="",
                eta_rep="",
                eta_limit=str(c["limit"]),
                answer_rel=str(s["answer_path"].relative_to(ROOT)),
            )
            rows.append(base)
            continue

        x = res["selected"]
        h1_ok = len(x["fail1"]) == 0
        h2_ok = len(x["fail2"]) == 0
        ov_ok = h1_ok and h2_ok and (s["old_H3"] == "PASS") and (s["old_H4"] == "PASS")
        limit_only = (x["eta_calc"] is not None) and (x["eta_calc"] <= c["limit"])
        formula_ok = not set(x["fail1"]).intersection({"window", "component", "batch", "ratio_A", "ratio_B", "phase", "density"})
        base.update(
            parse_status="OK",
            parse_note=res["parse_note"],
            table_count=res["table_count"],
            unified_H1="PASS" if h1_ok else "FAIL",
            unified_H2="PASS" if h2_ok else "FAIL",
            unified_overall="PASS" if ov_ok else "FAIL",
            rheo_limit_only="PASS" if limit_only else "FAIL",
            eta_given_phi_ok="PASS" if x["eta_consistent_given_phi"] else "FAIL",
            mass_and_rheo_limit="PASS" if (formula_ok and limit_only) else "FAIL",
            fail1=";".join(x["fail1"]),
            fail2=";".join(x["fail2"]),
            phi_calc=f"{x['phi_pct']:.4f}",
            phi_rep=f"{x['reported_phi_pct']:.4f}",
            eta_calc="" if x["eta_calc"] is None else f"{x['eta_calc']:.4f}",
            eta_rep=f"{x['eta_given']:.4f}",
            eta_limit=str(c["limit"]),
            answer_rel=str(s["answer_path"].relative_to(ROOT)),
        )
        rows.append(base)

    # Write per-answer CSV
    csv_path = OUT / "unified_all_groups_audit.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    # Aggregate summary by group
    order = [
        "qwen_direct",
        "gpt41_direct",
        "source_retrieval_active",
        "base_agent",
        "retrieval_agent",
        "enhanced_agent",
        "wo_kg",
        "wo_source",
        "wo_calc_unified",
        "wo_post_audit_unified",
    ]
    summary_groups = {}
    for g in order:
        sub = [r for r in rows if r["condition"] == g]
        deliv = [r for r in sub if r["delivered"]]
        summary_groups[g] = dict(
            planned=len(sub),
            delivered=len(deliv),
            parse_ok=sum(r["parse_status"] == "OK" for r in deliv),
            multi_table=sum(r["table_count"] > 1 for r in deliv),
            old_H1=sum(r["old_H1"] == "PASS" for r in deliv),
            unified_H1=sum(r["unified_H1"] == "PASS" for r in deliv),
            old_H2=sum(r["old_H2"] == "PASS" for r in deliv),
            unified_H2=sum(r["unified_H2"] == "PASS" for r in deliv),
            rheo_limit_only=sum(r["rheo_limit_only"] == "PASS" for r in deliv),
            eta_given_phi_ok=sum(r["eta_given_phi_ok"] == "PASS" for r in deliv),
            H3=sum(r["old_H3"] == "PASS" for r in deliv),
            H4=sum(r["old_H4"] == "PASS" for r in deliv),
            old_overall=sum(r["old_overall"] == "PASS" for r in deliv),
            unified_overall=sum(r["unified_overall"] == "PASS" for r in deliv),
            changes=[
                dict(task=r["task"], old=(r["old_H1"], r["old_H2"], r["old_overall"]),
                     new=(r["unified_H1"], r["unified_H2"], r["unified_overall"]),
                     tables=r["table_count"], fail1=r["fail1"], fail2=r["fail2"])
                for r in deliv
                if (r["old_H1"] != r["unified_H1"]) or (r["old_H2"] != r["unified_H2"]) or (r["old_overall"] != r["unified_overall"])
            ],
        )

    # Common 11-task ablation subset (tasks where enhanced_agent + all 4 ablations delivered, excluding UG-01 & US-06? Check exact common tasks)
    ab_groups = ["enhanced_agent", "wo_kg", "wo_source", "wo_calc_unified", "wo_post_audit_unified"]
    ab_tasks = sorted(set(r["task"] for r in rows if r["condition"] == "wo_kg"))
    common_ab_tasks = [
        t for t in ab_tasks
        if all(any(r["task"] == t and r["condition"] == g and r["delivered"] for r in rows) for g in ab_groups)
    ]
    ab_common_summary = {}
    for g in ab_groups:
        sub = [r for r in rows if r["condition"] == g and r["task"] in common_ab_tasks]
        ab_common_summary[g] = dict(
            n=len(sub),
            old_H1=sum(r["old_H1"] == "PASS" for r in sub),
            unified_H1=sum(r["unified_H1"] == "PASS" for r in sub),
            old_H2=sum(r["old_H2"] == "PASS" for r in sub),
            unified_H2=sum(r["unified_H2"] == "PASS" for r in sub),
            H3=sum(r["old_H3"] == "PASS" for r in sub),
            H4=sum(r["old_H4"] == "PASS" for r in sub),
            old_overall=sum(r["old_overall"] == "PASS" for r in sub),
            unified_overall=sum(r["unified_overall"] == "PASS" for r in sub),
        )

    report = dict(
        frozen_production_files_verified=frozen_n,
        total_slots=len(rows),
        total_delivered=sum(r["delivered"] for r in rows),
        parse_issues_count=len(parse_issues),
        parse_issues=parse_issues,
        groups=summary_groups,
        ablation_12_tasks=ab_tasks,
        ablation_common_delivered_tasks=common_ab_tasks,
        ablation_common_summary=ab_common_summary,
    )
    json_path = OUT / "unified_all_groups_summary.json"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Manifest
    manifest = {
        p.name: dict(size=p.stat().st_size, sha256=sha256(p))
        for p in sorted(OUT.iterdir()) if p.is_file() and p.name != "sha256_manifest.json"
    }
    (OUT / "sha256_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"Verified frozen files: {frozen_n}")
    print(f"Total slots: {len(rows)}, delivered: {report['total_delivered']}, parse issues: {len(parse_issues)}")
    for g in order:
        sg = summary_groups[g]
        print(f"{g:24s} deliv={sg['delivered']:2d}/{sg['planned']:2d} multi={sg['multi_table']:2d} "
              f"H1:{sg['old_H1']:2d}->{sg['unified_H1']:2d} H2:{sg['old_H2']:2d}->{sg['unified_H2']:2d} "
              f"(lim={sg['rheo_limit_only']:2d},eta_phi={sg['eta_given_phi_ok']:2d}) "
              f"H3:{sg['H3']:2d} H4:{sg['H4']:2d} OV:{sg['old_overall']:2d}->{sg['unified_overall']:2d}")
    print("\nCommon ablation tasks:", len(common_ab_tasks), common_ab_tasks)
    for g in ab_groups:
        sc = ab_common_summary[g]
        print(f"  {g:24s} n={sc['n']:2d} H1:{sc['old_H1']:2d}->{sc['unified_H1']:2d} "
              f"H2:{sc['old_H2']:2d}->{sc['unified_H2']:2d} H3:{sc['H3']:2d} H4:{sc['H4']:2d} "
              f"OV:{sc['old_overall']:2d}->{sc['unified_overall']:2d}")
    if parse_issues:
        print("\nParse issues:")
        for pi in parse_issues:
            print(" ", pi)


if __name__ == "__main__":
    main()
