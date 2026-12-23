"""Freeze this run only, audit the stated figures, and build a portable reader copy."""
import base64
from collections import Counter
import hashlib
import json
from pathlib import Path
import zipfile

import markdown
import numpy as np
import openpyxl
import pandas as pd

from study import ROOT, WORK, OUT, TRAITS, QUANT, read, validated, scan_folder, sha256, checksums, verify_file
from publish import REPORT


def verify():
    # The report is a fixed record of this run. Do not issue it for other results.
    frames=pd.read_csv(REPORT/"方案比较.tsv",sep="\t")
    if len(frames)!=17 or frames.duplicated(["trait","model"]).any():
        raise ValueError("方案不完整")
    manifest=checksums()
    audit=[]
    for t in TRAITS:
        ref=WORK/"ref"/f"{t}.pvalue"
        verify_file(ref,manifest)
        reference=pd.read_csv(ref,sep=r"\s+",names=["row","Chr","bp","paper_p"]).set_index(["Chr","bp"]).paper_p
        for model in (("archive","bole","cov_only") if t in QUANT else ("archive","bole")):
            fit=validated(t,model).set_index(["Chr","bp"]).p
            s=frames[(frames.trait==t)&(frames.model==model)].iloc[0]
            hits=set(fit[fit<s.table_cutoff].index)
            paper=set(reference[reference<s.table_cutoff].index)
            matched=reference.loc[fit.index]
            if not (len(fit)==s.matched and fit.idxmin()==reference.idxmin() and
                    len(hits)==s.study_hits and len(hits & paper)==s.shared_hits and
                    len(set(fit.nsmallest(100).index)&set(reference.nsmallest(100).index))==s.top100_overlap and
                    abs((np.log10(fit)-np.log10(matched)).abs().max()-s.max_abs_delta_logp)<1e-9):
                raise ValueError(f"{t} {model} 逐标记复核失败")
            sub={"archive":"interpretation","bole":"bole_annotation","cov_only":"contrast_annotation"}[model]
            folder=OUT/sub/t
            sites=pd.read_csv(folder/"sites.tsv",sep="\t")
            summary=read(folder/"summary.json")
            reports=read(folder/"s6/evidence.json")["sites"]
            if not (len(sites)==summary["annotated"]==len(reports) and
                    set(sites.SNP)=={r["snp"] for r in reports} and
                    set(zip(sites.Chr[sites.table_hit],sites.bp[sites.table_hit]))==hits and
                    (sites.q.lt(.05)|sites.table_hit).all() and
                    "通过离线复核" in (folder/"replay.log").read_text()):
                raise ValueError(f"{t} {model} 注释未对齐")
            audit.append(dict(trait=t,model=model,rows=len(fit),shared=len(hits & paper),hits=len(hits),
                              annotated=len(sites),sha256=sha256(scan_folder(t,model)/"scan.mlma")))
    for model,expected in [("archive",(1810634,631,470,452)),("bole",(1806581,697,461,459)),
                           ("cov_only",(775986,300,149,149))]:
        sub=frames[frames.model==model]
        if tuple(sub[["matched","top100_overlap","study_hits","shared_hits"]].sum())!=expected:
            raise ValueError("静态报告数据已过期 "+model)
    regions=pd.read_csv(REPORT/"S7逐区间.tsv",sep="\t")
    if (len(regions),regions.interval.nunique(),regions.table_hits.gt(0).sum(),regions.q_hits.gt(0).sum(),
            regions.fine_on_panel.sum(),(regions.best_tag==regions.fine_peak).sum())!=(21,14,21,21,13,12):
        raise ValueError("S7 区间汇总不一致")
    peaks=pd.read_csv(REPORT/"VEP峰顶.tsv",sep="\t")
    if peaks.consequences.tolist() != ["ABCD4:intron_variant"]*3+["intergenic_variant","SPDEF:intron_variant",
                                                                 "intergenic_variant","CCBE1:intron_variant"]:
        raise ValueError("峰位 VEP 与报告不符")
    wb=openpyxl.load_workbook(REPORT/"yang-seven.xlsx",read_only=True)
    if wb["七性状"].max_row!=8 or wb["方案比较"].max_row!=18 or wb["前100逐标记"].max_row!=1701:
        raise ValueError("工作簿不完整")
    wb.close()
    pd.DataFrame(audit).to_csv(REPORT/"verified.tsv",sep="\t",index=False)


