#!/usr/bin/env python3
"""Diploid marker diversity and out-of-fold genomic prediction, with a training-only GRM."""
from __future__ import annotations

import argparse
import csv
import json
import subprocess
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import numpy as np
from scipy.linalg import solve

SKILLS = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(SKILLS / "_shared"), str(SKILLS / "gwas-heritability/scripts")]
from genotype_qc import file_id
from gwas_result_evidence import write_tsv
from heritability import fit_reml
from heritability_gate import keyed_rows, read_fam
from verify_core import Report


def load_markers(args):
    if args.bfile:
        if args.binary:
            raise ValueError("--binary 仅用于显式 0/1 标记矩阵")
        ids, _ = read_fam(args.bfile)
        n = len(ids)
        with open(str(args.bfile) + ".bim", encoding="utf-8") as handle:
            # Negative positions mark excluded variants in PLINK. Keep their BED offsets.
            keep = []
            for line in handle:
                fields = line.split()
                if len(fields) != 6:
                    raise ValueError("BIM 记录必须为六列")
                keep.append(int(fields[3]) >= 0)
        m = len(keep)
        keep = np.asarray(keep, dtype=bool)
        if not keep.any():
            raise ValueError("BIM 没有有效标记")
        stride = (n + 3) // 4
        path = Path(str(args.bfile) + ".bed")
        with path.open("rb") as handle:
            if handle.read(3) != b"\x6c\x1b\x01" or not m or path.stat().st_size != 3 + stride * m:
                raise ValueError("BED 需为 SNP-major 且大小与 FAM/BIM 一致")
        raw = np.memmap(path, dtype=np.uint8, mode="r", offset=3, shape=(m, stride))
        # PLINK bed stores the first sample in the low two bits. A1 dosage.
        decode = np.array([2, np.nan, 1, 0])[(np.arange(256)[:, None] >> np.arange(0, 8, 2)) & 3]

        def blocks():
            for offset in range(0, m, 1024):
                batch = raw[offset:offset + 1024][keep[offset:offset + 1024]]
                if len(batch):
                    yield decode[batch].reshape(-1, stride * 4)[:, :n].T
    else:
        with args.markers.open(encoding="utf-8-sig") as stream:
            rows = csv.reader(stream, delimiter="\t")
            head = next(rows, [])
            if head[:2] != ["FID", "IID"] or len(head) <= 2 or len(head) != len(set(head)):
                raise ValueError("标记矩阵需要 FID、IID 及唯一的标记列名")
            ids, values = [], []
            for row in rows:
                if len(row) != len(head) or not all(row[:2]):
                    raise ValueError("标记矩阵列数或样本 ID 错误")
                ids.append(tuple(row[:2]))
                values.append([np.nan if s in ("NA", ".", "") else float(s) for s in row[2:]])
        if len(ids) < 3 or len(set(ids)) != len(ids):
            raise ValueError("样本不足或 FID/IID 重复")
        matrix = np.asarray(values)
        if not np.isin(matrix[~np.isnan(matrix)], [0, 1] if args.binary else [0, 1, 2]).all():
            raise ValueError("标记编码不符合声明")
        m = matrix.shape[1]

        def blocks():
            for offset in range(0, m, 1024):
                yield matrix[:, offset:offset + 1024]
    return ids, m, blocks


def diversity(blocks, n, binary):
    observed = np.zeros(n)
    heterozygotes = np.zeros(n)
    polymorphic = total = 0
    for x in blocks():
        observed += np.isfinite(x).sum(axis=1)
        heterozygotes += (x == 1).sum(axis=1)
        called = np.isfinite(x).sum(axis=0)
        count = np.nansum(x, axis=0)
        polymorphic += int(((count > 0) & (count < (1 if binary else 2) * called)).sum())
        total += x.shape[1]
    if not polymorphic or not observed.all():
        raise ValueError("缺少多态标记或有样本完全缺失")
    return {"samples": n, "markers": total, "polymorphic": polymorphic,
            "call_rate": float(observed.sum() / (n * total)),
            "mean_heterozygosity": None if binary else float((heterozygotes / observed).mean())}


def centered(blocks, train, test, binary):
    """Missing entries get the training mean, hence zero after centering."""
    for x in blocks():
        fit = x[train]
        count = np.isfinite(fit).sum(axis=0)
        mu = np.nansum(fit, axis=0) / np.maximum(1, count)
        keep = (mu > 0) & (mu < (1 if binary else 2))
        a = np.nan_to_num(fit[:, keep] - mu[keep])
        valid = (a * a).sum(axis=0) > 0
        a = a[:, valid]
        b = x[test][:, keep][:, valid] - mu[keep][valid]
        yield a, b


