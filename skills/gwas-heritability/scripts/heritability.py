#!/usr/bin/env python3
"""Fit the single-GRM quantitative-trait REML models for GWAS stage S1.5."""

from __future__ import annotations

import argparse
import csv
import fcntl
import gzip
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

SKILLS_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SKILLS_DIR / "_shared"))
from heritability_gate import (  # noqa: E402
    STAGE, Settings, output_dir, sha256, summary_path, trait_decision,
)

NUMERIC_ERROR = None
try:
    import numpy as np
    from scipy.linalg import eigh, qr
    from scipy.optimize import brentq, minimize_scalar
    from scipy.stats import chi2
except ImportError as exc:
    NUMERIC_ERROR = exc

MISSING = {"", "na", "nan", "null", "none", ".", "-", "--"}


def read_fam(prefix):
    path = Path(f"{prefix}.fam")
    rows = [line.split() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) < 3 or any(len(row) != 6 for row in rows):
        raise ValueError(f"{path} 至少需要 3 条有效的六列样本记录")
    ids = [(row[0], row[1]) for row in rows]
    if len(set(ids)) != len(ids):
        raise ValueError(f"{path} 存在重复 FID/IID")
    return ids, [row[5] for row in rows]


def keyed_rows(path, ids, *, covariates=False):
    """Read S0.2 Taxa tables or FID/IID tables, joining by ID rather than row."""
    with path.open(encoding="utf-8-sig", newline="") as handle:
        first = handle.readline()
        handle.seek(0)
        source = csv.reader(handle, delimiter="\t") if "\t" in first else (line.split() for line in handle)
        rows = [[value.strip() for value in row] for row in source if any(value.strip() for value in row)]
    if not rows:
        raise ValueError(f"输入表为空：{path}")
    head = [value.lstrip("#").casefold() for value in rows[0]]
    if head[:2] == ["fid", "iid"]:
        n_keys, names, body = 2, rows[0][2:], rows[1:]
    elif head[0] in ("taxa", "iid"):
        n_keys, names, body = 1, rows[0][1:], rows[1:]
    elif covariates:
        n_keys, names, body = 2, [f"covar{i}" for i in range(1, len(head) - 1)], rows
    else:
        raise ValueError(f"{path} 必须包含 Taxa 或 FID/IID 表头")
    if not names or any(not name for name in names) or len(set(names)) != len(names):
        raise ValueError(f"{path} 的数值列列名为空或重复")
    keys = [sample if n_keys == 2 else (sample[1],) for sample in ids]
    if len(set(keys)) != len(keys):
        raise ValueError(f"{path} 需要 FID/IID 两列，只有 IID 无法区分样本")
    values = {}
    for row in body:
        key = tuple(row[:n_keys])
        if len(row) != n_keys + len(names) or not all(key) or key in values:
            raise ValueError(f"{path} 有列数不齐、ID 为空或重复的记录：{key}")
        values[key] = row[n_keys:]
    if not any(key in values for key in keys):
        raise ValueError(f"{path} 的 ID 与 PLINK 样本没有交集")
    return names, [values.get(key, [""] * len(names)) for key in keys]


def as_number(value, label, *, fam=False):
    if value.casefold() in MISSING or (fam and value in ("-9", "-9.0")):
        return np.nan
    try:
        number = float(value)
    except ValueError as exc:
        raise ValueError(f"{label} 中有非数值 {value!r}；分类协变量需先编码") from exc
    if not np.isfinite(number):
        raise ValueError(f"{label} 中有非有限数值 {value!r}")
    return number


