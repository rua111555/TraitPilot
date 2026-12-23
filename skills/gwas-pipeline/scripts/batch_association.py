"""REML, checked GCTA-MLMA partitions, significance and reference matching."""

from concurrent.futures import ThreadPoolExecutor
import sys
import re

import numpy as np
import pandas as pd
from scipy.stats import pearsonr, spearmanr

from batch_design import SKILLS, read_table, run, path_for, require, read_object, save, sha256
from heritability_gate import checked_summary


def estimates(plan, folder):
    results = {}
    for t in plan.traits:
        src = plan.root / "prepare" / t
        dst = folder / t
        params = dict(
            pheno=str(src / "pheno.tsv"),
            grm_prefix=str(plan.grm),
            autosome_count=plan.autosomes,
            threshold=plan.h2,
            threads=plan.threads,
            traits=[t],
        )
        if (src / "primary.tsv").exists():
            params.update(covar=str(src / "primary.tsv"))
        save(dst / "run.params.json", dict(bfile=str(plan.prefix), trait=t, heritability=params))
        run(
            [sys.executable, SKILLS / "gwas-heritability/scripts/heritability.py", "--run-dir", dst],
            dst / "stage.log",
            min(4, plan.threads),
        )
        res = checked_summary(dst)["traits"][t]
        require(res["decision"] != "unavailable", res.get("reason", t + " 遗传力无法估计"))
        expect = read_object(plan.root / "prepare/summary.json")["traits"][t]["n"]
        require(res["n"] == expect, t + " 遗传力样本与设计不符")
        results[t] = {k: res[k] for k in ("n", "h2", "ci_low", "ci_high", "decision")}
    return results


def read_mlma(path):
    df = pd.read_csv(path, sep=r"\s+", dtype={"SNP": str, "A1": str, "A2": str}, keep_default_na=False)
    require(
        list(df.columns) == ["Chr", "SNP", "bp", "A1", "A2", "Freq", "b", "se", "p"] and len(df),
        "GCTA 输出字段不完整",
    )
    for column in ["Chr", "bp", "Freq", "b", "se", "p"]:
        df[column] = pd.to_numeric(df[column], errors="raise")
        require(np.isfinite(df[column]).all(), "非有限统计值 " + column)
    require(
        df.p.between(0, 1).all()
        and df.Freq.between(0, 1).all()
        and (df.se > 0).all()
        and df.SNP.is_unique
        and not df.duplicated(["Chr", "bp"]).any(),
        "关联表重复或 P/频率/标准误无效",
    )
    return df


def select(df, rule):
    p = df.p.to_numpy()
    order = np.argsort(p, kind="stable")
    ranked = p[order] * len(p) / np.arange(1, len(p) + 1)
    q = np.empty_like(p, dtype=float)
    q[order] = np.minimum(1, np.minimum.accumulate(ranked[::-1])[::-1])
    criterion, level = next(iter(rule.items()))
    if criterion == "bh":
        flag = q <= level
    else:
        flag = p < (level / len(p) if criterion == "bonferroni" else level)
    return q, flag


def per_trait_rule(plan, t):
    return {"p": plan.traits[t]["p"]} if "p" in plan.traits[t] else plan.significance


def scan(plan, folder):
    markers = read_table(path_for(plan.prefix, "bim"), False)
    chunks = np.array_split(markers[1].to_numpy(), min(plan.shards, len(markers)))
    chunks = [list(c) if i == 0 else [markers.iloc[0, 1], *c] for i, c in enumerate(chunks)]
    index = markers.set_index(1)
    results = {}
    jobs = []
    for t in plan.traits:
        h = checked_summary(plan.root / "heritability" / t)["traits"][t]
        if h["decision"] == "skip":
            results[t] = {"skipped": True}
            continue
        require(h["decision"] in ("continue", "uncertain"), "无可用遗传力门禁结果")
        src = plan.root / "prepare" / t
        for model in plan.models(t):
            cmd = [
                "gcta64",
                "--mlma",
                "--bfile",
                plan.prefix,
                "--grm",
                plan.grm,
                "--pheno",
                src / "pheno.txt",
                "--autosome-num",
                plan.autosomes,
                "--thread-num",
                "1",
            ]
            for key, p in [("--covar", src / "covar.txt"), ("--qcovar", src / (model + ".qcov"))]:
                if p.is_file():
                    cmd.extend([key, p])
            jobs.append((t, model, h["n"], cmd))

    def part(job, i):
        t, model, n, cmd = job
        d = folder / t / model / "parts" / str(i)
        d.mkdir(parents=True, exist_ok=True)
        ids = chunks[i]
        table = d / "scan.mlma"
        stamp = d / "verified.json"
        extract = d / "extract.txt"
        extract.write_text("\n".join(ids) + "\n")
        log = d / "gcta.stdout"
        if not (
            stamp.exists()
            and table.exists()
            and log.exists()
            and read_object(stamp) == {"table": sha256(table), "log": sha256(log), "plan": plan.digest}
        ):
            run([*cmd, "--extract", extract, "--out", d / "scan"], log)
        text = log.read_text(errors="replace")
        require(re.search(rf"(?m)^{n} individuals are in common\b", text), t + " 分片的实际样本数不匹配")
        df = read_mlma(table)
        require(
            list(df.SNP) == ids
            and (index.loc[ids, [0, 3]].to_numpy(int) == df[["Chr", "bp"]].to_numpy()).all(),
            t + " 分片不完整、乱序或坐标不一致",
        )
        save(stamp, dict(table=sha256(table), log=sha256(log), plan=plan.digest))
        return df.iloc[0]

    # Limit total processes over all traits and partitions, not per trait.
    with ThreadPoolExecutor(plan.threads) as pool:
        tasks = {
            (t, m): [pool.submit(part, (t, m, n, cmd), i) for i in range(len(chunks))]
            for t, m, n, cmd in jobs
        }
        for t, model, n, cmd in jobs:
            sentinels = [f.result() for f in tasks[t, model]]
            require(all(sentinels[0].equals(s) for s in sentinels[1:]), t + " 跨分片重复 SNP 统计量不一致")
            d = folder / t / model
            with (d / "scan.mlma").open("w") as out:
                for i in range(len(chunks)):
                    with (d / "parts" / str(i) / "scan.mlma").open() as src:
                        if i:
                            next(src)
                            next(src)
                        for line in src:
                            out.write(line)
            test = read_mlma(d / "scan.mlma")
            require(test.SNP.tolist() == markers[1].tolist(), t + " 合并后标记集合不完整")
            rule = per_trait_rule(plan, t)
            test["q"], test["hit"] = select(test, rule)
            hits = test[test.hit].sort_values(["p", "Chr", "bp"])
            hits.to_csv(d / "signals.tsv", sep="\t", index=False)
            row = test.loc[test.p.idxmin()]
            results.setdefault(t, {})[model] = dict(
                n=n,
                tested=len(test),
                lead=row.SNP,
                chrom=int(row.Chr),
                bp=int(row.bp),
                p=float(row.p),
                hits=len(hits),
                rule=rule,
                partitions=len(chunks),
                sha256=sha256(d / "scan.mlma"),
            )
    return results


