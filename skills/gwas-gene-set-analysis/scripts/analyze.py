#!/usr/bin/env python3
"""Analyze independent gene sets (one gene per line) without sending any data by default."""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "_shared"))
from gene_sets import analyze
from heritability_gate import read_object, sha256
from biological_review import decisions, validate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--genes", required=True, type=Path)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    cfg = read_object(args.config)
    species = cfg.pop("species")
    assembly = cfg.pop("assembly", None)
    trait = cfg.pop("name", "gene_set")
    validate(cfg)
    if set(cfg) - {"online", "background", "gmt", "claims"}:
        raise ValueError("独立基因集仅接受 online、background、gmt、claims")
    files = [args.genes, args.config]
    for key in ("gmt", "background", "claims"):
        if cfg.get(key):
            item = (args.config.parent / cfg[key]).resolve()
            files.append(item)
            cfg[key] = str(item)

    def identity():
        return {str(f.resolve()): sha256(f) for f in files}

    before = identity()
    genes = args.genes.read_text(encoding="utf-8-sig").replace(",", " ").split()
    if not genes:
        raise ValueError("空基因集")
    args.out_dir.mkdir(exist_ok=True, parents=True)
    dest = args.out_dir / "enrichment.json"
    md = args.out_dir / "report.md"
    if any(f.resolve() in {dest.resolve(), md.resolve()} for f in files):
        raise ValueError("输出不得覆盖输入")

    def generate(replay=None):
        report = analyze(species, genes, cfg, replay=replay, assembly=assembly)
        report["claims"] = decisions(species, trait, [], report, cfg, [])
        if any(r["kind"] != "pathway" for r in report["claims"]):
            raise ValueError("独立基因集只核验 pathway，单基因功能请用位点核验模块")
        report["inputs"] = before
        lines = [
            f"# {trait} · {species}",
            "",
            f"{len(report['query'])} 个不同基因，保留 {len(report['terms'])} 项。",
            report.get("reason", "结果仅表示过度代表，按 FDR 0.05 筛选，至少两个可追溯交集基因。"),
            "",
        ]
        for row in report["terms"]:
            lines.append(f"- {row['id']} · {row['name']} · q={row['q']:.5g} · " + ", ".join(row["genes"]))
        lines.extend("- " + r["decision"] for r in report["claims"] if r["status"] != "supported")
        return report, "\n".join(lines) + "\n"

    if not args.verify_only:
        report, body = generate()
        if identity() != before:
            raise ValueError("输入发生变化")
        dest.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
        md.write_text(body, encoding="utf-8")
    saved = read_object(dest)
    expected, body = generate(saved["responses"])
    if saved != expected or identity() != before or md.read_text(encoding="utf-8") != body:
        raise ValueError("输入、富集结果或报告与快照不符")
    print(expected["status"], len(expected["terms"]), expected.get("reason", ""), md)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, TypeError, IndexError, ImportError) as exc:
        sys.exit("基因集分析未通过 " + str(exc))
