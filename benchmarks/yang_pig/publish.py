"""Make a workbook and figures solely from completed, verified TraitPilot results."""
from pathlib import Path
import os

from study import WORK, OUT, TRAITS, MODELS, THRESHOLD, PAPER_N, QUANT, read, scan_folder, sha256

os.environ.setdefault("MPLCONFIGDIR",str(WORK/"mpl"))
import matplotlib
matplotlib.use("Agg")
from matplotlib import pyplot as plt
from matplotlib import font_manager
from matplotlib.ticker import MaxNLocator
import pandas as pd
import numpy as np
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter

REPORT=WORK/"report"
C=OUT/"comparison"
I=OUT/"interpretation"
CN=dict(zip(TRAITS,["总乳头数","左乳头数","右乳头数","背膘厚","腰肌深度","瘦肉率","日采食时长"]))
INK="#173348"
GRAY="#536B79"
BLUE="#166898"
TEAL="#058871"
ORANGE="#CA551F"
def logp(p):
    return -np.log10(np.maximum(np.asarray(p),1e-300))


def draw():
    font=Path("/usr/share/fonts/wqy-microhei/wqy-microhei.ttc")
    if font.exists():
        font_manager.fontManager.addfont(str(font))
        plt.rcParams["font.family"]=[font_manager.FontProperties(fname=str(font)).get_name(),"DejaVu Sans"]
    plt.rcParams.update({"text.color":INK,"axes.labelcolor":INK,"xtick.color":GRAY,
                         "ytick.color":GRAY,"axes.unicode_minus":False,"pdf.fonttype":42})
    plt.rcParams["axes.spines.right"]=plt.rcParams["axes.spines.top"]=False
    fig,axs=plt.subplots(7,1,figsize=(15.5,16.4),sharex=True)
    fig.subplots_adjust(top=.912,left=.155,right=.968,bottom=.068,hspace=.16)
    fig.text(.046,.96,"杜洛克猪七性状  /  同一标记面板的全基因组对照",fontsize=22,weight="bold")
    fig.text(.046,.932,"上方   TraitPilot 主分析",color=BLUE,fontsize=13)
    fig.text(.238,.932,"下方   Yang 等公开 P 值",color=TEAL,fontsize=13)
    fig.text(.445,.932,"虚线为原文表 1 近似阈值。上下两侧均为 −log₁₀(P)，每行单独定标。",fontsize=12,color=GRAY)
    dots,axes=plt.subplots(2,4,figsize=(16,8.8))
    dots.subplots_adjust(left=.056,right=.978,top=.825,bottom=.116,wspace=.32,hspace=.46)
    dots.text(.055,.935,"原文排名前 100 的标签 SNP  /  两套方案与公开结果的一致性",fontsize=21,weight="bold")
    dots.text(.055,.887,"横轴为原文，纵轴为本次计算值，均为 −log₁₀(P)。灰色斜线表示完全一致。每个点按相同染色体和坐标配对。",fontsize=12,color=GRAY)
    for i,t in enumerate(TRAITS):
        a=axs[i]
        d=pd.read_csv(C/t/"archive/matched.tsv.gz",sep="\t",usecols=["Chr","bp","paper_p","p"])
        sizes=d.groupby("Chr").bp.max().sort_index()+3_000_000
        start=sizes.cumsum()-sizes
        mids=start+sizes*.5
        x=(d.Chr.map(start)+d.bp).to_numpy()/1e6
        y,z=logp(d.p),logp(d.paper_p)
        cap=max(y.max(),z.max(),THRESHOLD[t])*1.1
        for direction,values,colors in ((1,y,[BLUE,"#7BAFCC"]),(-1,z,[TEAL,"#77BAA4"])):
            for parity,color in enumerate(colors):
                idx=(d.Chr.to_numpy()%2==parity)
                a.scatter(x[idx],direction*values[idx],s=.65,lw=0,alpha=.66,color=color,rasterized=True)
            idx=values>THRESHOLD[t]
            a.scatter(x[idx],direction*values[idx],s=5,lw=0,color=ORANGE,zorder=4,rasterized=True)
            a.axhline(direction*THRESHOLD[t],ls=(0,(4,3)),color=ORANGE,lw=.67)
        a.axhline(0,color="#A9BDC3",lw=.8)
        a.spines[["bottom","left"]].set_visible(False)
        a.set_xlim(-8,sizes.sum()/1e6+5)
        a.set_ylim(-cap,cap)
        yt=max(1,int(cap*.83))
        a.set_yticks([-yt,0,yt],labels=[str(yt),"0",str(yt)])
        a.tick_params(length=0,pad=5,labelsize=9)
        a.text(-.126,.59,t.upper(),transform=a.transAxes,fontsize=16,weight="bold")
        a.text(-.126,.38,CN[t],transform=a.transAxes,fontsize=12)
        peak=d.iloc[np.argmax(y)]
        a.text(-.126,.21,f"{int(peak.Chr)}:{int(peak.bp):,}",transform=a.transAxes,fontsize=9,color=GRAY)
        s=axes.ravel()[i]
        meta=read(C/t/"summary.json")
        series=[]
        for model in MODELS:
            hits=pd.read_csv(C/t/model/"paper_top100.tsv",sep="\t")
            series.append((logp(hits.paper_p),logp(hits.p)))
        lo=min(v.min() for pair in series for v in pair)-.18
        hi=max(v.max() for pair in series for v in pair)+.18
        s.plot([lo,hi],[lo,hi],lw=1,color="#8399A3",zorder=1)
        s.scatter(*series[1],s=17,color=ORANGE,alpha=.65,lw=0,zorder=2)
        s.scatter(*series[0],s=20,edgecolor=BLUE,lw=.9,facecolors="none",zorder=3)
        s.set(xlim=(lo,hi),ylim=(lo,hi))
        s.set_aspect("equal")
        s.xaxis.set_major_locator(MaxNLocator(4))
        s.yaxis.set_major_locator(MaxNLocator(4))
        s.spines[["bottom","left"]].set_color("#A9BDC3")
        s.tick_params(labelsize=9,length=3)
        s.set_title(f"{t.upper()}   {CN[t]}",loc="left",fontsize=13,pad=9,weight="bold")
        for j,model in enumerate(MODELS):
            stat=meta[model]
            s.text(.04,.91-.09*j,f"r = {stat['top100_pearson_logp']:.4f}    n = {stat['paper_top100_matched']}",
                   transform=s.transAxes,fontsize=9,color=(BLUE,ORANGE)[j])
    axs[-1].set_xticks(mids/1e6,labels=[str(c) for c in sizes.index],fontsize=11)
    axs[-1].set_xlabel("常染色体编号  /  Sscrofa11.1",labelpad=10,fontsize=12)
    fig.text(.047,.018,"数据  GigaDB 100894    ·    每侧每性状 258,662 个标签 SNP    ·    左侧坐标为本次主分析的最强信号",fontsize=10,color=GRAY)
    legend=axes[-1,-1]
    legend.axis("off")
    for y,c,label in [(.83,BLUE,"空心圆   原始面板 + 公开 GRM"),(.65,ORANGE,"实心点   BOLE 方法对照")]:
        legend.text(.04,y,label,fontsize=13,color=c,weight="bold")
    legend.text(.04,.45,"r   配对 −log₁₀(P) 的 Pearson 相关\nn   原文前 100 中实际参与比较的数量\n\n只在保留的标记上计算相关。\n两份榜单的重叠数另见工作簿。",va="top",fontsize=11,linespacing=1.62,color=GRAY)
    for name,canvas in [("manhattan",fig),("top100",dots)]:
        canvas.savefig(REPORT/(name+".png"),dpi=155)
        canvas.savefig(REPORT/(name+"-preview.png"),dpi=76)
        plt.close(canvas)