def paired(test, ref, rule, folder):
    """A position match is not an effect-direction check. Keep unmatched sites explicit."""
    for df in (ref, test):
        require(
            not df.duplicated(["Chr", "bp"]).any() and df.p.between(0, 1).all() and len(df) > 0,
            "对照表 P 值非法或坐标不唯一",
        )
    x = ref.set_index(["Chr", "bp"]).p.rename("reference_p")
    y = test.set_index(["Chr", "bp"]).p.rename("computed_p")
    joined = pd.concat([x, y], axis=1, join="inner")
    require(not joined.empty, "与参考表没有共同坐标")
    a, b = (-np.log10(joined[c].clip(lower=1e-300)) for c in joined)
    top = x.nsmallest(100).index
    keep = joined.index.isin(top)

    def corr(x, y, method=pearsonr):
        if len(x) < 3 or x.nunique() < 2 or y.nunique() < 2:
            return None
        return float(method(x, y)[0])

    ref_hits = x.index[select(ref, rule)[1]]
    test_hits = y.index[select(test, rule)[1]]
    folder.mkdir(parents=True, exist_ok=True)
    joined["delta_logp"] = b - a
    joined.to_csv(folder / "matched.tsv.gz", sep="\t", compression={"method": "gzip", "compresslevel": 1})
    joined[keep].sort_values("reference_p").to_csv(folder / "top.tsv", sep="\t")
    return dict(
        matched=len(joined),
        missing_reference=len(x) - len(joined),
        missing_test=len(y) - len(joined),
        top_n=len(top),
        top_matched=int(keep.sum()),
        overlap=len(top.intersection(y.nsmallest(100).index)),
        full_r=corr(a, b),
        top_r=corr(a[keep], b[keep]),
        top_rho=corr(a[keep], b[keep], spearmanr),
        same_peak=bool(x.loc[x == x.min()].index.intersection(y.loc[y == y.min()].index).size),
        max_delta_logp=float((a - b).abs().max()),
        reference_hits=len(ref_hits),
        shared_hits=len(ref_hits.intersection(test_hits)),
        missing_hits=len(ref_hits.difference(joined.index)),
    )


def compare(plan, folder):
    scans = read_object(plan.root / "associate/summary.json")
    results = {}
    for t, spec in plan.traits.items():
        if not spec.get("reference") or scans[t].get("skipped"):
            continue
        cfg = spec["reference"]
        path = plan.resolve(cfg["path"])
        before = sha256(path)
        tab = read_table(path, cfg.get("header", True))
        cols = [cfg[k] for k in ("chrom", "pos", "p")]
        if not cfg.get("header", True):
            cols = [v - 1 for v in cols]
        require(len(set(cols)) == 3, "对照表列重复")
        ref = tab[cols].copy()
        ref.columns = ["Chr", "bp", "p"]
        ref.Chr = ref.Chr.str.replace(r"^chr", "", regex=True, case=False)
        ref = ref.astype({"Chr": int, "bp": int, "p": float})
        require(
            (ref.bp > 0).all() and (ref.Chr > 0).all() and sha256(path) == before,
            "参考坐标无效或输入发生变化",
        )
        results[t] = {"reference_sha256": before}
        for model in plan.models(t):
            test = read_mlma(plan.root / "associate" / t / model / "scan.mlma")
            results[t][model] = paired(test, ref, per_trait_rule(plan, t), folder / t / model)
    return results
