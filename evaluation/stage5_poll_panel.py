# -*- coding: utf-8 -*-
"""Prepare, offline-mock, and run the 12-task x 2-group (24 delivered answers x 3 judges = 72 calls)
group-label-masked external PoLL evaluation for Stage 5 fair controls (source_retrieval_active, retrieval_agent).
Uses the exact same 12 tasks, shared public reference context, rubric, judges, and endpoints as stage4_poll_12x5.
"""
from __future__ import annotations

import argparse
import csv
from decimal import Decimal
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
_LIVE_CMD = __name__ == "__main__" and sys.argv[1:] == ["run"]
_JUDGE_KEYS = {k: os.environ.get(k) for k in ("DEEPSEEK_API_KEY", "ZAI_API_KEY", "MINIMAX_API_KEY")} if _LIVE_CMD else {}

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import offline  # isolate the process before loading third-party dependencies
from experiments.tim_benchmark import runner
from experiments.tim_poll import poll
import run_benchmark_v3 as v3
from evaluator_v3 import thermal

OUT_DIR = HERE / "stage5_poll_12x2"
PENDING = OUT_DIR / "authorization.pending.json"
APPROVED = OUT_DIR / "authorization.approved.json"
LIVE_DIR = OUT_DIR / "judge_runs" / "batch"

JUDGES_PATH = ROOT / "experiments/tim_poll/phase2g_protocol_alignment_2026-12-01/pilot_judges.json"
PROMPT_PATH = ROOT / "experiments/tim_poll/phase2f_natural_language/judge_prompt_zh.md"
SUBSET_12 = ("UG-01", "UG-02", "UG-05", "UG-08", "US-01", "US-02", "US-04", "US-06", "UP-01", "UP-02", "UP-04", "UP-07")
GROUPS_2 = ("source_retrieval_active", "retrieval_agent")
PRIOR = HERE / "stage4_poll_12x5"
CEILING = {"CNY": "13.1845632", "USD": "0.4087296"}
APPROVAL_STATUS = "APPROVED_STAGE5_POLL_72"
ORIGINAL_MANIFEST = "e728546806d275c09c837c6c3c23b626e9df24baf0a2de57bb8b1e059d376987"
SOURCE_INDEX = "83fbc089ce6862a5f0d7e517d30c88d6e9bdf96d556bfb829bd47964dc3e0a31"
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
    r"Source-only(?:[ \t]+V1)?|Source[ \t]+Retrieval|Base[ \t]+Agent|Retrieval[ \t]+Agent|Enhanced[ \t]+Agent|"
    r"Full(?:[ \t]+(?:Agent|V1|1\.1\.0))?|增强组|增强智能体|基础智能体|检索智能体|原文检索组|纯模型)(?:[ \t]*[：:])?[ \t*]*$"
)
SCORE_LINE = re.compile(
    r"^[ \t#>*>-]*(D[1-6])(?:[ \t]*[^\d：:=\n]{0,24})?[：:=]"
    r"[ \t*]*(未决|[1-5](?:[ \t]*/[ \t]*5)?(?:[ \t]*分)?)(?=[ \t*]*(?:$|[，。；（(:：]|[–—-]))"
)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def locate_answers():
    s5 = HERE / "stage5_fair_controls"
    index = s5 / "combined_results.csv"
    require(runner.file_hash(index) == SOURCE_INDEX, "Source index changed")
    with index.open(encoding="utf-8-sig", newline="") as f:
        records = list(csv.DictReader(f))
    s5_rows = {(r["task"], r["condition"]): r for r in records}
    require(len(s5_rows) == len(records) == 72, "Duplicate or missing source slots")
    rows = []
    for tid in SUBSET_12:
        for grp in GROUPS_2:
            mr = s5_rows.get((tid, grp))
            if not mr or str(mr["delivered"]).lower() != "true":
                raise ValueError(f"Expected delivered Stage 5 answer for {tid}-{grp}")
            res_path = s5 / mr["result"]
            path = res_path.parent / "answer.txt"
            if not path.is_file():
                raise FileNotFoundError(f"Missing archived answer: {path}")
            sha_hex = runner.file_hash(path)
            result = runner.read(res_path)
            archive = s5 / "run" / res_path.parent.name if result.get("review_only") else res_path.parent
            accepted = result["revisions"] and result["revisions"][0]["accepted"]
            candidate = runner.read(archive / ("candidate1.json" if accepted else "candidate0.json"))
            expected_group = dict(zip(GROUPS_2, ("qwen_source", "base_agent")))[grp]
            require(result["task"] == tid and result["group"] == expected_group
                    and result["final"]["delivered"] is True and result["answer_sha256"] == sha_hex
                    and result["final"]["answer"] == candidate["raw_answer"] == path.read_bytes().decode(),
                    "Selected candidate or answer identity mismatch")
            if sha_hex != mr["answer_sha256"]:
                raise ValueError(f"Hash mismatch for {tid}-{grp}")
            if not path.read_bytes().strip():
                raise ValueError(f"Empty answer: {tid}-{grp}")
            rows.append({
                "slot": f"{tid}-{grp}",
                "task_id": tid,
                "condition": grp,
                "source_batch": "stage5_fair_controls",
                "source_answer_path": path.relative_to(ROOT).as_posix(),
                "source_answer_sha256": sha_hex,
            })
    if len(rows) != 24:
        raise ValueError(f"Expected 24 delivered answers on 12-task x 2-group subset, got {len(rows)}")
    require(len({r["source_answer_sha256"] for r in rows}) == 24, "Duplicate candidate answer")
    return rows