def design_matrix(settings, ids):
    columns = [np.ones(len(ids))]
    names = []
    if settings.covar:
        covars, rows = keyed_rows(settings.covar, ids, covariates=True)
        columns.extend(np.array([[as_number(v, name) for name, v in zip(covars, row)]
                                 for row in rows]).T)
        names.extend(covars)
    if settings.pca:
        # S1 的 .eigenvec 为 FID/IID + PCs，顺序可能与 .fam 不同。
        pc_names, rows = keyed_rows(settings.pca, ids, covariates=True)
        if len(pc_names) < settings.pcs or any(not row[0] for row in rows):
            raise ValueError(f"S1 的 PCA 缺少样本或所需的 {settings.pcs} 个主成分")
        labels = [f"PC{i}" for i in range(1, settings.pcs + 1)]
        pcs = np.array([[as_number(v, name) for name, v in zip(labels, row)] for row in rows])
        if not np.isfinite(pcs).all():
            raise ValueError("S1 的 PCA 含缺失值，请重跑 S1")
        columns.extend(pcs.T)
        names.extend(labels)
    return np.column_stack(columns), names


def compute_grm(settings, ids, work_dir):
    files = settings.grm_files
    if not files:
        prefix = work_dir / "plink"
        # Use an explicit range so legacy pig .bim files with X encoded as 23
        # can still be read by PLINK while chromosomes 19–23 are excluded.
        chr_set = ["--chr-set", str(settings.autosome_count)] if settings.autosome_count > 22 else []
        subprocess.run(["plink", "--bfile", str(settings.bfile), *chr_set,
                        "--chr", f"1-{settings.autosome_count}", "--maf", "1e-8",
                        "--make-grm-bin", "--threads", str(settings.threads),
                        "--out", str(prefix)], check=True)
        files = tuple(Path(f"{prefix}{ext}") for ext in (".grm.id", ".grm.bin", ".grm.N.bin"))

    grm_ids = [tuple(line.split()) for line in files[0].read_text(encoding="utf-8").splitlines()
               if line.strip()]
    n = len(ids)
    if len(grm_ids) != n or set(grm_ids) != set(ids):
        raise ValueError("GRM 的 FID/IID 不等于质控后的 .fam 样本集")
    pairs = n * (n + 1) // 2
    if len(files) == 3:
        if any(path.stat().st_size != 4 * pairs for path in files[1:]):
            raise ValueError("GRM 二进制下三角长度与 .grm.id 不符")
        values, counts = (np.fromfile(path, dtype="<f4").astype(float) for path in files[1:])
    else:
        values, counts = np.empty(pairs), np.empty(pairs)
        with gzip.open(files[1], "rt", encoding="utf-8") as handle:
            pos = 0
            for i in range(1, n + 1):
                for j in range(1, i + 1):
                    row = handle.readline().split()
                    if len(row) != 4 or tuple(map(int, row[:2])) != (i, j):
                        raise ValueError("GRM 文本下三角索引无效、错序或缺行")
                    counts[pos], values[pos] = map(float, row[2:])
                    pos += 1
            if handle.read().strip():
                raise ValueError("GRM 文本包含多余的行")
    observed = counts > 0
    if (not np.isfinite(counts).all() or np.any(counts < 0)
            or not observed.any() or not np.isfinite(values[observed]).all()):
        raise ValueError("GRM 的 SNP 计数或亲缘值无效")

    # Recover the standardized cross-product using pairwise SNP counts. A
    # common denominator is equivalent to mean-imputing missing genotypes.
    weighted = np.zeros(pairs)
    weighted[observed] = values[observed] * counts[observed] / counts.max()
    matrix = np.empty((n, n))
    for row in range(n):
        start = row * (row + 1) // 2
        matrix[row, :row + 1] = matrix[:row + 1, row] = weighted[start:start + row + 1]
    scale = float(np.diag(matrix).mean())
    if scale <= 0 or not np.isfinite(scale) or np.any(np.diag(matrix) <= 0):
        raise ValueError("GRM 的对角线方差无效")
    index = {key: i for i, key in enumerate(grm_ids)}
    order = [index[sample] for sample in ids]
    return matrix[np.ix_(order, order)], int(counts.max())


