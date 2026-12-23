#!/usr/bin/env python3
"""LD prune autosomes with PLINK and select among declared ADMIXTURE K by CV error."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "_shared"))
from heritability_gate import read_fam
from gwas_result_evidence import write_tsv
from genotype_qc import file_id
from verify_core import Report


def bars(path, q):
    lines = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {len(q)} 240">']
    for x, row in enumerate(q):
        y = 0.
        for k, fraction in enumerate(row):
            h = 240 * fraction
            lines.append(f'<rect x="{x}" y="{y:.4f}" width="1" height="{h:.4f}" fill="hsl({k*137%360},58%,49%)"/>')
            y += h
    path.write_text("\n".join(lines + ["</svg>"]), encoding="utf-8")


def structure(args, work):
    def execute(command, name):
        with (work / name).open("w") as log:
            result = subprocess.run(command, cwd=work, stdout=log, stderr=subprocess.STDOUT)
        if result.returncode:
            raise ValueError(f"{command[0]} 失败，退出码 {result.returncode}，"
                             + (work / name).read_text(errors="replace")[-700:])
        return (work / name).read_text()

    source = str(args.bfile.resolve())
    sources = [file_id(source + e) for e in (".bed", ".bim", ".fam")]
    original, _ = read_fam(source)
    if len(set(args.k)) != len(args.k) or min(args.k) < 1 or max(args.k) >= len(original):
        raise ValueError("K 应为互不重复的正整数且小于样本数")
    common = ["plink", "--bfile", source, "--chr-set", str(args.autosomes),
              "--chr", f"1-{args.autosomes}", "--allow-no-sex", "--threads", "1"]
    # PLINK pruning requires sorted BIM. Normalize only a temporary copy.
    execute([*common, "--make-bed", "--out", "sorted"], "sorted.txt")
    common[2] = "sorted"
    execute([*common, "--indep-pairwise", "50", "5", "0.2", "--out", "prune"], "prune.txt")
    execute([*common, "--extract", "prune.prune.in", "--make-bed", "--out", "panel"], "panel.txt")
    samples, _ = read_fam(work / "panel")
    if samples != original:
        raise ValueError("LD 剪枝后样本顺序有变化")
    errors, estimates = {}, {}
    for k in args.k:
        text = execute(["admixture", f"--cv={args.folds}", "-s", str(args.seed),
                        "panel.bed", str(k)], f"k{k}.log")
        match = re.search(rf"CV error \(K={k}\):\s+([\d.eE+-]+)", text)
        if not match or not np.isfinite(float(match[1])):
            raise ValueError(f"K={k} 缺少有限的 CV 误差")
        q = np.loadtxt(work / f"panel.{k}.Q", ndmin=2)
        if (q.shape != (len(samples), k) or not np.isfinite(q).all()
                or (q < 0).any() or (q > 1).any() or not np.allclose(q.sum(axis=1), 1, atol=1e-4)):
            raise ValueError(f"K={k} 的祖源比例或样本数异常")
        errors[k], estimates[k] = float(match[1]), q
    best = min(errors, key=lambda k: (errors[k], k))
    if any(file_id(f[0]) != f for f in sources):
        raise ValueError("计算过程中分型文件改变")
    write_tsv(work / "ancestry.tsv", ["FID", "IID", *(f"Q{i+1}" for i in range(best))],
              [(*sample, *row) for sample, row in zip(samples, estimates[best])])
    bars(work / "ancestry.svg", estimates[best])
    result = dict(cv=errors, k=best, seed=args.seed, folds=args.folds, inputs=sources,
                  markers=len((work / "panel.bim").read_text().splitlines()), autosomes=args.autosomes)
    (work / "structure.json").write_text(json.dumps(result, indent=2))
    for f in ["ancestry.tsv", "ancestry.svg", "prune.prune.in", *(f"k{k}.log" for k in args.k), "structure.json"]:
        (work / f).replace(args.out_dir / f)
    print("K", best, "CV", errors)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--bfile", type=Path, required=True)
    p.add_argument("--autosomes", required=True, type=int)
    p.add_argument("--k", nargs="+", type=int, required=True)
    p.add_argument("--folds", type=int, default=5)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--out-dir", required=True, type=Path)
    args = p.parse_args()
    rep = Report("genomic_structure", args.out_dir)
    try:
        args.out_dir.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=args.out_dir) as tmp:
            structure(args, Path(tmp))
        rep.add("breeding.validation", "hard", True)
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        rep.incomplete("breeding.validation", str(exc))
        print(f"群体结构未通过：{exc}", file=sys.stderr)
    rep.notify_learning()
    return int(rep.blocked)


if __name__ == "__main__":
    sys.exit(main())