def kernel(blocks, train, test, binary):
    gram = np.zeros((len(train), len(train)))
    cross = np.zeros((len(test), len(train)))
    used = 0
    informative = np.zeros(len(test))
    for a, b in centered(blocks, train, test, binary):
        informative += np.isfinite(b).sum(axis=1)
        gram += a @ a.T
        cross += np.nan_to_num(b) @ a.T
        used += a.shape[1]
    scale = float(np.trace(gram) / len(train))
    if not scale or not informative.all():
        raise ValueError("训练折没有可用多态标记，或测试个体在这些标记上全部缺失")
    return gram / scale, cross / scale, used


BAYES = ("BayesA", "BayesB", "BayesC", "BRR", "BL")


def bayesian(args, blocks, y, train, test, seed):
    import shutil
    # Only the training labels are serialized. No validation labels reach BGLR.
    x = np.hstack([np.vstack([a, np.nan_to_num(b)]) for a, b in
                   centered(blocks, train, test, args.binary)])
    with TemporaryDirectory() as tmp:
        x.astype("<f8", copy=False).tofile(Path(tmp) / "markers.bin")
        np.r_[y[train], np.full(len(test), np.nan)].astype("<f8").tofile(Path(tmp) / "y.bin")
        script = Path(__file__).with_name("bayesian.R")
        rscript = shutil.which("Rscript")
        if not rscript:
            raise ValueError("六模型比较还需要 Rscript 和 BGLR")
        subprocess.run([rscript, str(script), tmp, *map(str, x.shape), str(args.iterations),
                        str(args.burn_in), str(seed)], check=True)
        with (Path(tmp) / "pred.tsv").open() as stream:
            reader = csv.DictReader(stream, delimiter="\t")
            rows = list(reader)
            if tuple(reader.fieldnames or []) != BAYES or len(rows) != len(test):
                raise ValueError("BGLR 返回维度异常")
            return {m: np.array([float(r[m]) for r in rows]) for m in BAYES}


def predict(blocks, y, train, test, binary):
    gram, cross, used = kernel(blocks, train, test, binary)
    fit = fit_reml(y[train], np.ones((len(train), 1)), gram)
    # K is centered on the training set, so GLS intercept equals its phenotype mean.
    mu = y[train].mean()
    h = fit["h2"]
    v = h * gram
    v.flat[::len(train) + 1] += max(1e-8, 1 - h)
    pred = mu + h * cross @ solve(v, y[train] - mu, assume_a="pos")
    if not np.isfinite(pred).all():
        raise ValueError("存在非有限预测")
    return pred, dict(fit, markers=used)


def folds_for(groups, k, seed):
    names, counts = np.unique(groups, return_counts=True)
    if not 2 <= k <= len(names):
        raise ValueError("交叉验证折数必须在 2 和有效分组数之间")
    order = np.random.default_rng(seed).permutation(len(names))
    sizes, assigned = [0] * k, {}
    for i in sorted(order, key=lambda i: -counts[i]):
        fold = sizes.index(min(sizes))
        assigned[names[i]] = fold
        sizes[fold] += int(counts[i])
    return np.array([assigned[g] for g in groups])


def metrics(y, pred):
    r = None
    if len(y) > 1 and np.ptp(y) > 0 and np.ptp(pred) > 0:
        r = float(np.corrcoef(y, pred)[0, 1])
    return {"r": r, "rmse": float(np.sqrt(np.mean((pred - y) ** 2)))}