def common_reference():
    # Verify byte-identical shared reference context with stage4_poll_12x5
    ref4_path = HERE / "stage4_poll_12x5" / "common_reference_context.json"
    ref4 = json.loads(ref4_path.read_text(encoding="utf-8"))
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
    if result != ref4:
        raise ValueError("Common reference context differs from stage4_poll_12x5!")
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
    random.Random(20261216).shuffle(source)
    mapping, items = {}, []
    masked_lines = 0
    for idx, row in enumerate(source, 1):
        code = f"S{idx:02d}"
        raw = (ROOT / row["source_answer_path"]).read_bytes().decode("utf-8")
        blind, subs = METHOD_HEADER.subn(r"\1答卷", raw)
        require(not re.search(r"(?i)source_retrieval_active|retrieval_agent|qwen|gpt-?4\.1|"
                              r"(?:base|enhanced|retrieval)[ _-]agent|检索智能体|原文检索组|[a-z]:[\\/]|"
                              r"stage5_fair_controls|authorization\s*:|sk-[\w-]{16,}", blind),
                "Potential group, path or sensitive marker in candidate " + code)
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
    require(ceiling == CEILING and review_count == 72, "Review count or budget drift")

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
    require(poll.sha(runner.encode(manifest)) == ORIGINAL_MANIFEST, "Review requests changed")
    history = compare_history(plan, mapping)
    stored(preview, runner.encode(manifest), write=write)

    scope = {
        "benchmark": "tim_unified_benchmark_v3_subset12_stage5_2groups_24_delivered",
        "subset_tasks": list(SUBSET_12),
        "conditions": list(GROUPS_2),
        "delivered_answers": n_items,
        "missing_slots": [],
        "judges": [j["model"] for j in panel],
        "requests_maximum": review_count,
        "requests_per_judge": n_items,
        "automatic_retries": 0,
        "worst_case_ceiling": ceiling,
        "expected_actual_cost_note": "Based on 177-call stage4_poll_12x5 actuals (CNY 6.02 + USD 0.22), 72 calls expected actual ~CNY 2.4-3.0 + USD 0.09-0.12 (~RMB 3.0-3.8 total).",
        "judge_config_sha256": runner.file_hash(JUDGES_PATH),
        "runner_sha256": runner.file_hash(Path(__file__)),
        "prior_protocol": history,
        "source_index_sha256": SOURCE_INDEX,
        "approval_status_required": APPROVAL_STATUS,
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


def compare_history(plan, mapping):
    """Compare real successful requests, including resumed seats, omitting only the answer."""
    previous = runner.read(PRIOR / "opaque_key_map.json")
    prior_scope = runner.read(PRIOR / "authorization.approved.json")["scope"]
    require(prior_scope["dispatch_scope"]["plan"]["config"]["judges"] == judges()
            and prior_scope["opaque_key_map_sha256"] == runner.file_hash(PRIOR / "opaque_key_map.json")
            and (OUT_DIR / "common_reference_context.json").read_bytes()
            == (PRIOR / "common_reference_context.json").read_bytes(), "History mismatch")
    require(not {v["source_answer_sha256"] for v in previous.values()} &
            {v["source_answer_sha256"] for v in mapping.values()}, "Already evaluated answer")
    with (PRIOR / "poll_combined_scores.csv").open(encoding="utf-8-sig", newline="") as f:
        scores = list(csv.DictReader(f))
    old = {(r["opaque_id"], r["judge"]): r for r in scores}
    require(len(old) == len(scores) == 177 and len(previous) == 59, "Prior coverage")
    templates = {}
    for job in plan.jobs:
        tid = mapping[job.item]["task_id"]
        body = json.loads(job.body)
        payload = json.loads(body["messages"][1]["content"])
        require(set(payload) == {"user_request", "reference_evidence", "candidate_answer"}
                and payload["candidate_answer"] == job.answer, "Unexpected data transfer")
        key = tid, job.judge["id"]
        payload.pop("candidate_answer")
        body["messages"][1]["content"] = payload
        require(templates.setdefault(key, body) == body, "Context differs across conditions")
    seen = set()
    for f in sorted((PRIOR / "judge_runs").glob("*/calls/*/*/receipt.json")):
        receipt = runner.read(f)
        if receipt["status"] != "OK":
            continue
        key = receipt["item"], receipt["judge"]
        require(key in old and key not in seen, "Unexpected or duplicate historical review")
        seen.add(key)
        row = old[key]
        prior_item = previous[key[0]]
        require((row["task_id"], row["group"]) == (prior_item["task_id"], prior_item["condition"]),
                "Historical pairing mismatch")
        for name, field in [("request.json", "request_sha256"), ("response.raw", "response_sha256"),
                            ("review.txt", "text_sha256")]:
            require(runner.file_hash(f.parent / name) == receipt[field], "Historical receipt mismatch")
        body = runner.read(f.parent / "request.json")
        content = json.loads(body["messages"][1]["content"])
        require(poll.sha(content.pop("candidate_answer").encode()) == prior_item["blind_sha256"],
                "Historical candidate mismatch")
        body["messages"][1]["content"] = content
        endpoints = {j[0]: j[2] + "/chat/completions" for j in JUDGES_SPEC}
        require(templates[row["task_id"], key[1]] == body and receipt["endpoint"] == endpoints[key[1]],
                "Protocol or model parameter mismatch")
        parsed = extract_scores((f.parent / "review.txt").read_text(encoding="utf8"))
        require(all(parsed[k][1] == "SCORE_EXTRACTED" and parsed[k][0] == row[k] for k in DIMENSIONS)
                and sum(int(row[k]) for k in DIMENSIONS) == int(row["total"]), "Historical score mismatch")
    require(seen == set(old), "Historical seats missing")
    groups = ("qwen_direct", "gpt41_direct", "base_agent", "enhanced_agent", *GROUPS_2)
    panel = {k: {x["task_id"] for x in [*previous.values(), *mapping.values()] if x["condition"] == k}
             for k in groups}
    require(all(v == set(SUBSET_12) - ({"UG-01"} if k == "enhanced_agent" else set())
                for k, v in panel.items()), "Task set mismatch")
    return {"verified_prior_seats":len(seen), "score_fields":len(seen)*6,
            "comparison_groups":list(groups), "legacy_group_separate":"qwen_source",
            "paired_tasks":sorted(set.intersection(*panel.values())),
            "missing_historical_slot":"UG-01/enhanced_agent",
            "prior_scores_sha256":runner.file_hash(PRIOR / "poll_combined_scores.csv")}


def validate_approval(auth, pending, plan):
    reference = auth.get("approval_reference")
    if not (auth.get("approved") is True and auth.get("status") == APPROVAL_STATUS
            and isinstance(reference, str) and reference.strip()
            and type(auth.get("authorized_request_count_now")) is int
            and auth["authorized_request_count_now"] == len(plan.jobs) == 72
            and type(auth.get("automatic_retries")) is int and auth["automatic_retries"] == 0
            and auth.get("active_ceiling") == pending["scope"]["worst_case_ceiling"] == CEILING
            and auth.get("scope") == pending["scope"]
            and auth.get("scope_sha256") == pending["scope_sha256"] == poll.sha(poll.wire(auth["scope"]))
            and auth["scope"]["dispatch_scope"] == poll.authorization_scope(plan, LIVE_DIR)):
        raise PermissionError("Missing or invalid approval for this exact 72-request panel")


def check_reviews(plan, directory):
    """Audit the actual stored responses. Never retry or fill missing scores."""
    import httpx
    counts = Counter()
    exceptions = []
    for job in plan.jobs:
        path = directory / "calls" / job.item / job.judge["id"]
        receipt = runner.read(path / "receipt.json")
        raw = (path / "response.raw").read_bytes()
        require(receipt["item"] == job.item and receipt["judge"] == job.judge["id"]
                and receipt["request_sha256"] == poll.sha(job.body) == runner.file_hash(path / "request.json")
                and receipt["response_sha256"] == poll.sha(raw)
                and receipt["endpoint"] == job.judge["base_url"] + "/chat/completions",
                "Receipt or content mismatch")
        status, usage, text, _, _ = poll.interpret(httpx.Response(receipt["http_status"],content=raw), job)
        require(receipt["status"] == status == "OK" and usage is not None
                and (path / "review.txt").read_bytes() == text.encode()
                and receipt["text_sha256"] == poll.sha(text.encode()), "Response verification failed")
        for key, (_, state, _) in extract_scores(text).items():
            counts[state] += 1
            if state != "SCORE_EXTRACTED":
                exceptions.append([job.item, job.judge["id"], key, state])
    report = {"requests":len(plan.jobs), "field_counts":dict(counts), "exceptions":exceptions,
              "all_numeric":counts["SCORE_EXTRACTED"] == 432 and not exceptions}
    with (directory / "score_coverage.json").open("xb") as f:
        f.write(runner.encode(report))
    return report


def smoke():
    import httpx
    pending, plan, mapping, masked = prepare_all(write=False)
    # In-memory test fixture only. No approval file and no live adapter.
    sample_auth = dict(pending, status=APPROVAL_STATUS, approved=True, approval_reference="OFFLINE_TEST",
                       authorized_request_count_now=72, active_ceiling=dict(CEILING))
    validate_approval(sample_auth, pending, plan)
    invalid = [pending, *[dict(sample_auth, **change) for change in (
        {"approved":False}, {"status":"PENDING_USER_AUTHORIZATION"}, {"approval_reference":" "},
        {"authorized_request_count_now":71}, {"authorized_request_count_now":73}, {"automatic_retries":1},
        {"active_ceiling":None}, {"active_ceiling":dict(CEILING,CNY="0")},
        {"active_ceiling":dict(CEILING,USD="0")}, {"scope_sha256":"0"*64},
        {"scope":dict(pending["scope"],conditions=["another_group"])})]]
    for fake in invalid:
        try:
            validate_approval(fake, pending, plan)
        except PermissionError:
            continue
        raise ValueError("Invalid authorization passed offline gate")
    check_parser = extract_scores("D1：2分\nD2：未决\nD3：2分\nD3：5分\nD4：4.5分\nD5：3/5")
    require([check_parser[k][1] for k in DIMENSIONS] ==
            ["SCORE_EXTRACTED","ABSTAINED","CONFLICT","MISSING","SCORE_EXTRACTED","MISSING"],
            "Parser must not impute incomplete scores")
    expected = runner.read(OUT_DIR / "request_manifest.json")
    require(Counter(j["model"] for j in expected) == Counter({j[1]:24 for j in JUDGES_SPEC}),
            "Seat count mismatch")
    for currency, value in CEILING.items():
        require(sum(Decimal(j["reservation"]) for j in expected if j["currency"] == currency)
                == Decimal(value), "Request-level budget mismatch")
    sample_reply = "\n".join(f"D{i}：4分\n理由：依据题设与配方复算核验。" for i in range(1, 7))
    calls_ok = []

    def respond_ok(req: httpx.Request):
        body = json.loads(req.content)
        target = expected[len(calls_ok)]
        require(str(req.url) == target["endpoint"] and poll.sha(req.content) == target["request_sha256"]
                and body["model"] == target["model"], "Unexpected Mock request")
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
        require(len(calls_ok) == len(plan.jobs) == res["requests"] == 72 and not res.get("stop_reason"),
                "Incomplete mock dispatch")
        coverage = check_reviews(plan, mock_dir)
        require(coverage["all_numeric"] and all(extract_scores(sample_reply)[k][0]=="4"
                                               for k in DIMENSIONS), "Mock scores")

        mock_503 = Path(tmp) / "batch_503"
        res503 = poll.run_mock(plan, mock_503, httpx.MockTransport(respond_503))
        require(len(calls_503) == 1 and res503.get("stop_reason"), "HTTP failure did not stop batch")

        existing_blocked = False
        try:
            poll.run_mock(plan, mock_503, httpx.MockTransport(respond_503))
        except FileExistsError:
            existing_blocked = True
        require(existing_blocked and len(calls_503)==1, "Duplicate archive accepted")
        for label, reason in (("usage","UNRECONCILED_USAGE"), ("over","REPORTED_USAGE_EXCEEDS_LIMIT"),
                              ("truncated","TRUNCATED"), ("model","MODEL_MISMATCH")):
            def broken(req):
                reply = json.loads(respond_ok(req).content)
                if label == "usage":
                    del reply["usage"]
                elif label == "over":
                    reply["usage"]["prompt_tokens"] = 32769
                elif label == "truncated":
                    reply["choices"][0]["finish_reason"] = "length"
                else:
                    reply["model"] = "wrong-model"
                return httpx.Response(200, json=reply)
            calls_ok.clear()
            failure = poll.run_mock(plan, Path(tmp) / label, httpx.MockTransport(broken))
            require(len(calls_ok)==failure["requests"]==1 and failure["stop_reason"]==reason, "Stop: "+label)

    with (HERE / "stage5_fair_controls/combined_results.csv").open(encoding="utf-8-sig", newline="") as f:
        rows = [r for r in csv.DictReader(f) if r["task"] in SUBSET_12 and r["condition"] in GROUPS_2]
    report = {
        "status": "OFFLINE_SMOKE_PASSED",
        "delivered_answers": len(mapping),
        "mock_judge_calls_completed": len(plan.jobs),
        "masked_header_lines": masked,
        "common_reference_identical_to_stage4": True,
        "http_503_immediate_halt_verified": True,
        "duplicate_archive_refused": True,
        "score_extraction_verified": True,
        "mock_dimension_fields": coverage["field_counts"]["SCORE_EXTRACTED"],
        "source_visible_answers":sum(r["source_visible"]=="True" for r in rows),
        "kg_hit_not_visible_retrieval_agent":sorted(r["task"] for r in rows
             if r["condition"]=="retrieval_agent" and r["kg_hit"]=="True" and r["kg_visible"]=="False"),
        "invalid_authorizations_rejected": len(invalid),
        "additional_stop_checks": ["missing_usage","input_limit","truncation","model_mismatch"],
        "request_manifest_sha256": ORIGINAL_MANIFEST,
        "prior_protocol": pending["scope"]["prior_protocol"],
        "blindness": "Explicit group labels hidden. Tool citations retained.",
        "worst_case_ceiling": pending["scope"]["worst_case_ceiling"],
        "scope_sha256": pending["scope_sha256"],
        "frozen_release_verified": f"{offline.frozen()}/66",
        "real_api_calls": 0,
    }
    stored(OUT_DIR / "offline_smoke_report.json", runner.encode(report), write=True)
    print(json.dumps(report, ensure_ascii=False, indent=2))


def run_live():
    pending, plan, mapping, _ = prepare_all(write=False)
    if LIVE_DIR.exists():
        raise FileExistsError(f"Exclusive live directory already exists: {LIVE_DIR}")
    auth = runner.read(APPROVED)
    validate_approval(auth, pending, plan)
    report = runner.read(OUT_DIR / "offline_smoke_report.json")
    require(report["status"] == "OFFLINE_SMOKE_PASSED" and report["scope_sha256"] == pending["scope_sha256"]
            and report["real_api_calls"] == 0, "Offline verification missing for this scope")
    LIVE_DIR.parent.mkdir(parents=True, exist_ok=True)
    dscope = pending["scope"]["dispatch_scope"]
    gate = {
        "approved": True,
        "approval_reference": auth["approval_reference"] + " / outer scope SHA-256 " + auth["scope_sha256"],
        "scope": dscope,
        "scope_sha256": poll.sha(poll.wire(dscope)),
    }
    require(_LIVE_CMD and all(_JUDGE_KEYS.values()), "Explicit live CLI and three configured keys required")
    try:
        os.environ.update(_JUDGE_KEYS)
        res = poll.run_live(plan, LIVE_DIR, gate)
    finally:
        for k in _JUDGE_KEYS:
            os.environ.pop(k, None)
        _JUDGE_KEYS.clear()
    print(json.dumps({
        "requests": res.get("requests"),
        "stop_reason": res.get("stop_reason"),
        "charges": res.get("charges"),
    }, ensure_ascii=False, indent=2))
    if res.get("stop_reason") or res["requests"] != 72:
        sys.exit(2)
    coverage = check_reviews(plan, LIVE_DIR)
    print(json.dumps(coverage, ensure_ascii=False))
    if not coverage["all_numeric"]:
        sys.exit(3)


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
