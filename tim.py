"""TIM production design entry, process Q&A and historical results index."""
import argparse
import csv
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parent
sys.dont_write_bytecode=True


def main(argv=None):
    argv=sys.argv[1:] if argv is None else argv
    if argv and argv[0] == 'design':
        from research.edrp.design_agent.cli import main as design_main
        return design_main(argv[1:])
    if argv and argv[0]=='process-qa':
        from research.edrp.process_qa.cli import delivery_markdown, run as process_qa_run
        result=process_qa_run(argv[1:])
        print(delivery_markdown(result))
        if result.get('llm_called'):
            fee=result.get('fee_micro_cny')
            print('\n[LLM] 调用次数：%d；估算费用：%s' % (
                result.get('llm_calls', 0), 'UNKNOWN（usage不完整，保留预留额度）' if fee is None else '%.6f 元' % (fee / 1e6)))
        for key in ('saved_to','report_path'):
            if result.get(key):
                print('已保存：'+result[key])
        return
    p=argparse.ArgumentParser(description='TIM配方与工艺设计、独立工艺问答和历史结果索引')
    sub=p.add_subparsers(dest='command',required=True)
    sub.add_parser('design',help='LangGraph配方工艺设计入口；详见design --help')
    sub.add_parser('process-qa',help='独立的工艺证据问答')
    sub.add_parser('results',help='打印RESULTS.csv中的原始实验位置')
    a=p.parse_args(argv)
    if a.command=='results':
        with (ROOT/'RESULTS.csv').open(encoding='utf-8-sig',newline='') as f:
            for r in csv.DictReader(f):print(f"{r['task']} | {r['http_status']} | accepted={r['accepted']} | {r['raw_response']}")


if __name__=='__main__':main()