def fit_reml(y, design, grm):
    if len(y) < 3 or len(np.unique(y)) < 3:
        raise ValueError("定量性状至少需要 3 个非缺失观测和 3 个不同值")

    x = design.copy()
    scales = np.max(np.abs(x), axis=0)
    x /= np.where(scales > 0, scales, 1)
    x[:, 1:] -= np.mean(x[:, 1:], axis=0)
    q, r, _ = qr(x, mode="full", pivoting=True)
    diagonal = np.abs(np.diag(r))
    rank = int(np.count_nonzero(diagonal > np.finfo(float).eps * max(x.shape) * diagonal.max()))
    if len(y) - rank < 2:
        raise ValueError("控制协变量后剩余样本自由度不足")

    # REML is the likelihood of orthonormal contrasts orthogonal to the fixed effects.
    contrasts = q[:, rank:]
    covariance = (contrasts.T @ grm @ contrasts) / np.diag(grm).mean()
    eigenvalues, eigenvectors = eigh(covariance)
    tolerance = 1e-6 * max(1, float(eigenvalues[-1]))
    if eigenvalues[0] < -tolerance or np.ptp(eigenvalues) <= tolerance:
        raise ValueError("GRM 在协变量校正后无效或无法区分遗传方差与残差方差")
    eigenvalues = np.maximum(eigenvalues, 0)
    centered = y - y.mean()
    scores = eigenvectors.T @ (contrasts.T @ centered)
    if np.linalg.norm(scores) <= 1e-10 * np.linalg.norm(centered):
        raise ValueError("性状在校正协变量后几乎没有剩余变异")
    squares = scores ** 2

    def variance(h2):
        diagonal = (1 - h2) + h2 * eigenvalues
        return float(np.mean(squares / diagonal)), diagonal

    def profile(h2):
        total, diagonal = variance(h2)
        return float((len(squares) * np.log(total) + np.log(diagonal).sum()) / 2)

    # At h²=1 only full-rank covariance matrices have a finite likelihood.
    maximum = 1.0 if eigenvalues[0] > 1e-8 else 1 - 1e-8
    grid = np.linspace(0, maximum, 129)
    scores = np.array([profile(value) for value in grid])
    candidates = [(scores[0], 0.0), (scores[-1], maximum)]
    minima = np.flatnonzero((scores[1:-1] <= scores[:-2]) & (scores[1:-1] <= scores[2:])) + 1
    for i in (0, *minima, len(grid) - 1):
        bounds = grid[max(0, i - 1)], grid[min(len(grid) - 1, i + 1)]
        result = minimize_scalar(profile, bounds=bounds, method="bounded", options={"xatol": 1e-10})
        if result.success:
            candidates.append((result.fun, result.x))
    best, h2 = min(candidates)
    if not np.isfinite(best):
        raise ValueError("REML 似然无法拟合")

    # Use the outer limits of the 95% profile likelihood set, also near boundaries.
    limit = best + chi2.ppf(0.95, 1) / 2
    accepted = grid[scores <= limit]
    left = min(h2, float(accepted[0])) if len(accepted) else h2
    right = max(h2, float(accepted[-1])) if len(accepted) else h2
    lower = 0.0
    upper = 1.0
    if left > 0:
        lower = brentq(lambda v: profile(v) - limit, grid[grid < left][-1], left)
    if right < maximum:
        upper = brentq(lambda v: profile(v) - limit, right, grid[grid > right][0])
    total, _ = variance(h2)
    return {"h2": float(h2), "vg": float(h2 * total), "ve": float((1 - h2) * total),
            "ci_low": float(lower), "ci_high": float(upper), "n": len(y), "fixed_rank": rank}


def write_mvp(path, ids, columns):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
        writer.writerow(["Taxa", *columns])
        writer.writerows([iid, *values] for (_, iid), values in zip(ids, zip(*columns.values())))


