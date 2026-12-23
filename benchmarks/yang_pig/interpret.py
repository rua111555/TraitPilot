"""S6 annotation, genotype-based grouping and a separate comparison to Yang S7/S10."""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
import gzip
import hashlib
import io
from pathlib import Path
import re
import sys
import zipfile

import numpy as np
import openpyxl
import pandas as pd

from study import ROOT, WORK, DATA, RAW, OUT, THRESHOLD, TRAITS, SENSITIVITY, command, keyed, read, save, validated
from functional_sources import Sources, ENSEMBL
from gwas_result_evidence import candidate_genes

ASSEMBLY = "Sscrofa11.1"
GFF = DATA / "pig.gff3.gz"
TERMS = dict(zip(TRAITS, ["teat number"]*3 + ["backfat", "loin muscle", "lean meat", "feeding behavior"]))
# Short interpretations of the published text and Table S10. Never add a symbol
# without matching both its genomic location and the phenotype in the supplement.
NOTES = {
    "ABCD4":"参与溶酶体维生素 B12 转运。正文与 S9 提出错义候选，不能由标签 SNP 确定其效应。",
    "VRTN":"与胸椎、肋骨发育有关，可检验躯干分节和乳头数共同变化的假说。",
    "PROX2":"同源盒调控因子，可能涉及细胞命运和体轴发育。S9 列有错义候选。",
    "HMGA1":"与染色质调控、葡萄糖利用及脂肪细胞分化有关，可作为脂肌分配候选。",
    "NUDT3":"参与信号核苷酸代谢，存在胰岛素信号相关线索。",
    "TCF21":"参与前脂肪细胞分化，可检验与背膘沉积的关系。",
    "PRDM16":"参与肌母细胞与棕色脂肪细胞命运调节。猪瘦肉率机制仍需单独验证。",
    "TAS1R3":"与甜味及鲜味感受有关，从营养感知到瘦肉率的联系仍属假说。",
    "PRKCZ":"涉及细胞分化、增殖及分泌，缺乏该位点的性状特异机制证据。",
    "RNF152":"参与溶酶体相关的 mTORC1 调控，营养信号与采食时长的联系尚待验证。",
    "PHLPP1":"涉及 PI3K/AKT 信号，该通路的报道不能证明猪采食或背膘机制。",
    "FGF14":"与神经兴奋性相关，S10 还列出既往乳头数关联。",
    "RSPO3":"涉及 Wnt 信号与发育，可用于检验组织发育假说。",
    "CRK":"涉及细胞黏附与迁移，缺乏乳头发育的直接证据。",
    "SPHK1":"参与鞘脂代谢和细胞迁移，未证实乳头数效应。",
    "PIGN":"在细胞有丝分裂中有作用，尚无该信号改变采食行为的直接证据。",
}


def supplement(n):
    raw=(WORK/"research/paper.zip").read_bytes()
    if hashlib.md5(raw).hexdigest() != "bcac234a0daf14b9a407594280ade04b":
        raise ValueError("论文附表校验失败")
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        data=archive.read(f"Supplementary Table S{n}.xlsx")
    return list(openpyxl.load_workbook(io.BytesIO(data),data_only=True).active.values)


def intervals(rows):
    for line, r in enumerate(rows[2:23],start=3):
        if r[0]:
            trait = r[0].strip().lower()
        parts = [tuple(int(v.replace(",","")) for v in values)
                 for values in re.findall(r"(\d+):([\d,]+)-([\d,]+)", r[1])]
        chrom, pos = map(int,r[2].replace(",","").split(":"))
        if not parts or any(c!=chrom or lo>hi for c,lo,hi in parts) or trait not in TRAITS:
            raise ValueError(f"S7 第 {line} 行区间无效")
        yield line,trait,parts,chrom,pos


