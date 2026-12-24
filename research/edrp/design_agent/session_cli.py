"""Command-line access to TIM discussion sessions."""

import argparse
import json
from pathlib import Path

from .natural_session import NaturalSession, context_hash
from .session_storage import SessionStoreError
from .session_transport import SessionTransportError, open_session_transport, session_scope
from .tools import ROOT


DEFAULT_DB = ROOT / "runs" / "tim" / "sessions.sqlite"


def _project_path(path):
    resolved = Path(path).resolve()
    if ROOT not in resolved.parents:
        raise ValueError(f"记录路径必须位于项目内 {ROOT}")
    return resolved


def _print(result, as_json=False):
    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        return
    if "candidate" in result:
        print(f'会话 {result["session"]} · 候选 {result["candidate"]} · {result["status"]}')
    else:
        print(f'[{result.get("execution_mode", result.get("status", "TIM"))}]')
    if result.get("raw_answer"):
        title = "完整原始候选" if result.get("candidate_complete") else "原始候选片段"
        print(f'\n## {title}\n\n{result["raw_answer"]}')
    if result.get("answer"):
        print("\n" + result["answer"])
    if result.get("confirmation_scope") == "DISCUSSION_ONLY":
        print("\n讨论版本 · 实际材料性能待实验验证。")
    if review := result.get("review"):
        historical = "review_parser_version" not in review and bool(review.get("dimensions"))
        print(f'\n六维评价 {review["status"]}' + (" · 历史评价口径" if historical else ""))
        for dim, row in review.get("dimensions", {}).items():
            raw = row.get("reported_score")
            print(f'  {dim} · 模型分数 {raw if raw is not None else "缺失"}')
            if historical and raw != row["score"]:
                print("    历史有效性判定：未采纳")
            elif not historical and row["score_status"] == "INVALID":
                print("    分数格式或范围不合法")
            if row.get("explanation"):
                print("    " + str(row["explanation"]))
            for basis in row.get("basis", []):
                print(f'    引文定位 {basis.get("location_status", "LOCATED" if basis.get("spans") else "NOT_LOCATED")} '
                      f'{basis.get("quote", "")}')
                if basis.get("source_location_status"):
                    print(f'    来源定位 {basis["source_location_status"]}')
        for key in ("hard_constraints", "issues"):
            for issue in review.get(key, []):
                if issue.get("audit_code") and issue.get("kind") != "calculation":
                    print("历史自动提示（未确认） · " + str(issue.get("description", "")))
                elif issue.get("description"):
                    print("评审意见 · " + str(issue["description"]))
    if checked := result.get("factual_checks"):
        for item in checked.get("findings", []):
            label = "历史自动提示（未确认）" if item.get("kind") != "calculation" else "算术核验"
            print(label + " · " + str(item.get("description", "")))
        for name in checked.get("unavailable", {}):
            print(f"事实核验 · {name} · UNKNOWN")
    for source in result.get("requested_sources", []):
        print(f'\n来源 {source["source_id"]} {source["locator"]} · {source["status"]}')
        if source.get("quote"):
            print(source["quote"])
    if trail := result.get("tool_receipts"):
        print("\n工具记录 " + "，".join(f'{x["ref"]} {x["name"]} · {x["dispatch"]} · {x["status"]}' for x in trail))
    if audit := result.get("citation_audit"):
        for item in [*audit.get("references", []), *audit.get("inferences", [])]:
            if item["status"].startswith("UNSUPPORTED"):
                print(item["status"] + " · " + item.get("claim", item.get("ref", "")))
    for name in ("error", "graph_error", "feedback_error", "review_error"):
        if name in result:
            err = result[name]
            print(f'\n{err["type"]} · {err["detail"]}')
    if result.get("candidate") and result["status"] == "TEXT_READY":
        print("\n提交候选后，下一轮会从该版本开始。")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="tim.py design session", description="TIM 自然语言方案、六维评价与多轮反馈")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="项目内 SQLite 会话文件")
    sub = parser.add_subparsers(dest="command", required=True)

    def model_args(command):
        mode = command.add_mutually_exclusive_group()
        mode.add_argument("--replay", type=Path, help="真实历史报文目录或显式回放清单")
        mode.add_argument("--authorization", type=Path, help="本次动作的新授权 JSON")
        mode.add_argument("--scope", action="store_true", help="只打印待批准本次真实联调范围")
        command.add_argument("--run-dir", type=Path, help="新授权独占的项目内运行目录")

    start = sub.add_parser("start", help="生成并评价完整自然语言首稿")
    start.add_argument("query")
    model_args(start)
    feedback = sub.add_parser("feedback", help="修订并复评最新确认的完整讨论稿")
    feedback.add_argument("session")
    feedback.add_argument("text")
    model_args(feedback)
    restore = sub.add_parser("restore-text", help="只读导入现有联调的真实首稿、初评与工具回执")
    restore.add_argument("archive", type=Path)
    ask = sub.add_parser("ask", help="独立工艺问答，默认本地确定性检索")
    ask.add_argument("query")
    ask.add_argument("--save", type=Path, help="保存回答及证据 JSON 到新文件")
    model_args(ask)
    commit = sub.add_parser("commit", help="确认自然语言讨论稿")
    commit.add_argument("session")
    commit.add_argument("candidate")
    show = sub.add_parser("show", help="读取最新已提交状态或一个候选")
    show.add_argument("session")
    show.add_argument("--candidate")
    history = sub.add_parser("history", help="读取全部候选和提交版本")
    history.add_argument("session")
    for command in (start, feedback, restore, ask, commit, show, history):
        command.add_argument("--json", action="store_true", help="打印完整机器可读记录")
    args = parser.parse_args(argv)
    try:
        database = _project_path(args.db)
        service = NaturalSession(database)
        cmd = args.command
        if cmd == "restore-text":
            _print(service.restore_text(_project_path(args.archive)), args.json)
            return
        if cmd == "show":
            row = service.candidate(args.session, args.candidate) if args.candidate else service.show(args.session)
            record = row if args.candidate else row["current"]
            if args.json or record is None:
                _print(row, True)
            else:
                print(f'会话 {args.session} · 当前记录 {record.get("version_id", args.candidate)}')
                _print(record["result"])
            return
        if cmd == "history":
            _print(service.history(args.session), True)
            return
        if cmd == "commit":
            row = service.commit(args.session, args.candidate)
            if args.json:
                _print(row, True)
            else:
                print(f'已提交 {row["version_id"]} · 父版本 {row["parent_version"] or "初始"}')
                _print(row["result"])
            return
        if cmd == "feedback":
            current = service.show(args.session)
            if current["current"] is None:
                raise ValueError("请先提交当前方案")
            query, base = args.text, context_hash(current)
        else:
            query = args.query
            base = context_hash({"query": query, "type": "standalone_process_qa"}) if cmd == "ask" else None
        action = {"start": "text_start", "feedback": "text_revise", "ask": "ask"}[cmd]
        tools = tuple(service.tools.values())
        run_dir = _project_path(args.run_dir) if args.run_dir else None
        if (args.authorization or args.scope) and run_dir is None:
            raise ValueError("真实联调及授权范围需要 --run-dir")
        if args.scope:
            _print(session_scope(action=action, query=query, run_dir=run_dir, tools=tools, context_sha256=base), True)
            return
        if cmd == "ask" and not (args.replay or args.authorization):
            result = service.ask(query)
        else:
            if not (args.replay or args.authorization):
                raise ValueError("请指定 --replay 或提供本次新授权，--scope 可生成待批准范围")
            if run_dir and args.authorization:
                run_dir.parent.mkdir(parents=True, exist_ok=True)
            with open_session_transport(action=action, query=query, run_dir=run_dir, tools=tools, context_sha256=base,
                                        replay=args.replay, authorization=args.authorization) as invoke:
                mode = "HISTORICAL_REPLAY" if args.replay else "AUTHORIZED_SESSION_LIVE"
                if cmd == "start":
                    result = service.start_text(query, invoke=invoke, mode=mode,
                                                journal=run_dir / "design.jsonl" if args.authorization else None)
                elif cmd == "feedback":
                    result = service.feedback_text(args.session, query, invoke=invoke, mode=mode, expected_context=base)
                else:
                    result = service.ask(query, invoke=invoke, mode=mode)
        if cmd == "ask" and args.save:
            with _project_path(args.save).open("x", encoding="utf-8") as stream:
                json.dump(result, stream, ensure_ascii=False, indent=2)
        _print(result, args.json)
    except (ValueError, OSError, KeyError, SessionStoreError, SessionTransportError) as error:
        parser.error(str(error))
