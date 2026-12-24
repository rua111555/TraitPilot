#!/usr/bin/env python3
"""Review new hypotheses against an unchanged, independently replayed S6 snapshot."""

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "_shared"))
from heritability_gate import read_object
from locus_evidence import verify, pipeline_inputs
from biological_review import post_annotation


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--run-dir", type=Path)
    mode.add_argument("--signals", type=Path)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--snapshot", type=Path)
    parser.add_argument("--review", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    if args.run_dir:
        if args.config or args.snapshot:
            parser.error("管线模式自动查找 S6 快照")
        snapshot = args.run_dir / "out/annotation"
        path, cfg, extra = pipeline_inputs(args.run_dir, read_object(args.run_dir / "run.params.json"))
    else:
        if not (args.config and args.snapshot):
            parser.error("独立模式需要 --config 和 --snapshot")
        path, cfg, extra = args.signals, read_object(args.config), [args.config]
        cfg.pop("review", None)
        snapshot = args.snapshot
    if snapshot.resolve() == args.out_dir.resolve():
        raise ValueError("新增核验需独立目录，不能覆盖原 S6 报告")
    report = verify(path, cfg, extra, snapshot)
    options = read_object(args.review)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    if not args.verify_only:
        post_annotation(report, path, args.out_dir, options, args.run_dir)
    post_annotation(report, path, args.out_dir, options, args.run_dir, check=True)
    print("已从原始 S6 证据核验", args.out_dir / "review.md")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, TypeError, IndexError, ImportError) as exc:
        sys.exit("核验未通过 " + str(exc))
