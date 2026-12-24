# -*- coding: utf-8 -*-
"""Prepare, offline-mock, and run the 12-task x 5-group (59 delivered answers x 3 judges = 177 calls)
group-label-masked external PoLL evaluation for TIM Unified Benchmark V3.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import random
import re
import sys
import tempfile
from collections import Counter
from pathlib import Path
from unittest.mock import patch

# Capture judge API keys from host environment before run_benchmark_v3/offline sanitizes os.environ
_LIVE_CMD = __name__ == "__main__" and "run" in sys.argv[1:]
_JUDGE_KEYS = {k: os.environ.get(k) for k in ("DEEPSEEK_API_KEY", "ZAI_API_KEY", "MINIMAX_API_KEY")} if _LIVE_CMD else {}

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from experiments.tim_benchmark import runner
from experiments.tim_poll import poll
import run_benchmark_v3 as v3
from evaluator_v3 import thermal, viscosity

OUT_DIR = HERE / "stage4_poll_12x5"
PENDING = OUT_DIR / "authorization.pending.json"
APPROVED = OUT_DIR / "authorization.approved.json"
LIVE_DIR = OUT_DIR / "judge_runs" / "batch"

JUDGES_PATH = ROOT / "experiments/tim_poll/phase2g_protocol_alignment_2026-12-01/pilot_judges.json"
PROMPT_PATH = ROOT / "experiments/tim_poll/phase2f_natural_language/judge_prompt_zh.md"
SUBSET_12 = ("UG-01", "UG-02", "UG-05", "UG-08", "US-01", "US-02", "US-04", "US-06", "UP-01", "UP-02", "UP-04", "UP-07")
GROUPS_5 = ("qwen_direct", "qwen_source", "base_agent", "gpt41_direct", "enhanced_agent")
DIMENSIONS = tuple(f"D{i}" for i in range(1, 7))
JUDGES_SPEC = (
    ("deepseek", "deepseek-flash", "https://api.deepseek.com"),
    ("glm", "glm-5.2", "https://open.bigmodel.cn/api/paas/v4"),
    ("minimax", "MiniMax-M3", "https://api.minimax.cn/v1"),
)
EXTRA = (
    "补充复核要求：D1–D6 各写一行评分标题，例如「D1：4分」或「D1：未决」。"
    "随后用自然中文解释，引用答卷原句、配方数值或计算结果。使用同题公共参考核查配方口径、"
    "流变模型筛查、热模型计算和工序约束。语言流畅、篇幅、术语数量与引用数量本身不提高分数。"
    "请区分模型核算和实测性能，并核查专利依据是否具体可追溯。整体评价与最需改进事项另写。"
)
METHOD_HEADER = re.compile(
    r"(?im)^([ \t#*]*)(?:Bare(?:[ \t]+(?:LLM|V1|Model))?|Qwen[ \t]+Direct|GPT-?4\.1(?:[ \t]+Direct)?|"
    r"Source-only(?:[ \t]+V1)?|Source[ \t]+Retrieval|Base[ \t]+Agent|Enhanced[ \t]+Agent|"
    r"Full(?:[ \t]+(?:Agent|V1|1\.1\.0))?|增强组|增强智能体|基础智能体|纯模型)(?:[ \t]*[：:])?[ \t*]*$"
)
SCORE_LINE = re.compile(
    r"^[ \t#>*>-]*(D[1-6])(?:[ \t]*[^\d：:=\n]{0,24})?[：:=]"
    r"[ \t*]*(未决|[1-5](?:[ \t]*/[ \t]*5)?(?:[ \t]*分)?)(?=[ \t*]*(?:$|[，。；（(:：]|[–—-]))"
)


def locate_answers():
    s4 = HERE / "stage4_main"
    rseq = HERE / "stage4_autonomous_rerun" / "run_seq"
    main_rows = {(r["task"], r["group"]): r for r in csv.DictReader((s4 / "main_results.csv").open(encoding="utf-8-sig"))}
    rows = []
    for tid in SUBSET_12:
        for grp in GROUPS_5:
            if grp == "enhanced_agent":
                path = rseq / f"{tid}-enhanced_agent" / "answer.txt"
                if not path.is_file():
                    continue
                sha_hex = runner.file_hash(path)
                source_batch = "stage4_autonomous_rerun_run_seq"
            else:
                mr = main_rows.get((tid, grp))
                if not mr or mr["state"] != "DELIVERED":
                    continue
                path = s4 / mr["file"]
                if not path.is_file():
                    raise FileNotFoundError(f"Missing archived answer: {path}")
                sha_hex = runner.file_hash(path)
                if sha_hex != mr["sha256"]:
                    raise ValueError(f"Hash mismatch for {tid}-{grp}")
                source_batch = "stage4_main"
            if not path.read_bytes().strip():
                raise ValueError(f"Empty answer: {tid}-{grp}")
            rows.append({
                "slot": f"{tid}-{grp}",
                "task_id": tid,
                "condition": grp,
                "source_batch": source_batch,
                "source_answer_path": path.relative_to(ROOT).as_posix(),
                "source_answer_sha256": sha_hex,
            })
    if len(rows) != 59:
        raise ValueError(f"Expected 59 delivered answers on 12-task x 5-group subset, got {len(rows)}")
    return rows


def common_reference():
    bank = v3.load_tasks(False)
    result = {}
    for tid in SUBSET_12:
        c = bank[tid]
        h_um, r_bulk = thermal(c["thermal"])
        phi_cap_pct = 100.0 * c["pm"] * (1.0 - c["limit"] ** (-1.0 / (c["eta"] * c["pm"])))
        lines = [
            f"按理想加和体积核对总填料窗 {c['window']} vol%，批量基准 {c['total']} {c['basis']}"
            + (f"，A:B 质量比 {c['ratio']}:1。" if c.get("ratio") else "。"),
            f"题设流变筛查模型（φ_m={c['pm']}，[η]={c['eta']}，上限 η_r≤{c['limit']}）对应的最大允许填料体积分数上限为 {phi_cap_pct:.2f} vol%。",
            f"按题设导热率 {c['thermal']['k']} W/(m·K) 计算的面积归一化体相热阻参考值为 {r_bulk:.4f} mm²·K/W（上限 {c['thermal']['rmax']}），接触热阻未知。",
        ]
        if "fixed" in c["thermal"]:
            lines.append(f"固化垫片采用题设标称厚度 {c['thermal']['fixed']} μm（无挤压流计算）。")
        else:
            lines.append(f"等温牛顿恒力挤压流模型在该题设下的 BLT 参考值为 {h_um:.4f} μm（上限 {c['thermal']['hmax']}）。")
        lines.append("分阶段工序顺序、物料状态、限温及取向（若适用）以题面为准。以上仅为题设模型核算，非实测性能。")
        result[tid] = {
            "question": c["question"],
            "evidence": [{
                "source": "公开题设与模型参考",
                "locator": "配方口径、流变模型、热学输入与工序约束",
                "status": "AVAILABLE",
                "text": "\n".join(lines),
            }],
        }
    return result


def judges():
    panel = runner.read(JUDGES_PATH)["judges"]
    if tuple((row["id"], row["model"], row["base_url"]) for row in panel) != JUDGES_SPEC:
        raise ValueError("Judge identities or endpoints differ from the three-seat protocol")
    panel[0].update(
        currency="USD",
        input_per_million="0.30",
        output_per_million="1.20",
        route="Official DeepSeek direct, historical uncached USD reference",
    )
    return panel


def stored(path: Path, payload: bytes, *, write: bool):
    if write:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
    elif not path.is_file() or path.read_bytes() != payload:
        raise ValueError(f"Prepared artifact mismatch: {path.name}")


def prepare_all(*, write: bool = False):
    runner.verify_release()
    if write and (LIVE_DIR.exists() or APPROVED.exists()):
        raise ValueError("Prepared inputs are sealed by an existing live run or approval")
    source = locate_answers()
    context = common_reference()
    random.Random(20261215).shuffle(source)
    mapping, items = {}, []
    masked_lines = 0
    for idx, row in enumerate(source, 1):
        code = f"V{idx:02d}"
        raw = (ROOT / row["source_answer_path"]).read_bytes().decode("utf-8")
        blind, subs = METHOD_HEADER.subn(r"\1答卷", raw)
        masked_lines += subs
        path = OUT_DIR / "blind_answers" / f"{code}.txt"
        payload = blind.encode("utf-8")
        stored(path, payload, write=write)
        mapping[code] = {**row, "blind_sha256": poll.sha(payload), "masked_header_count": subs}
        items.append({
            "id": code,
            "task": row["task_id"],
            "source": {
                "kind": "markdown",
                "path": path.relative_to(ROOT).as_posix(),
                "answer_sha256": poll.sha(payload),
            },
        })
    for path, record in ((OUT_DIR / "opaque_key_map.json", mapping), (OUT_DIR / "common_reference_context.json", context)):
        stored(path, runner.encode(record), write=write)

    panel = judges()
    n_items = len(items)
    review_count = n_items * len(panel)
    max_cost = Counter()
    for judge in panel:
        max_cost[judge["currency"]] += n_items * poll.cost(judge, judge["max_input_tokens"], judge["max_output_tokens"])
    ceiling = {currency: str(max_cost[currency]) for currency in ("CNY", "USD")}

    base_prompt = poll.prompt()
    archived_prompt = PROMPT_PATH.read_bytes().decode("utf-8")
    if archived_prompt.split() != base_prompt.split():
        raise ValueError("PoLL prompt mismatch")
    with patch.object(poll, "prompt", return_value=base_prompt + "\n\n" + EXTRA):
        plan = poll.prepare({"judges": panel, "limits": {"requests": review_count, "budget": ceiling}},
                            {"tasks": context, "items": items}, root=ROOT)

    manifest = [{
        "seq": i,
        "opaque_id": job.item,
        "judge": job.judge["id"],
        "model": job.judge["model"],
        "endpoint": job.judge["base_url"] + "/chat/completions",
        "currency": job.judge["currency"],
        "request_sha256": poll.sha(job.body),
        "request_bytes": len(job.body),
        "reservation": str(job.reservation),
    } for i, job in enumerate(plan.jobs, 1)]
    preview = OUT_DIR / "request_manifest.json"
    stored(preview, runner.encode(manifest), write=write)

    scope = {
        "benchmark": "tim_unified_benchmark_v3_subset12_5groups_59_delivered",
        "subset_tasks": list(SUBSET_12),
        "conditions": list(GROUPS_5),
        "delivered_answers": n_items,
        "missing_slots": ["UG-01-enhanced_agent"],
        "judges": [j["model"] for j in panel],
        "requests_maximum": review_count,
        "requests_per_judge": n_items,
        "automatic_retries": 0,
        "worst_case_ceiling": ceiling,
        "expected_actual_cost_note": "Based on previous 144-call PoLL actuals (CNY 4.64 + USD 0.17), 177 calls expected actual ~CNY 5.7-7.5 + USD 0.21-0.28 (~RMB 7-10 total).",
        "judge_config_sha256": runner.file_hash(JUDGES_PATH),
        "runner_sha256": runner.file_hash(Path(__file__)),
        "opaque_key_map_sha256": runner.file_hash(OUT_DIR / "opaque_key_map.json"),
        "common_reference_context_sha256": runner.file_hash(OUT_DIR / "common_reference_context.json"),
        "request_manifest_sha256": runner.file_hash(preview),
        "dispatch_scope": poll.authorization_scope(plan, LIVE_DIR),
        "export_fields": [
            "public_task_question",
            "shared_public_model_reference",
            "candidate_answer_with_explicit_group_headers_masked",
        ],
    }
    pending = {
        "status": "PENDING_USER_AUTHORIZATION",
        "approved": False,
        "approval_reference": None,
        "authorized_request_count_now": 0,
        "automatic_retries": 0,
        "active_ceiling": None,
        "scope": scope,
        "scope_sha256": poll.sha(poll.wire(scope)),
    }
    stored(PENDING, runner.encode(pending), write=write)
    return pending, plan, mapping, masked_lines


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
        out[name] = (val, st, matches[0][1] if len(matches) == 1 else "")
    return out


def smoke():
    import httpx
    pending, plan, mapping, masked = prepare_all(write=False)
    sample_reply = "\n".join(f"D{i}：4分\n理由：依据题设与配方复算核验。" for i in range(1, 7))
    calls_ok = []

    def respond_ok(req: httpx.Request):
        body = json.loads(req.content)
        calls_ok.append(str(req.url))
        return httpx.Response(200, json={
            "id": f"mock-{len(calls_ok)}",
            "model": body["model"],
            "choices": [{"message": {"role": "assistant", "content": sample_reply}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1200, "completion_tokens": 300},
        })

    calls_503 = []

    def respond_503(req: httpx.Request):
        calls_503.append(str(req.url))
        return httpx.Response(503, json={"error": "unavailable"})

    with tempfile.TemporaryDirectory(dir=OUT_DIR) as tmp:
        mock_dir = Path(tmp) / "batch_ok"
        res = poll.run_mock(plan, mock_dir, httpx.MockTransport(respond_ok))
        assert len(calls_ok) == len(plan.jobs) == res["requests"] and not res.get("stop_reason"), res
        ex = extract_scores(sample_reply)
        assert all(ex[f"D{i}"][0] == "4" and ex[f"D{i}"][1] == "SCORE_EXTRACTED" for i in range(1, 7))

        mock_503 = Path(tmp) / "batch_503"
        res503 = poll.run_mock(plan, mock_503, httpx.MockTransport(respond_503))
        assert len(calls_503) == 1 and res503.get("stop_reason"), (res503, len(calls_503))

        existing_blocked = False
        try:
            poll.run_mock(plan, mock_503, httpx.MockTransport(respond_503))
        except FileExistsError:
            existing_blocked = True
        assert existing_blocked

    report = {
        "status": "OFFLINE_SMOKE_PASSED",
        "delivered_answers": len(mapping),
        "mock_judge_calls_completed": len(plan.jobs),
        "masked_header_lines": masked,
        "http_503_immediate_halt_verified": True,
        "duplicate_archive_refused": True,
        "score_extraction_verified": True,
        "worst_case_ceiling": pending["scope"]["worst_case_ceiling"],
        "scope_sha256": pending["scope_sha256"],
        "frozen_release_verified": "66/66",
        "real_api_calls": 0,
    }
    stored(OUT_DIR / "offline_smoke_report.json", runner.encode(report), write=True)
    print(json.dumps(report, ensure_ascii=False, indent=2))


def run_live():
    pending, plan, mapping, _ = prepare_all(write=False)
    if LIVE_DIR.exists():
        raise FileExistsError(f"Exclusive live directory already exists: {LIVE_DIR}")
    auth = runner.read(APPROVED)
    if (auth.get("approved") is not True
            or auth.get("scope") != pending["scope"]
            or auth.get("scope_sha256") != pending["scope_sha256"]
            or auth.get("authorized_request_count_now") != len(plan.jobs)
            or auth.get("automatic_retries") != 0):
        raise PermissionError("Invalid or mismatched approval for stage4_poll_12x5")
    LIVE_DIR.parent.mkdir(parents=True, exist_ok=True)
    dscope = pending["scope"]["dispatch_scope"]
    gate = {
        "approved": True,
        "approval_reference": auth["approval_reference"] + " / outer scope SHA-256 " + auth["scope_sha256"],
        "scope": dscope,
        "scope_sha256": poll.sha(poll.wire(dscope)),
    }
    for k, v in _JUDGE_KEYS.items():
        if v:
            os.environ[k] = v
    res = poll.run_live(plan, LIVE_DIR, gate)
    print(json.dumps({
        "requests": res.get("requests"),
        "stop_reason": res.get("stop_reason"),
        "cost": res.get("cost"),
    }, ensure_ascii=False, indent=2))
    if res.get("stop_reason"):
        sys.exit(2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("cmd", choices=["prepare", "smoke", "run"])
    cmd = parser.parse_args().cmd
    if cmd == "prepare":
        pending, plan, mapping, masked = prepare_all(write=True)
        print("PREPARED_OK:", len(mapping), "answers,", len(plan.jobs), "calls, ceiling:", pending["scope"]["worst_case_ceiling"], "scope:", pending["scope_sha256"][:16])
    elif cmd == "smoke":
        smoke()
    else:
        run_live()