def collect():
    audit=read(OUT/"audit.json")
    overview,panels,web,comparisons,genes,variants=[],[],[],[],[],[]
    sums={name:[] for name in ["regions","sites","leads","region_genes"]}
    other_signals=[]
    for t in TRAITS:
        meta=read(C/t/"summary.json")
        s=meta["archive"]
        a=read(I/t/"summary.json")
        h=read(OUT/"heritability"/t/"out/heritability/summary.json")["traits"][t]
        for key,frames in sums.items():
            frames.append(pd.read_csv(I/t/(key+".tsv"),sep="\t"))
        for model,source in [("bole","bole_annotation"),("cov_only","contrast_annotation")]:
            if model=="cov_only" and t not in QUANT:
                continue
            other_signals.append(pd.read_csv(OUT/source/t/"sites.tsv",sep="\t").assign(model=model))
        overview.append({"性状":t.upper(),"名称":CN[t],"论文N":PAPER_N[t],"主分析N":h["n"],
                         "表型均值":audit["traits"][t]["mean"],"表型SD":audit["traits"][t]["sd"],
                         "SNP遗传力":h["h2"],"CI下限":h["ci_low"],"CI上限":h["ci_high"],
                         "公开最强标记":s["paper_lead"],"公开最小P":s["paper_min_p"],
                         "计算最强标记":s["lead"],"计算最小P":s["min_p"],"全标记r":s["full_pearson_logp"],
                         "前100重叠":s["top100_overlap"],"论文近似阈值":THRESHOLD[t],"公开过线":s["reference_hits"],
                         "本次过线":s["study_hits"],"共同过线":s["shared_hits"],"重估q<0.05":meta["fdr_n"],
                         "S7区间数":a["regions_total"],"区间命中":a["regions_hit"],"LD分组":a["ld_groups"],
                         "峰顶最近基因":a["nearest"],"距离bp":a["nearest_bp"],"峰顶区间":a["lead_region"]})
        for model in (*MODELS, *(["cov_only"] if t in QUANT else [])):
            fit=read(scan_folder(t,model)/"fit.json")
            if sha256(scan_folder(t,model)/"scan.mlma")!=fit["source"]:
                raise ValueError("结果已更改")
            directory=OUT/"contrast"/t if model=="cov_only" else C/t/model
            stats=read(directory/"summary.json") if model=="cov_only" else meta[model]
            panels.append(dict(trait=t,model=model,**stats))
            comparisons.append(pd.read_csv(directory/"paper_top100.tsv",sep="\t").assign(trait=t,model=model))
        w=read(I/t/"web.json")
        web.append(dict(trait=t,lead=w["SNP"],ref=w.get("ref"),alt=w.get("alt"),
                        consequences=" | ".join(w["consequences"]),gaps=" | ".join(w["gaps"])))
        for symbol,hits in w["genes"].items():
            genes.append(dict(trait=t,gene=symbol,reviewed_accession=",".join(
                p["accession"] for p in hits.get("uniprot",[])),GO=",".join(sorted({
                    g for p in hits.get("uniprot",[]) for g in p["go"]})),literature_hits=len(hits.get("literature_leads",[]))))
            for paper in hits.get("literature_leads",[]):
                variants.append(dict(trait=t,gene=symbol,**paper))
    frames={"七性状":pd.DataFrame(overview),"方案比较":pd.DataFrame(panels)}
    for name,cn in zip(sums,["S7逐区间","全部注释标记","LD分组峰","区间基因与S10"]):
        frames[cn]=pd.concat(sums[name],ignore_index=True)
    frames.update({"对照组标记":pd.concat(other_signals,ignore_index=True),
                   "前100逐标记":pd.concat(comparisons,ignore_index=True),"VEP峰顶":pd.DataFrame(web),
                   "物种蛋白":pd.DataFrame(genes),"文献检索线索":pd.DataFrame(variants)})
    with pd.ExcelWriter(REPORT/"yang-seven.xlsx",engine="openpyxl") as writer:
        for name,frame in frames.items():
            if frame.empty:
                frame=pd.DataFrame({"状态":["未获得可核实记录"]})
            frame.to_csv(REPORT/(name+".tsv"),sep="\t",index=False)
            frame.to_excel(writer,sheet_name=name,index=False)
            sheet=writer.sheets[name]
            sheet.freeze_panes="C2"
            sheet.auto_filter.ref=sheet.dimensions
            sheet.row_dimensions[1].height=28
            sheet.sheet_view.showGridLines=False
            for j,key in enumerate(frame.columns,start=1):
                width=max(len(str(key))*1.65,min(49,max(frame[key].astype(str).str.len().max(),12)))
                sheet.column_dimensions[get_column_letter(j)].width=width+3
                for i,cell in enumerate(sheet[get_column_letter(j)],start=1):
                    if cell.data_type=="f":
                        cell.data_type="s"
                    if i==1:
                        cell.font=Font(bold=True,color="FFFFFF")
                        cell.fill=PatternFill("solid",fgColor="184664")
                    elif i%2==0:
                        cell.fill=PatternFill("solid",fgColor="EBF4F6")
                    if i>1 and isinstance(cell.value,float):
                        cell.number_format="0.000000E+00" if abs(cell.value)<.001 else "0.000000"
                    cell.alignment=Alignment(vertical="center")
    print(frames["七性状"].to_string(index=False))


if __name__=="__main__":
    REPORT.mkdir(parents=True,exist_ok=True)
    collect()
    draw()
