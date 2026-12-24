"""Production TIM entry and read-only tools for historical design journals."""
import argparse
import json
import sys
from pathlib import Path

from .graph import EVIDENCE_TOOLS, read_journal
from .session_cli import _print, main as session_main
from .tools import make_tools


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == 'session':
        return session_main(argv[1:])
    parser = argparse.ArgumentParser(prog='tim.py design', description='TIM 自然语言工艺设计与会话')
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('session', help='生成、评审、反馈及确认自然语言讨论稿')
    sub.add_parser('tools', help='显示实际注册的公共资料和计算工具')
    show = sub.add_parser('show', help='只读查看历史设计轨迹')
    show.add_argument('journal', type=Path)
    show.add_argument('--json', action='store_true')
    args = parser.parse_args(argv)
    if args.command == 'tools':
        rows = [dict(name=tool.name, description=tool.description, parameters=tool.args_schema.model_json_schema(),
                     actors=['evidence', 'design'] if tool.name in EVIDENCE_TOOLS else ['design'])
                for tool in make_tools(public_sources_only=True)]
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    try:
        result = read_journal(args.journal)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    if not args.json:
        selected = result['selected_version']
        result['candidate_complete'] = any(row['id'] == selected and not row.get('truncated')
                                           and not row.get('incomplete_turn') for row in result['versions'])
        result['review'] = next((row for row in reversed(result['records']) if row['event'] in ('review', 'review_completed')
                                 and row.get('version') == selected), None)
        if not result.get('raw_answer'):
            print('本次记录未包含已交付的方案。')
    _print(result, args.json)