STYLE="""
body{max-width:1100px;margin:0 auto;padding:4vw;font:17px/1.83 system-ui,'Microsoft YaHei',sans-serif;color:#193549}
h1,h2,h3{line-height:1.42;letter-spacing:.01em} h1{font-size:2.05em;margin:0 0 1em}
h2{margin-top:2em;padding-top:.8em;border-top:2px solid #166898}
a,strong{color:#066f6a} a{text-underline-offset:4px} img{width:100%;height:auto}
div{overflow-x:auto} table{border-collapse:collapse;width:100%;font-size:.88em;line-height:1.6}
th,td{padding:10px;text-align:left;vertical-align:top;border-bottom:1px solid #dce8ed}
th{background:#194a66;color:white;white-space:nowrap}tr:nth-child(even){background:#f1f7f9}
td:first-child{white-space:nowrap}li{margin-bottom:.6em}code{font-size:90%}
@media print{body{font-size:10pt;padding:0}div{overflow:visible}tr,img{break-inside:avoid}h2,h3{break-after:avoid}img{max-height:90vh;object-fit:contain}}
"""


def package():
    raw=(ROOT/"docs/yang-pig-reproduction.md").read_text()
    raw=raw.replace("(figures/","(").replace("-preview.png)",".png)").replace("(validation/","(")
    raw=raw.replace("(traitpilot-briefing.md)","(https://github.com/rua111555/TraitPilot/blob/main/docs/traitpilot-briefing.md)")
    raw=raw.replace("../benchmarks/yang_pig/","code/")
    (REPORT/"README.md").write_text(raw)
    body=markdown.markdown(raw,extensions=["tables","sane_lists"])
    for name in ("manhattan.png","top100.png"):
        encoded=base64.b64encode((REPORT/name).read_bytes()).decode()
        body=body.replace('src="'+name+'"','src="data:image/png;base64,'+encoded+'"')
    body=body.replace("<table>","<div><table>").replace("</table>","</table></div>")
    doc='<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
    doc+='<title>杜洛克猪七性状 GWAS 复现</title><style>'+STYLE+'</style><body>'+body+'</body></html>'
    (REPORT/"index.html").write_text(doc)
    # Include only the public study, never the user's configuration or other sessions.
    for name,src,ext in [("agent",WORK/"agent",{".md",".jsonl"}),("code",Path(__file__).parent,{".md",".R",".py"})]:
        dst=REPORT/name
        dst.mkdir(exist_ok=True)
        for f in src.iterdir():
            if f.is_file() and f.suffix in ext:
                value=f.read_text().replace(str(WORK),"$EXPERIMENT").replace(str(ROOT),"$PROJECT")
                value=value.replace(str(Path.home()),"$HOME")
                (dst/f.name).write_text(value)
    (REPORT/"agent/README.md").write_text(
        "# 原始运行记录\n\n每个 JSONL 是 TraitPilot 的一次模型会话，含原始失败与重试。路径前缀已替换。"
        "fit 为盲算，post 为首次对照，sensitivity 为事后分析，review 为修复后的复核。"
        "模型自然语言输出保留原样，部分中间措辞和汇总范围不够准确。复现数字请以 index.html、工作簿和 verified.tsv 为准。")
    files=[p for p in REPORT.rglob("*") if p.is_file() and p.suffix in {".html",".md",".tsv",".xlsx",".png",".json",".jsonl",".py",".R"}
           and not p.name.endswith("-preview.png")]
    out=REPORT/"yang-seven.zip"
    with zipfile.ZipFile(out,"w",compression=zipfile.ZIP_DEFLATED) as z:
        for p in sorted(files):
            z.write(p,p.relative_to(REPORT))
        z.writestr("SHA256SUMS","\n".join(sha256(p)+"  "+str(p.relative_to(REPORT)) for p in sorted(files))+"\n")
    with zipfile.ZipFile(out) as z:
        if z.testzip() is not None:
            raise ValueError("打包校验失败")
    print(f"Verified 17 GWAS scans, S6 evidence, 21 S7 records, and {len(files)} delivery files.")


if __name__=="__main__":
    verify()
    package()