def estimate(run_dir, work_dir):
    settings = Settings.load(run_dir)
    fingerprints = settings.fingerprints()
    ids, fam_values = read_fam(settings.bfile)
    if settings.pheno:
        names, rows = keyed_rows(settings.pheno, ids)
        columns = dict(zip(names, zip(*rows)))
    else:
        columns = {settings.fam_trait: fam_values}
    names = settings.traits or tuple(columns)
    missing = [name for name in names if name not in columns]
    if missing:
        raise ValueError(f"找不到请求的性状列：{missing}")

    design, covars = design_matrix(settings, ids)
    complete_covar = np.isfinite(design).all(axis=1)
    grm, max_snps = compute_grm(settings, ids, work_dir)
    folder = output_dir(run_dir)
    summary = {"stage": STAGE, "method": "single-GRM REML", "bfile": str(settings.bfile),
               "options": settings.model_options(), "inputs": fingerprints, "covariates": covars,
               "grm_source": "S1 or supplied GRM" if settings.grm_files else "PLINK --make-grm-bin",
               "max_joint_snps": max_snps, "n_samples": len(ids), "traits": {}, "files": {}}
    eligible_values = {}
    mvp_available = len({iid for _, iid in ids}) == len(ids)
    for i, name in enumerate(names, 1):
        try:
            values = np.array([as_number(v, name, fam=settings.pheno is None) for v in columns[name]])
            usable = np.isfinite(values) & complete_covar
            model = fit_reml(values[usable], design[usable], grm[np.ix_(usable, usable)])
        except (ValueError, np.linalg.LinAlgError) as exc:
            summary["traits"][name] = {"decision": "unavailable", "reason": str(exc)}
            continue
        summary["traits"][name] = model
        model["decision"] = trait_decision(model["h2"], model["ci_high"], settings.threshold)
        if model["decision"] == "skip":
            continue
        cells = [format(value, ".17g") if keep else "NA" for value, keep in zip(values, usable)]
        gemma = folder / f"trait-{i}.gemma.txt"
        gemma.write_text("\n".join(cells) + "\n", encoding="utf-8")
        model["files"] = {"gemma": [gemma.name, sha256(gemma)]}
        if mvp_available:
            mvp = folder / f"trait-{i}.mvp.tsv"
            write_mvp(mvp, ids, {name: cells})
            model["files"]["mvp"] = [mvp.name, sha256(mvp)]
            eligible_values[name] = cells
    if eligible_values:
        combined = folder / "eligible.mvp.tsv"
        write_mvp(combined, ids, eligible_values)
        summary["files"]["mvp"] = [combined.name, sha256(combined)]
    summary_path(run_dir).write_text(json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                                     encoding="utf-8")


def run_stage(run_dir):
    done = run_dir / ".done" / f"{STAGE}.done"
    failed = run_dir / ".failed" / f"{STAGE}.failed"
    report = run_dir / ".verify" / f"{STAGE}.json"
    pid = run_dir / ".pid" / f"{STAGE}.pid"
    for directory in (done.parent, failed.parent, report.parent, pid.parent, output_dir(run_dir)):
        directory.mkdir(parents=True, exist_ok=True)
    with pid.with_suffix(".lock").open("a", encoding="utf-8") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("S1.5 正在运行", file=sys.stderr)
            return 1
        for old in (done, failed, report, summary_path(run_dir)):
            old.unlink(missing_ok=True)
        pid.write_text(f"{os.getpid()}\n", encoding="utf-8")
        try:
            if NUMERIC_ERROR is not None:
                raise ValueError(f"S1.5 需要 NumPy 和 SciPy：{NUMERIC_ERROR}")
            with TemporaryDirectory(prefix="grm-", dir=output_dir(run_dir)) as temp:
                estimate(run_dir, Path(temp))
            verifier = SKILLS_DIR / "gwas-pipeline" / "scripts" / "gwas_verify.py"
            result = subprocess.run([sys.executable, str(verifier), "--stage", STAGE,
                                     "--run-dir", str(run_dir)])
            if result.returncode:
                raise ValueError(f"遗传力结果校验未通过，详见 {report}")
            done.write_text(datetime.now(timezone.utc).isoformat() + "\n", encoding="utf-8")
        except (ValueError, OSError, subprocess.CalledProcessError) as exc:
            failed.write_text(f"stage={STAGE}\nreason={exc}\n", encoding="utf-8")
            print(f"S1.5 失败：{exc}", file=sys.stderr)
            return 1
        finally:
            pid.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="GWAS S1.5：定量性状 SNP 遗传力估计与筛查")
    parser.add_argument("--run-dir", type=Path, required=True)
    sys.exit(run_stage(parser.parse_args().run_dir.resolve()))
