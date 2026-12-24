"""Re-evaluate local S6 + LD snapshots, keeping the original signed-off study unchanged."""

from __future__ import annotations

import argparse
from bisect import bisect_left
from collections import defaultdict
import csv
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/gwas-pipeline/scripts"))
from batch_design import Plan, read_object, require, save, sha256, path_for
from gwas_batch import state
from gwas_result_evidence import candidate_genes
from lead_audit import audit
import biological_review as biology


def build_background(plan, dest):
    """Map all tested markers with the same gene-window definition as the full local S6 analysis."""
    require(plan.ann.get("gff") and not plan.remap, "需要同组装 GFF 和原组装坐标")
    positions = defaultdict(list)
    with path_for(plan.prefix, "bim").open() as f:
        for line in f:
            chrom, _, _, pos, *_ = line.split()
            positions[chrom].append(int(pos))
    genes = set()
    flank = plan.ann.get("flank_bp", 0)
    for chrom, ps in positions.items():
        ps.sort()
        for _, start, end, _, _, name, _ in candidate_genes(
            plan.ann["gff"], (chrom, 1, ps[-1] + flank), assembly_report=plan.ann.get("assembly_report")
        ):
            ix = bisect_left(ps, start - flank)
            if ix < len(ps) and ps[ix] <= end + flank and name:
                genes.add(name)
    require(genes, "未从本面板得到可检验基因背景")
    dest.write_text("#species=" + plan.cfg["species"] + "\n" + "\n".join(sorted(genes)) + "\n")
    return len(genes)


def evaluate(manifest, gmt, out):
    plan = Plan(manifest, sha256(manifest), [])
    require((plan.root / "identity.json").exists() and state(plan) is None, "历史清单尚未完整通过")
    require(not out.resolve().is_relative_to(plan.root.resolve()), "复核输出必须与原分析分离")
    out.mkdir(parents=True, exist_ok=False)
    bg = out / "background.txt"
    n = build_background(plan, bg)
    params = dict(gmt=str(gmt.resolve()), background=str(bg.resolve()))
    results = {}
    for trait, models in read_object(plan.root / "annotate/summary.json").items():
        for model in models:
            src = plan.root / "annotate" / trait / model
            dst = out / trait / model
            dst.mkdir(parents=True)
            with (src / "ld.tsv").open() as stream:
                ld = list(csv.DictReader(stream, delimiter="\t"))
            groups = {r["SNP"]: r["ld_lead"] for r in ld}
            leads = [
                dict(snp=r["SNP"], chrom=r["Chr"], pos=int(r["bp"])) for r in ld if r["ld_lead"] == r["SNP"]
            ]
            audits = audit(
                plan.prefix,
                plan.root / "prepare" / trait / "pheno.tsv",
                trait,
                leads,
                plan.cfg["assembly"],
                plan.ann.get("vcf"),
                plan.review.get("trace"),
            )
            snapshot = src / ("local" if (src / "local").is_dir() else "s6") / "evidence.json"
            view = read_object(snapshot)
            require(set(groups) == {s["snp"] for s in view["sites"]}, "缺少覆盖全体过线标记的本地注释快照")
            args = (plan.cfg["species"], plan.cfg["assembly"], trait, [view], groups, audits, params)
            report = biology.review(*args)
            biology.store(dst, [report])
            biology.store(dst, [biology.review(*args, replay=[])], check=True)
            results[trait + "-" + model] = biology.summary(report)
            print(trait, model, biology.brief(results[trait + "-" + model]), flush=True)
    require(state(plan) is None, "原分析在回查期间变化")
    save(
        out / "summary.json",
        dict(background_size=n, library=sha256(gmt), manifest=plan.digest, results=results),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("manifest", "gmt", "out"):
        parser.add_argument(name, type=Path)
    options = parser.parse_args()
    evaluate(options.manifest, options.gmt, options.out)