def evaluate(args, ids, blocks, out):
    names, rows = keyed_rows(args.pheno, ids)
    col = names.index(args.trait)
    y = np.array([np.nan if r[col] in ("", "NA", ".", args.missing) else float(r[col]) for r in rows])
    if np.isinf(y).any():
        raise ValueError("不接受无穷大表型")
    known, unknown = np.flatnonzero(~np.isnan(y)), np.flatnonzero(np.isnan(y))
    if args.group:
        idx = names.index(args.group)
        groups = [rows[i][idx] for i in known]
        if any(g in ("", "NA", ".") for g in groups) or idx == col:
            raise ValueError("分组列缺失或与目标性状相同")
    else:
        groups = list(range(len(known)))
    fold = np.full(len(ids), -1, dtype=int)
    fold[known] = folds_for(groups, args.folds, args.seed)
    preds = np.full(len(ids), np.nan)
    other = {m: np.full(len(ids), np.nan) for m in BAYES} if args.six_models else {}
    reports = []
    for k in range(args.folds):
        train, test = known[fold[known] != k], known[fold[known] == k]
        preds[test], fit = predict(blocks, y, train, test, args.binary)
        if other:
            for name, values in bayesian(args, blocks, y, train, test, args.seed + k).items():
                other[name][test] = values
        reports.append(dict(fold=k + 1, training=fit, held_out=len(test), **metrics(y[test], preds[test])))
    preds[unknown], final = predict(blocks, y, known, unknown, args.binary)
    if other and len(unknown):
        for name, values in bayesian(args, blocks, y, known, unknown, args.seed + args.folds).items():
            other[name][unknown] = values
    if not np.isfinite(preds).all() or sum(r["held_out"] for r in reports) != len(known):
        raise ValueError("留出预测不完整")
    comparison = {}
    for name, estimates in {"GBLUP": preds, **other}.items():
        if not np.isfinite(estimates).all():
            raise ValueError(f"{name} 返回非有限预测")
        per_fold = [metrics(y[fold == k], estimates[fold == k]) for k in range(args.folds)]
        rs = [f["r"] for f in per_fold if f["r"] is not None]
        comparison[name] = dict(metrics(y[known], estimates[known]), folds=per_fold,
                                sd_r=float(np.std(rs, ddof=1)) if len(rs) > 1 else None)
    write_tsv(out / "predictions.tsv", ("FID", "IID", "fold", "observed", "prediction", *other),
              [(*sample, fold[i] + 1 if fold[i] >= 0 else "new",
                y[i] if fold[i] >= 0 else "", preds[i], *(v[i] for v in other.values()))
               for i, sample in enumerate(ids)])
    return {"model": "GBLUP", "trait": args.trait, "group": args.group, "seed": args.seed,
            "comparison": comparison, "iterations": args.iterations if other else None,
            "burn_in": args.burn_in if other else None,
            "folds": reports, "oof": metrics(y[known], preds[known]), "new": len(unknown),
            "full_training_reml": final}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    inputs = p.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--bfile", type=Path)
    inputs.add_argument("--markers", type=Path)
    p.add_argument("--binary", action="store_true")
    p.add_argument("--pheno", type=Path)
    p.add_argument("--trait")
    p.add_argument("--missing", default="NA")
    p.add_argument("--group")
    p.add_argument("--folds", type=int, default=5)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--six-models", action="store_true", help="另比较 BGLR 的 BayesA/B/C、BRR、BL")
    p.add_argument("--iterations", type=int, default=5000)
    p.add_argument("--burn-in", type=int, default=1000)
    p.add_argument("--out-dir", required=True, type=Path)
    args = p.parse_args()
    if args.six_models and (not args.trait or args.burn_in < 0 or args.iterations <= args.burn_in + 10):
        p.error("六模型比较需要表型和有效的 MCMC 迭代、预热次数")
    if bool(args.pheno) != bool(args.trait) or (args.group and not args.trait):
        p.error("--pheno 和 --trait 必须配对，--group 只用于预测")
    rep = Report("genomic_breeding", args.out_dir)
    try:
        paths = [args.markers] if args.markers else [f"{args.bfile}.{e}" for e in ("bed", "bim", "fam")]
        if args.pheno:
            paths.append(args.pheno)
        sources = [file_id(f) for f in paths]
        ids, raw_count, blocks = load_markers(args)
        summary = dict(diversity(blocks, len(ids), args.binary), inputs=sources, binary=args.binary)
        summary["excluded_negative_bp"] = raw_count - summary["markers"]
        args.out_dir.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=args.out_dir) as tmp:
            if args.pheno:
                summary.update(evaluate(args, ids, blocks, Path(tmp)))
            if sources != [file_id(f) for f in paths]:
                raise ValueError("运行期间输入发生变化")
            report = Path(tmp) / "breeding.json"
            report.write_text(json.dumps(summary, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8")
            if args.pheno:
                (Path(tmp) / "predictions.tsv").replace(args.out_dir / "predictions.tsv")
            report.replace(args.out_dir / report.name)
        print(json.dumps({k: summary[k] for k in ("samples", "markers", "call_rate", "oof", "new") if k in summary}))
        rep.add("breeding.validation", "hard", True)
    except (ValueError, OSError, KeyError, np.linalg.LinAlgError, subprocess.CalledProcessError) as exc:
        rep.incomplete("breeding.validation", str(exc))
        print(f"育种分析未通过：{exc}", file=sys.stderr)
    rep.notify_learning()
    return int(rep.blocked)


if __name__ == "__main__":
    sys.exit(main())
