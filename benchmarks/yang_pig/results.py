"""Analysis and reference data are joined only after both GCTA branches finish."""
from __future__ import annotations

from pathlib import Path
import numpy as np
import pandas as pd
from scipy.stats import pearsonr, spearmanr

from study import WORK, OUT, MODELS, THRESHOLD, PAPER_N, scan_folder
from study import read, save, command, validated, checksums, verify_file, sha256


def qvalues(p, dst):
    np.savetxt(dst/"p.txt",p,fmt="%.15g")
    command(["Rscript",str(Path(__file__).with_name("fdr.R").resolve()),dst/"p.txt",dst/"q.txt"],
            dst/"fdr.log",1)
    q=np.loadtxt(dst/"q.txt")
    if len(q)!=len(p) or not np.all((0<=q)&(q<=1)):
        raise ValueError("fdrtool 返回无效")
    return q


def neglog(p):
    return -np.log10(np.maximum(1.e-300,p))


def metrics(ref, test, t, folder):
    x = ref.set_index(["Chr","bp"])
    y = test.set_index(["Chr","bp"])
    joined=x.join(y,how="inner",validate="one_to_one")
    if len(joined)!=len(y):
        raise ValueError("发现论文 P 值表无法匹配的坐标")
    top100=x.nsmallest(100,"paper_p").index
    new100=y.nsmallest(100,"p").index
    hits=joined.loc[joined.index.isin(top100)].sort_values("paper_p")
    r1,r2=neglog(joined.paper_p),neglog(joined.p)
    cutoff=10**(-THRESHOLD[t])
    tested = set(joined.index[joined.p < cutoff])
    reference = set(x.index[x.paper_p < cutoff])
    summary = dict(matched=len(joined),missing_reference_rows=len(x)-len(joined),paper_top100_matched=len(hits),
                   top100_overlap=len(top100.intersection(new100)),top100_pearson_logp=float(pearsonr(
                       neglog(hits.paper_p),neglog(hits.p)).statistic),
                   top100_spearman=float(spearmanr(hits.paper_p,hits.p).statistic),
                   full_pearson_logp=float(pearsonr(r1,r2).statistic),
                   max_abs_delta_logp=float((r1-r2).abs().max()),
                   mean_abs_delta_logp=float((r1-r2).abs().mean()),
                   missing_reference_hits=len(reference.difference(joined.index)),
                   paper_rank_of_lead=int(1+(x.paper_p<x.loc[new100[0],"paper_p"]).sum()),
                   paper_p_at_lead=float(x.loc[new100[0],"paper_p"]),
                   p_at_paper_lead=float(y.loc[top100[0],"p"]) if top100[0] in y.index else None,
                   median_abs_delta_logp=float((r1-r2).abs().median()),
                   paper_lead_ties=int((x.paper_p==x.paper_p.min()).sum()),
                   lead_ties=int((y.p==y.p.min()).sum()),
                   in_paper_min_set=bool(x.loc[new100[0],"paper_p"]==x.paper_p.min()),
                   exact_p=int((joined.p==joined.paper_p).sum()),table_cutoff=cutoff,
                   reference_hits=len(reference),study_hits=len(tested),shared_hits=len(tested & reference),
                   paper_lead=":".join(map(str,top100[0])),paper_min_p=float(x.paper_p.min()),
                   lead=":".join(map(str,new100[0])),min_p=float(y.p.min()),
                   same_lead=bool(top100[0]==new100[0]))
    folder.mkdir(parents=True,exist_ok=True)
    hits.to_csv(folder/"paper_top100.tsv",sep="\t")
    x[~x.index.isin(joined.index)].to_csv(folder/"omitted.tsv",sep="\t")
    joined["delta_logp"]=r2-r1
    joined.reset_index().to_csv(folder/"matched.tsv.gz",sep="\t",index=False)
    joined[(joined.p<cutoff)|(joined.paper_p<cutoff)].sort_values("p").to_csv(folder/"signals.tsv",sep="\t")
    return summary


def compare(t):
    fits = {model:validated(t,model) for model in MODELS}
    reference = WORK / "ref" / (t+".pvalue")
    verify_file(reference,checksums())
    df = pd.read_csv(reference,sep=r"\s+",names=["row","Chr","bp","paper_p"])
    if len(df)!=258662 or df.duplicated(["Chr","bp"]).any() or not df.paper_p.between(0,1).all():
        raise ValueError(f"{t} 原文数据无效或标记总数变化：{len(df)}")
    folder=OUT/"comparison"/t
    folder.mkdir(parents=True, exist_ok=True)
    summary={"trait":t,"paper_n":PAPER_N[t],"rounded_logp":THRESHOLD[t],"paper_sha256":sha256(reference)}
    for model, test in fits.items():
        stats=metrics(df,test,t,folder/model)
        stats["n"]=read(scan_folder(t,model)/"fit.json")["n"]
        stats["p_lt_5e8"]=int((test.p<5e-8).sum())
        summary[model]=stats
    scan = fits["archive"]
    scan["q"] = qvalues(scan.p,folder)
    sig=scan[scan.q<.05].sort_values("p")
    sig.to_csv(folder/"fdr05.tsv",sep="\t",index=False)
    summary.update(fdr_n=len(sig),fdr_max_p=float(sig.p.max()) if len(sig) else None)
    save(folder/"summary.json",summary)
    return {m:{k:summary[m][k] for k in ("n","matched","lead","paper_lead","same_lead","top100_overlap",
            "top100_pearson_logp","full_pearson_logp","reference_hits","study_hits","shared_hits")} for m in MODELS} | {"fdr_n":len(sig)}


def contrast(t):
    from study import SENSITIVITY, QUANT
    if t not in QUANT:
        raise ValueError("该性状没有 qcov")
    model=SENSITIVITY
    before=read(OUT/"comparison"/t/"summary.json")
    reference=WORK/"ref"/(t+".pvalue")
    verify_file(reference,checksums())
    test=validated(t,model)
    fit=read(scan_folder(t,model)/"fit.json")
    if fit["n"]!=before["archive"]["n"]:
        raise ValueError("去掉 qcov 改变了分析样本，不能做等样本比较")
    ref=pd.read_csv(reference,sep=r"\s+",names=["row","Chr","bp","paper_p"])
    folder=OUT/"contrast"/t
    stats=metrics(ref,test,t,folder)
    stats["n"]=fit["n"]
    test["q"]=qvalues(test.p,folder)
    stats["fdr_n"]=int((test.q<.05).sum())
    save(folder/"summary.json",stats)
    from interpret import interpret
    annotation=interpret(t,model)
    stats.update({k:annotation[k] for k in ("annotated","regions_hit","regions_total")})
    save(folder/"summary.json",stats)
    return {k:stats[k] for k in ("n","matched","top100_overlap","full_pearson_logp","top100_pearson_logp",
        "max_abs_delta_logp","same_lead","min_p","paper_min_p","study_hits","shared_hits","reference_hits","fdr_n",
        "annotated","regions_hit","regions_total")}