def group_ld(t, signals, model):
    # Pairwise-complete unphased genotype dosage r², in the actual joined cohort.
    fam = keyed(Path(str(RAW)+".fam")).index
    sample = pd.read_csv(OUT/"alignment"/t/"pheno.tsv",sep="\t",dtype=str)
    selected = fam.isin(pd.MultiIndex.from_frame(sample[["FID","IID"]]))
    if selected.sum() != len(sample):
        raise ValueError("LD 样本集合不一致")
    if model=="bole":
        selected &= fam.isin(keyed(OUT/"bole_panel/qc.fam").index)
    from study import scan_folder
    if int(selected.sum())!=read(scan_folder(t,model)/"fit.json")["n"]:
        raise ValueError("LD 样本量与模型不一致")
    bim = pd.read_csv(str(RAW)+".bim", sep=r"\s+", header=None)
    index = dict(zip(bim[1],bim.index))
    with open(str(RAW)+".bed","rb") as f:
        if f.read(3)!=b"\x6c\x1b\x01":
            raise ValueError("需要 SNP-major BED")
    bed = np.memmap(str(RAW)+".bed", mode="r",dtype="u1",offset=3,shape=(len(bim),(len(fam)+3)//4))
    def dosage(snp):
        row = bed[index[snp]]
        codes=((row[:,None] >> np.array([0,2,4,6])) & 3).ravel()[:len(fam)]
        return np.array([2.,np.nan,1.,0.])[codes[selected]]
    leads = defaultdict(list)
    result = []
    for item in signals.sort_values(["p","Chr","bp"]).itertuples():
        x=dosage(item.SNP)
        if abs(np.nanmean(x)/2-item.Freq)>1e-5 and abs(1-np.nanmean(x)/2-item.Freq)>1e-5:
            raise ValueError(f"{item.SNP} 基因型频率与 GCTA 不符")
        for pos, snp, y in leads[item.Chr]:
            if abs(item.bp-pos)>1_000_000:
                continue
            keep=np.isfinite(x)&np.isfinite(y)
            r2 = float(np.corrcoef(x[keep],y[keep])[0,1]**2)
            if r2>=.2:
                break
        else:
            snp, r2 = item.SNP, 1.
            leads[item.Chr].append((item.bp,snp,x))
        result.append(dict(SNP=item.SNP,ld_lead=snp,r2=r2))
    return pd.DataFrame(result)


def feature_types(signals):
    # These feature overlaps do not infer the coding effect of an allele.
    out = defaultdict(set)
    categories={"CDS","exon","five_prime_UTR","three_prime_UTR","gene","pseudogene","mRNA","lnc_RNA"}
    for chrom,sites in signals.groupby("Chr"):
        positions = sorted(sites.bp)
        path=WORK/f"research/Sus_scrofa.Sscrofa11.1.113.primary_assembly.{chrom}.gff3.gz"
        with gzip.open(path,"rt") as stream:
            for line in stream:
                if line.startswith("#"):
                    continue
                cols=line.split("\t",5)
                if cols[2] in categories:
                    for pos in positions[bisect_left(positions,int(cols[3])):bisect_right(positions,int(cols[4]))]:
                        out[chrom,pos].add(cols[2])
    return out


def s7_analysis(t, scan, folder):
    s10={name:i for i,r in enumerate(supplement(10)[2:],start=3)
         if r[0] and t.upper() in re.findall(r"[A-Z]+",str(r[1])) for name in str(r[0]).split("/")}
    qtls, evidence, links = [], [], []
    for i,trait,parts,c,peak in intervals(supplement(7)):
        if t!=trait:
            continue
        subset=scan.loc[scan.Chr==c]
        inside=np.zeros(len(subset),bool)
        distance=np.full(len(subset),10**10)
        genes=set()
        for _,lo,hi in parts:
            links.append(dict(species="sus_scrofa",assembly=ASSEMBLY,kind="qtl",chrom=c,start=lo,end=hi,
                              source="Yang et al. giab048",release="2021",record=f"S7:{i}",trait=t))
            inside |= subset.bp.between(lo,hi).to_numpy()
            distance=np.minimum(distance,np.maximum(0,np.maximum(lo-subset.bp.to_numpy(),subset.bp.to_numpy()-hi)))
            genes.update(candidate_genes(GFF,(str(c),lo,hi)))
        hits=subset.loc[inside].sort_values("p")
        best=hits.iloc[0] if len(hits) else None
        sig=subset.table_hit.to_numpy()
        found=sorted({g[5] for g in genes if g[5] in s10})
        qtls.append(dict(trait=t,S7=i,interval=",".join(f"{ch}:{lo}-{hi}" for ch,lo,hi in parts),
            fine_peak=f"{c}:{peak}",fine_in_interval=any(lo<=peak<=hi for _,lo,hi in parts),
            fine_on_panel=bool((subset.bp==peak).any()),tags=len(hits),table_hits=int(hits.table_hit.sum()),
            q_hits=int((hits.q<.05).sum()),paper_tag_hits=int(hits.paper_hit.sum()),
            best_tag=best.SNP if best is not None else "",p=float(best.p) if best is not None else None,
            reference_p=float(best.paper_p) if best is not None else None,
            bp_from_fine=abs(int(best.bp)-peak) if best is not None else None,
            closest_hit_to_interval_bp=int(distance[sig].min()) if sig.any() else None,
            S10_genes=",".join(found)))
        for _,lo,hi,strand,ident,name,_ in sorted(genes):
            evidence.append(dict(trait=t,S7=i,chrom=c,begin=lo,end=hi,gene=name,id=ident,strand=strand,
                S10=s10.get(name),distance_to_best_bp=max(0,lo-int(best.bp),int(best.bp)-hi) if best is not None else None,
                note=NOTES.get(name,"") if name in s10 else "",hits=qtls[-1]["table_hits"]))
    pd.DataFrame(qtls).to_csv(folder/"regions.tsv",sep="\t",index=False)
    pd.DataFrame(evidence).to_csv(folder/"region_genes.tsv",sep="\t",index=False)
    pd.DataFrame(links).to_csv(folder/"qtl.tsv",sep="\t",index=False)
    return qtls,evidence


def online_lead(t, lead, folder, targets, replay=None):
    cfg=dict(species="sus_scrofa",assembly=ASSEMBLY,online=True,literature_term=TERMS[t],max_queries=9)
    src=Sources(cfg,replay)
    result={"SNP":lead.SNP,"genes":{},"consequences":[]}
    chrom=str(lead.Chr)
    pos=int(lead.bp)
    try:
        if src.assembly_info():
            info=src.query("Ensembl sequence", f"{ENSEMBL}/sequence/region/sus_scrofa/{chrom}:{pos}..{pos}:1",
                           {"content-type":"application/json"})
            ref=(info or {}).get("seq","").upper()
            alleles={lead.A1,lead.A2}
            if ref in alleles and len(alleles)==2 and alleles <= set("ACGT"):
                alt=(alleles-{ref}).pop()
                result.update(ref=ref,alt=alt)
                tr=src.consequences(dict(chrom=chrom,pos=pos,ref=ref,alt=alt))
                result["consequences"]=sorted({((x.get("gene_symbol") or x.get("gene_id",""))+":"+term).lstrip(":")
                    for x in tr for term in x.get("consequence_terms",[])})
            else:
                src.gaps.add("参考碱基无返回或与 BIM 不符")
    except (ValueError, KeyError, TypeError) as e:
        src.gaps.add(str(e))
    for symbol in targets[:2]:
        result["genes"][symbol]=src.gene(symbol)
    result["gaps"]=sorted(src.gaps)
    save(folder/"web.json",result)
    if replay is None:
        save(folder/"responses.json",src.responses)
    return result


def interpret(t,model="archive"):
    extra=model==SENSITIVITY
    control=model=="bole"
    comp=OUT/("contrast" if extra else "comparison")/t
    meta=read(comp/"summary.json")
    stats=meta if extra else meta[model]
    scan=validated(t,model)
    parent=comp if extra else comp/model
    joined=pd.read_csv(parent/"matched.tsv.gz",sep="\t",usecols=["Chr","bp","paper_p"])
    scan=scan.merge(joined,on=["Chr","bp"],how="left",sort=False,validate="one_to_one")
    if control:
        from results import qvalues
        scan["q"]=qvalues(scan.p,parent)
    else:
        scan["q"]=np.loadtxt(comp/"q.txt")
    scan["table_hit"]=scan.p<10**(-THRESHOLD[t])
    scan["paper_hit"]=scan.paper_p<10**(-THRESHOLD[t])
    if scan.paper_p.isna().any() or int(scan.table_hit.sum())!=stats["study_hits"]:
        raise ValueError("比较和注释的标记不一致")
    folder=OUT/("contrast_annotation" if extra else "bole_annotation" if control else "interpretation")/t
    folder.mkdir(parents=True,exist_ok=True)
    qtls, genes=s7_analysis(t,scan,folder)
    signals=scan.loc[scan.table_hit|(scan.q<.05)].sort_values("p")
    exploratory=signals.empty
    if exploratory:
        signals=scan.nsmallest(1,"p")
    signals=signals.merge(group_ld(t,signals,model),on="SNP",validate="one_to_one")
    signals["trait"]=t
    signals["significant_p_by_model"]=model+"="+signals.p.astype(str)
    signals.rename(columns={"SNP":"snp","Chr":"chrom","bp":"pos"}).to_csv(folder/"input.tsv",sep="\t",index=False)
    cfg=dict(species="sus_scrofa",assembly=ASSEMBLY,gff=str(GFF),flank_bp=100000,
             evidence=str(folder/"qtl.tsv"),online=False)
    save(folder/"config.json",cfg)
    args=[sys.executable,ROOT/"skills/gwas-functional-annotation/scripts/annotate.py",
          "--config",folder/"config.json","--signals",folder/"input.tsv","--out-dir",folder/"s6"]
    command(args,folder/"annotation.log",1)
    command([*args,"--verify-only"],folder/"replay.log",1)
    sites=read(folder/"s6/evidence.json")["sites"]
    if [s["snp"] for s in sites] != list(signals.SNP):
        raise ValueError("S6 位点顺序或数量不一致")
    features=feature_types(signals)
    brief=[]
    for s in sites:
        nearest=sorted((p["distance_bp"],k) for k,v in s["candidates"].items() for p in v["position"])
        types=features[int(s["chrom"]),s["pos"]]
        brief.append(dict(nearest=",".join(k for d,k in nearest if d==nearest[0][0]),
                          distance_bp=nearest[0][0] if nearest else None,
                          overlap=",".join(sorted(types)) or "no_gene_feature",
                          S7=",".join(sorted(set(a["record"] for a in s["interval_qtl"])))))
    signals=pd.concat([signals.reset_index(drop=True),pd.DataFrame(brief)],axis=1)
    signals.to_csv(folder/"sites.tsv",sep="\t",index=False)
    leads=signals.loc[signals.SNP==signals.ld_lead]
    leads.to_csv(folder/"leads.tsv",sep="\t",index=False)
    lead=leads.iloc[0]
    selected=[g for g in genes if g["note"] and g["hits"]]
    selected.sort(key=lambda g:(f"S7:{g['S7']}" not in lead.S7.split(","),list(NOTES).index(g["gene"])))
    targets=list(dict.fromkeys([g["gene"] for g in selected]+[e for e in lead.nearest.split(",") if e and ":" not in e]))
    snapshot=folder/"responses.json"
    online=({"consequences":[],"gaps":["对照组只执行本地注释"],"genes":{}}
            if extra or control else online_lead(t,lead,folder,targets,
                replay=read(snapshot) if snapshot.is_file() else None))
    result=dict(trait=t,model=model,annotated=len(signals),ld_groups=len(leads),exploratory=exploratory,
        regions_total=len(qtls),regions_hit=sum(bool(a["table_hits"]) for a in qtls),
        regions_q=sum(bool(a["q_hits"]) for a in qtls),lead=lead.SNP,nearest=lead.nearest,
        nearest_bp=None if pd.isna(lead.distance_bp) else int(lead.distance_bp),feature=lead.overlap,
        lead_region=lead.S7,vep=online["consequences"][:5],web_gaps=online["gaps"],
        region_candidates=[f"S7:{g['S7']} {g['gene']} {g['note']}" for g in selected[:5]],
        reviewed={g:[p["accession"] for p in x.get("uniprot",[])] for g,x in online["genes"].items()},
        literature={g:[p.get("doi",p.get("pmid")) for p in x.get("literature_leads",[])] for g,x in online["genes"].items()})
    save(folder/"summary.json",result)
    return result


def review(t):
    """Replay the validated public lead requests, then annotate the distinct QC panel."""
    from study import QUANT
    main=interpret(t)
    ctrl=interpret(t,"bole")
    scores=read(OUT/"comparison"/t/"summary.json")
    info={m:{key:scores[m][key] for key in ("n","lead","min_p","paper_min_p","full_pearson_logp",
        "top100_overlap","shared_hits","reference_hits","study_hits","max_abs_delta_logp")} for m in ("archive","bole")}
    if t in QUANT:
        after=read(OUT/"contrast"/t/"summary.json")
        info["cov_only"]={k:after[k] for k in ("n","min_p","top100_overlap","max_abs_delta_logp","shared_hits","study_hits")}
    info["primary_evidence"]=main
    info["control_evidence"]={k:ctrl[k] for k in ("annotated","ld_groups","regions_hit","regions_total","lead","nearest")}
    info["q_hits"]=scores["fdr_n"]
    save(OUT/"review"/t/"summary.json",info)
    return info
