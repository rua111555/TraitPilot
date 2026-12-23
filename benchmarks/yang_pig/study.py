"""Audited tools for the public Yang et al. pig GWAS, GigaDB 100894.

The caller is TraitPilot. This file implements individual actions, not a workflow runner.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / ".skill-agent/benchmarks/yang-seven"
DATA = WORK / "data"
OUT = WORK / "results"
RAW = WORK / "tagged/3000_gwas_ok"
GRM = DATA / "pig_grm"
GCTA = WORK / "tools/gcta64"
PLINK = "plink"
TRAITS = ("ttn", "ltn", "rtn", "bf", "lmd", "lmp", "tpd")
QUANT = {"bf", "lmd", "lmp"}
# Yang et al. Table 1: rounded -log10(P) at FDR < 5%, not a fine-mapping threshold.
THRESHOLD = dict(zip(TRAITS, (4.55, 4.81, 4.79, 4.67, 5.36, 5.50, 6.10)))
PAPER_N = dict(zip(TRAITS, (2797,2797,2797,2796,2796,2795,2602)))
MODELS = ("archive", "bole")
SENSITIVITY = "cov_only"
sys.path.insert(0, str(ROOT / "skills/_shared"))
from heritability_gate import checked_summary, sha256


def save(path, obj):
    path.parent.mkdir(exist_ok=True, parents=True)
    tmp = path.with_suffix(".pending")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    tmp.replace(path)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def command(args, log, threads=4):
    log.parent.mkdir(exist_ok=True, parents=True)
    with log.open("w") as stream:
        print(" ".join(map(str, args)), file=stream, flush=True)
        env = dict(os.environ, OPENBLAS_NUM_THREADS=str(threads), OMP_NUM_THREADS=str(threads),
                   MKL_NUM_THREADS=str(threads), LC_ALL="C", PYTHONUTF8="1")
        status = subprocess.run(list(map(str, args)), cwd=WORK, stdout=stream, stderr=subprocess.STDOUT,
                                env=env).returncode
    if status:
        raise ValueError(f"{log.name} exited {status}: {log.read_text(errors='replace')[-900:]}")


def keyed(path):
    df = pd.read_csv(path, sep=r"\s+", header=None, dtype={0:str, 1:str}, index_col=[0,1])
    if not df.index.is_unique or df.isna().any().any():
        raise ValueError(f"重复样本或缺值 {path.name}")
    df.index.names = ["FID", "IID"]
    return df


def checksums():
    return {Path(l.split()[-1]).name:l.split()[0] for l in (DATA/"100894.md5").read_text().splitlines() if l.strip()}


def verify_file(path, manifest):
    md5 = hashlib.md5()
    with path.open("rb") as stream:
        for chunk in iter(lambda:stream.read(1<<20), b""):
            md5.update(chunk)
    if md5.hexdigest() != manifest.get(path.name):
        raise ValueError(f"与 GigaDB MD5 不一致 {path.name}")
    return md5.hexdigest()


def inputs(t):
    return [DATA / (t+"."+e) for e in ["phe","cov"] + (["qcov"] if t in QUANT else [])]


def matrix(t, ids):
    frames = [keyed(f) for f in inputs(t)]
    selected = ids
    for df in frames:
        selected = selected.intersection(df.index, sort=False)
    y = frames[0].loc[selected].iloc[:,0].rename(t)
    cov = frames[1].loc[selected]
    if cov.shape[1] != 3 or len(y) < 2500 or y.nunique() < 3:
        raise ValueError(f"{t} 表型或分类协变量不完整")
    # All released categorical columns are retained without inventing their meaning.
    factors = pd.get_dummies(cov.astype(str), prefix=["c1","c2","c3"], drop_first=True, dtype=float)
    if len(frames) == 3:
        q = frames[2].loc[selected].copy()
        q.columns = ["q1","q2"]
        factors = pd.concat([factors,q],axis=1)
    x = np.c_[np.ones(len(y)), factors.to_numpy(float)]
    if np.linalg.matrix_rank(x) != x.shape[1]:
        raise ValueError(f"{t} 协变量矩阵不满秩")
    return y, factors, [len(df) for df in frames]


def audit():
    manifest = checksums()
    paths = [Path(str(RAW)+"."+ext) for ext in ("bed","bim","fam")]
    paths += [Path(str(GRM)+".grm."+ext) for ext in ("id","bin","N.bin")]
    paths += [p for t in TRAITS for p in inputs(t)]
    evidence = {p.name:verify_file(p,manifest) for p in paths}
    fam = keyed(paths[2])
    grm_ids = [tuple(l.split()) for l in paths[3].read_text().splitlines()]
    if len(fam)!=2797 or len(grm_ids)!=len(fam) or set(grm_ids)!=set(fam.index):
        raise ValueError("GRM 与 FAM 样本不一致")
    bim = pd.read_csv(paths[1],sep=r"\s+",header=None)
    if len(bim)!=258662 or bim[1].duplicated().any() or bim.duplicated([0,3]).any():
        raise ValueError("标记数或唯一性检查未通过")
    results = {}
    for t in TRAITS:
        y, x, raw_n = matrix(t,fam.index)
        target = OUT / "alignment" / t
        target.mkdir(parents=True,exist_ok=True)
        y.to_csv(target/"pheno.tsv", sep="\t")
        x.to_csv(target/"cov.tsv", sep="\t")
        fam.index.difference(y.index).to_frame(index=False).to_csv(target/"excluded.tsv",sep="\t",index=False)
        results[t] = dict(n=len(y), paper_n=PAPER_N[t], input_rows=raw_n, mean=float(y.mean()), sd=float(y.std()),
                          design_columns=len(x.columns), categorical=3, quantitative=2 if t in QUANT else 0)
    save(OUT/"audit.json",dict(input_md5=evidence, n=len(fam), markers=len(bim), traits=results))
    return {"checked":len(paths),"genotypes":[len(fam),len(bim)],"aligned":results}


def panel(model):
    if model in ("archive",SENSITIVITY):
        return RAW, GRM
    target = OUT / "bole_panel"
    return target / "qc", target / "recomputed"


def prepare(model):
    if model == SENSITIVITY:
        raise ValueError("敏感性分析复用原始面板")
    baseline = read(OUT/"audit.json")
    prefix, grm = panel(model)
    if model == "bole":
        prefix.parent.mkdir(exist_ok=True)
        command([PLINK,"--bfile",RAW,"--maf","0.01","--geno","0.05","--mind","0.1","--hwe","1e-6",
                 "--make-bed","--out",prefix],prefix.parent/"qc.stdout")
        command([GCTA,"--bfile",prefix,"--make-grm","--thread-num","8","--out",grm],
                prefix.parent/"grm.stdout",8)
    ids = keyed(Path(str(prefix)+".fam")).index
    other = [tuple(l.split()) for l in Path(str(grm)+".grm.id").read_text().splitlines()]
    if len(other) != len(ids) or set(ids)!=set(other):
        raise ValueError("计算后的 GRM 身份不一致")
    # No sample may be added by the BOLE QC branch.
    if not set(ids).issubset(keyed(Path(str(RAW)+".fam")).index):
        raise ValueError("面板样本来源不明")
    files = [Path(str(prefix)+e) for e in (".bed",".bim",".fam")]
    files += [Path(str(grm)+e) for e in (".grm.bin",".grm.id",".grm.N.bin")]
    n = len(ids)
    m = len(files[1].read_text().splitlines())
    if not m or files[0].stat().st_size != 3 + ((n+3)//4)*m or files[3].stat().st_size != 2*n*(n+1):
        raise ValueError("BED / GRM 长度无效")
    evidence = {str(p):sha256(p) for p in files}
    meta = dict(n=n, markers=m, original_n=baseline["n"], original_markers=baseline["markers"])
    save(OUT/model/"panel.json",dict(meta,files=evidence))
    return meta


def heritability(t):
    folder = OUT/"heritability"/t
    params = dict(bfile=str(RAW),trait=t,heritability=dict(traits=[t],threshold=0,
        pheno=str(OUT/"alignment"/t/"pheno.tsv"), covar=str(OUT/"alignment"/t/"cov.tsv"),
        grm_prefix=str(GRM),autosome_count=18,threads=3))
    save(folder/"run.params.json",params)
    command([sys.executable,ROOT/"skills/gwas-heritability/scripts/heritability.py","--run-dir",folder],
            folder/"stage.log",3)
    result = checked_summary(folder)["traits"][t]
    if result["n"]!=read(OUT/"audit.json")["traits"][t]["n"] or result["decision"]!="continue":
        raise ValueError(f"遗传力门禁未通过 {t}")
    return {k:result[k] for k in ("n","h2","ci_low","ci_high","decision")}


def associations(t,model):
    folder = scan_folder(t,model)
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "compute.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return fit_locked(t, model, folder)


def scan_folder(t,model):
    # Keep the initial single-process scans separate for an independent check.
    base = OUT / model / t
    return base / "distributed" if model=="archive" else base


def split_scan(args, prefix, folder, n, pieces=6):
    """Split the tested markers, never the animals or the precomputed GRM."""
    markers = pd.read_csv(str(prefix)+".bim", sep=r"\s+", header=None, usecols=[1])[1]
    chunks = np.array_split(markers.to_numpy(), pieces)

    def run_part(i):
        part = folder / "parts" / str(i)
        part.mkdir(parents=True, exist_ok=True)
        extract = part / "extract.txt"
        ids = chunks[i].tolist()
        # Repeat one sentinel across partitions to audit identical model fits.
        if i:
            ids.insert(0,markers.iat[0])
        extract.write_text("\n".join(ids)+"\n")
        command([*args, "--extract", extract, "--thread-num", "1", "--out", part/"scan"],
                part/"gcta.stdout", 1)
        log = (part/"gcta.stdout").read_text(errors="replace")
        if f"{n} individuals are in common" not in log:
            raise ValueError(f"{part} 样本数不符")
        frame = load_mlma(part/"scan.mlma")
        if list(frame.SNP) != ids:
            raise ValueError(f"{part} 出现遗漏或乱序")
        return frame

    with concurrent.futures.ThreadPoolExecutor(max_workers=pieces) as pool:
        frames = list(pool.map(run_part,range(pieces)))
    if any(not df.iloc[0].equals(frames[0].iloc[0]) for df in frames[1:]):
        raise ValueError("跨分片的重复标记统计不一致")
    combined = pd.concat([frames[0], *(x.iloc[1:] for x in frames[1:])], ignore_index=True)
    combined.to_csv(folder/"scan.mlma", sep="\t", index=False)
    (folder/"gcta.stdout").write_text("\n".join(
        (folder/"parts"/str(i)/"gcta.stdout").read_text(errors="replace") for i in range(pieces)))


def fit_locked(t,model,folder):
    # All analysis functions exclude the reference P-value directory by construction.
    h2 = checked_summary(OUT/"heritability"/t)["traits"][t]
    if h2["decision"]!="continue":
        raise ValueError("需先完成遗传力检查")
    if model==SENSITIVITY and (t not in QUANT or not (OUT/"comparison"/t/"summary.json").is_file()):
        raise ValueError("只对已比较且有体重协变量的性状做事后敏感性分析")
    panel_file = OUT/("archive" if model==SENSITIVITY else model)/"panel.json"
    cohort = read(panel_file)
    if any(sha256(Path(k))!=v for k,v in cohort["files"].items()):
        raise ValueError("面板或 GRM 改动，请重新核查")
    prefix, grm = panel(model)
    ids = keyed(Path(str(prefix)+".fam")).index
    required = inputs(t)
    if model in ("bole",SENSITIVITY):
        required = required[:2]
    for f in required:
        verify_file(f,checksums())
        ids = ids.intersection(keyed(f).index, sort=False)
    args = [GCTA,"--mlma","--bfile",prefix,"--grm",grm,"--pheno",required[0],"--covar",required[1]]
    if len(required)>2:
        args.extend(["--qcovar",required[2]])
    target = folder/"scan"
    existing = folder/"fit.json"
    fingerprint = [sha256(panel_file), *[sha256(p) for p in required], sha256(GCTA)]
    if existing.exists() and read(existing).get("inputs")==fingerprint:
        validated(t,model)
        return read(existing)
    started = time.time_ns()
    split_scan(args,prefix,folder,len(ids),pieces=14 if model==SENSITIVITY else 6)
    table = target.with_suffix(".mlma")
    if table.stat().st_mtime_ns < started:
        raise ValueError("拒绝旧 MLMA 产物")
    df = load_mlma(table)
    if len(df)!=cohort["markers"]:
        raise ValueError("结果数与面板不符")
    log = (folder/"gcta.stdout").read_text(errors="replace")
    relevant=[line for line in log.splitlines() if "in common" in line or "individuals are in" in line]
    if not any(str(len(ids)) in line for line in relevant):
        raise ValueError(f"GCTA 日志中未核实有效样本数 {len(ids)}，请检查 {folder}/gcta.stdout")
    info = dict(n=len(ids),tested=len(df),top=str(df.loc[df.p.idxmin(),"SNP"]),p=float(df.p.min()),
                rounded_table_hits=int((df.p < 10**(-THRESHOLD[t])).sum()),strict_hits=int((df.p<5e-8).sum()),
                covariates=[p.name for p in required[1:]],source=sha256(table),inputs=fingerprint)
    save(folder/"fit.json",info)
    return info


def load_mlma(path):
    df = pd.read_csv(path,sep=r"\s+")
    if df.duplicated(["Chr","bp"]).any() or df.SNP.duplicated().any() or not df.p.between(0,1).all():
        raise ValueError("无效、重复或缺失的 MLMA 记录")
    return df


def validated(t,model):
    path = scan_folder(t,model)/"scan.mlma"
    info = read(path.with_name("fit.json"))
    if sha256(path)!=info["source"]:
        raise ValueError("模型产物已变化")
    return load_mlma(path)


def status():
    meta = {"audit":(OUT/"audit.json").exists()}
    for model in MODELS:
        meta[model] = {"prepared":(OUT/model/"panel.json").exists(),
                       "GWAS":[t for t in TRAITS if (scan_folder(t,model)/"fit.json").exists()]}
    meta["heritability"]=[t for t in TRAITS if (OUT/"heritability"/t/".done/01.5_heritability.done").exists()]
    for key in ("comparison","interpretation","bole_annotation","review"):
        meta[key]=[t for t in TRAITS if (OUT/key/t/"summary.json").exists()]
    meta["cov_only"]=[t for t in TRAITS if (OUT/SENSITIVITY/t/"fit.json").exists()]
    meta["contrast"]=[t for t in TRAITS if (OUT/"contrast"/t/"summary.json").exists()]
    return meta


def main():
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["audit","prepare","heritability","gwas","compare","annotate","status","contrast","review"])
    p.add_argument("--model", choices=(*MODELS,SENSITIVITY), default="archive")
    p.add_argument("--traits", nargs="+", choices=TRAITS, default=TRAITS)
    opt=p.parse_args()
    if len(set(opt.traits)) != len(opt.traits):
        p.error("重复性状")
    if opt.action=="status":
        return status()
    if opt.action=="audit":
        return audit()
    if opt.action=="prepare":
        return prepare(opt.model)
    def process(t):
        if opt.action=="heritability":
            return heritability(t)
        if opt.action=="gwas":
            return associations(t,opt.model)
        from results import compare, contrast
        from interpret import interpret,review
        if opt.action=="contrast":
            return contrast(t)
        if opt.action=="review":
            return review(t)
        return compare(t) if opt.action=="compare" else interpret(t,opt.model)
    results = {}
    workers = 7 if opt.action=="gwas" else 3
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        jobs = {pool.submit(process,t):t for t in opt.traits}
        for job in concurrent.futures.as_completed(jobs):
            t=jobs[job]
            try:
                results[t]=job.result()
            except Exception as e:
                results[t]={"error":str(e)[:1000]}
            print(t, json.dumps(results[t], ensure_ascii=False), flush=True)
    if any("error" in v for v in results.values()):
        sys.exit(1)


if __name__=="__main__":
    result = main()
    if result is not None:
        print(json.dumps(result,ensure_ascii=False))
