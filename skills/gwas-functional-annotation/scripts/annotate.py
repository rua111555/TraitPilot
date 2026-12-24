#!/usr/bin/env python3
"""Build, then replay S6 locally before exposing a result to the agent."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "_shared"))
from heritability_gate import read_object
from locus_evidence import STAGE, check_summary, pipeline_inputs, run, verify
from verify_core import Report
from biological_review import post_annotation


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--run-dir", type=Path)
    mode.add_argument("--signals", type=Path)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--out-dir", type=Path)
    parser.add_argument("--verify-only", action="store_true")
    parser.add_argument("--check-summary", type=Path, help="仅离线核对单个位点报告及摘要标识")
    args = parser.parse_args()
    if bool(args.run_dir) and (args.config or args.out_dir):
        parser.error("管线模式从 run.params.json 读取 annotation，输出到 out/annotation")
    if not args.run_dir and not (args.config and args.out_dir):
        parser.error("独立模式需要 --signals --config --out-dir")
    out = args.run_dir / "out" / "annotation" if args.run_dir else args.out_dir
    rep = Report(STAGE + ("_summary" if args.check_summary else ""), args.run_dir or out)
    try:
        if args.run_dir:
            root = args.run_dir
            params = read_object(root / "run.params.json")
            path, cfg, extra = pipeline_inputs(root, params)
            review_cfg = params.get("review", {})
        else:
            path, cfg, extra = args.signals, read_object(args.config), [args.config]
            review_cfg = cfg.pop("review", {})
        if not args.verify_only and not args.check_summary:
            run(path, cfg, extra, out)
        result = verify(path, cfg, extra, out)
        if not args.verify_only and not args.check_summary:
            post_annotation(result, path, out, review_cfg, args.run_dir)
        if args.run_dir or review_cfg or (out/"review.json").exists():
            post_annotation(result, path, out, review_cfg, args.run_dir, check=True)
            rep.add("locus.review", "hard", True)
            print(f"回查与逐条核验报告 {out}/review.md")
        else:
            print("旧版独立快照仅核验位点，未附生物学复核。")
        if args.check_summary:
            check_summary(result, args.check_summary.read_text(encoding="utf-8"))
            print("摘要标识已对齐，论述、因果和文献方向仍需复核。")
        rep.add("locus.evidence", "hard", True)
        gaps = result["gaps"] + [g for site in result["sites"] for g in site["gaps"]]
        print(f"通过离线复核，共 {len(result['sites'])} 个性状位点，证据缺口 {len(gaps)} 项。{out}/report.md")
        if gaps:
            print("仅供部分解读：" + "，".join(sorted(set(gaps))))
    except (ValueError, OSError, ImportError, KeyError, TypeError, AttributeError, IndexError) as exc:
        rep.incomplete("locus.evidence", str(exc))
        print(f"位点证据未通过：{exc}", file=sys.stderr)
    rep.notify_learning()
    return int(rep.blocked)


if __name__ == "__main__":
    sys.exit(main())
