"""Group observed genotypes, annotate verified coordinates with S6 and report comparable outcomes."""

from __future__ import annotations

from collections import defaultdict
import re

import numpy as np
import pandas as pd
from scipy.stats import chi2

from batch_design import path_for, read_table, samples, read_object, save, require, run
from batch_association import read_mlma
from lead_audit import audit
import biological_review as biology
from functional_sources import Sources, ENSEMBL
import locus_evidence


def group_ld(plan, t, hits):
    """Greedy, pairwise-complete dosage r² within 1 Mb, restricted to actual phenotype IDs."""
    fam = samples(read_table(path_for(plan.prefix, "fam"), False)).index
    ids = samples(read_table(plan.root / "prepare" / t / "pheno.tsv")).index
    keep = fam.isin(ids)
    require(int(keep.sum()) == len(ids), "LD 样本与表型不符")
    bim = read_table(path_for(plan.prefix, "bim"), False)
    bed = np.memmap(
        path_for(plan.prefix, "bed"), mode="r", dtype="u1", offset=3, shape=(len(bim), (len(fam) + 3) // 4)
    )
    idx = dict(zip(bim[1], bim.index))
    groups = defaultdict(list)
    rows = []
    for row in hits.itertuples():
        packed = bed[idx[row.SNP]]
        codes = ((packed[:, None] >> np.arange(0, 8, 2)) & 3).ravel()[: len(fam)]
        x = np.array([2.0, np.nan, 1.0, 0.0])[codes[keep]]
        freq = float(np.nanmean(x) / 2)
        require(min(abs(freq - row.Freq), abs(1 - freq - row.Freq)) < 1.0e-5, "LD 分型频率不符 " + row.SNP)
        for pos, lead, y in groups[row.Chr]:
            if abs(pos - row.bp) > 1_000_000:
                continue
            selected = np.isfinite(x) & np.isfinite(y)
            if selected.sum() < 3 or np.ptp(x[selected]) == 0 or np.ptp(y[selected]) == 0:
                continue
            r2 = float(np.corrcoef(x[selected], y[selected])[0, 1] ** 2)
            if r2 >= 0.2:
                break
        else:
            lead, r2 = row.SNP, 1.0
            groups[row.Chr].append((row.bp, lead, x))
        rows.append((lead, r2))
    return hits.assign(ld_lead=[r[0] for r in rows], r2=[r[1] for r in rows])


def map_rsid(source, row):
    if not re.fullmatch(r"rs[0-9]{1,15}", row.SNP):
        return None, "不是可核实的 rsID"
    data = source.query(
        "Ensembl variation",
        f"{ENSEMBL}/variation/{source.species}/{row.SNP}",
        {"content-type": "application/json"},
    )
    if not data or data.get("name") != row.SNP:
        return None, "无同名变异记录"
    sites = [
        x
        for x in data.get("mappings", [])
        if x.get("assembly_name") == source.assembly
        and x.get("coord_system") == "chromosome"
        and str(x.get("seq_region_name")) == str(row.Chr)
        and x.get("start") == x.get("end")
        and x.get("strand") == 1
    ]
    if len(sites) != 1:
        return None, "目标组装无唯一同染色体正链映射"
    site = sites[0]
    alleles = site.get("allele_string", "").split("/")
    pair = {row.A1, row.A2}
    if len(pair) != 2 or len(alleles) != 2 or not all(re.fullmatch("[ACGT]", a) for a in alleles):
        return None, "不是双等位 SNV"
    if set(alleles) == pair:
        orientation = "同一等位集合"
    elif {a.translate(str.maketrans("ACGT", "TGCA")) for a in pair} == set(alleles):
        orientation = "互补等位集合，未换算效应方向"
    else:
        return None, "等位基因不一致"
    return dict(chrom=str(row.Chr), pos=int(site["start"]), ref=alleles[0], alt=alleles[1]), orientation


def signal(t, row, coords):
    return dict(trait=t, snp=row.SNP, significant_p_by_model=str(row.p), **coords)


def sensitivity(plan, t, model, d, lead, selected):
    """Post hoc diagnostic, same GRM, covariates and SNP. Never replace the primary result."""
    src = plan.root / "prepare" / t
    n = len(read_table(src / "pheno.tsv"))
    if n < 6:
        return dict(reason="样本过少，未复算")
    remove = d / "excluded_for_check.txt"
    remove.write_text(selected["fid"] + "\t" + selected["iid"] + "\n")
    remove.chmod(0o600)
    variants = d / "check_snps.txt"
    # Some GCTA builds require more than one marker when loading the panel.
    with path_for(plan.prefix, "bim").open() as f:
        ids = [line.split()[1] for _, line in zip(range(2), f)]
    variants.write_text("\n".join(dict.fromkeys([lead, *ids])) + "\n")
    args = [
        "gcta64",
        "--mlma",
        "--bfile",
        plan.prefix,
        "--grm",
        plan.grm,
        "--pheno",
        src / "pheno.txt",
        "--remove",
        remove,
        "--extract",
        variants,
        "--autosome-num",
        plan.autosomes,
        "--thread-num",
        1,
        "--out",
        d / "leave_one",
    ]
    for option, path in [("--covar", src / "covar.txt"), ("--qcovar", src / (model + ".qcov"))]:
        if path.exists():
            args.extend([option, path])
    log = d / "leave_one.stdout"
    run(args, log)
    require(
        re.search(rf"(?m)^{n - 1} individuals are in common\b", log.read_text(errors="replace")),
        "单个体排除复算样本量不符",
    )
    test = read_mlma(d / "leave_one.mlma")
    row = test[test.SNP == lead]
    if row.empty:
        return dict(reason="排除后原峰不可检验")
    original = read_object(plan.root / "associate/summary.json")[t][model]
    require(
        (int(row.iloc[0].Chr), int(row.iloc[0].bp)) == (original["chrom"], original["bp"]),
        "单个体排除复算坐标不一致",
    )
    p = float(row.iloc[0].p)
    rule, level = next(iter(original["rule"].items()))
    cutoff = level / original["tested"] if rule == "bonferroni" else level
    decision = (
        "仅报告 P，局部复算无法重估 BH"
        if rule == "bh"
        else ("仍达到原阈值" if p < cutoff else "不再达到原阈值，信号对单个体敏感")
    )
    return dict(snp=lead, n=n - 1, p=p, decision=decision)


def evidence(plan, t, model, d, hits):
    ann = plan.ann
    fields = ["trait", "snp", "chrom", "pos", "ref", "alt", "significant_p_by_model"]
    core = dict(species=plan.cfg["species"], assembly=ann.get("assembly", plan.cfg["assembly"]))
    core.update(
        {k: ann[k] for k in ("gff", "assembly_report", "evidence", "vcf", "flank_bp", "tissue") if k in ann}
    )
    cfg = dict(core, online=ann.get("online", False), max_queries=ann.get("max_queries", 40))
    if cfg["online"]:
        cfg["prioritize_variants"] = True
    if plan.traits[t].get("literature_term"):
        cfg["literature_term"] = plan.traits[t]["literature_term"]
    source = Sources(cfg)
    leads = hits[hits.SNP == hits.ld_lead]
    priority = leads.head(ann.get("max_leads", 5))
    gaps = []
    entries = []
    mapping = []
    if plan.remap and len(priority):
        if source.assembly_info():
            for row in priority.itertuples():
                coords, reason = map_rsid(source, row)
                mapping.append({"snp": row.SNP, "input_bp": row.bp, "status": reason, "target": coords})
                if coords:
                    entries.append(signal(t, row, coords))
                else:
                    gaps.append(row.SNP + " " + reason)
        else:
            gaps.append("未核实目标组装")
    elif core["assembly"] != "unknown":
        for row in (priority if cfg["online"] else hits).itertuples():
            coords = dict(chrom=str(row.Chr), pos=int(row.bp), ref="", alt="")
            if cfg["online"] and ann.get("forward_strand") and "vcf" not in ann and source.assembly_info():
                # BIM A1 is an effect allele, never automatically a reference.
                region = f"{row.Chr}:{row.bp}..{row.bp}:1"
                data = source.query(
                    "Ensembl sequence",
                    f"{ENSEMBL}/sequence/region/{source.species}/{region}",
                    {"content-type": "application/json"},
                )
                bases = {row.A1, row.A2}
                ref = (data or {}).get("seq", "").upper()
                if len(bases) == 2 and bases <= set("ACGT") and ref in bases:
                    coords.update(ref=ref, alt=(bases - {ref}).pop())
                else:
                    gaps.append(row.SNP + " 参考碱基未核实，仅提交位置")
            entries.append(signal(t, row, coords))
    elif len(hits):
        gaps.append("缺少可靠组装，只报告关联与 LD")
    save(d / "mapping.json", dict(records=mapping, responses=source.responses, gaps=sorted(source.gaps)))
    gaps.extend(source.gaps)
    budget = cfg["max_queries"] - len(source.responses)
    if budget <= 0:
        cfg["online"] = False
        gaps.append("查询预算已用尽")
    else:
        cfg["max_queries"] = budget

    def perform(name, records, settings):
        table = d / (name + ".tsv")
        pd.DataFrame(records, columns=fields).to_csv(table, sep="\t", index=False)
        extra = [d / "mapping.json"]
        locus_evidence.run(table, settings, extra, d / name)
        return locus_evidence.verify(table, settings, extra, d / name)

    checked = perform("s6", entries, cfg)
    views = [checked]
    if ann.get("online") and not plan.remap and any(k in ann for k in ("gff", "evidence", "vcf")):
        all_sites = [
            signal(t, row, dict(chrom=str(row.Chr), pos=int(row.bp), ref="", alt=""))
            for row in hits.itertuples()
        ]
        views.append(perform("local", all_sites, dict(core, online=False)))
    annotated = set()
    mapped = set()
    nearby = {}
    for view in views:
        gaps.extend(view["gaps"])
        for site in view["sites"]:
            mapped.add(site["snp"])
            if site["candidates"] or site.get("variant_terms"):
                annotated.add(site["snp"])
            if site["snp"] not in set(priority.SNP):
                continue
            genes = []
            for name, g in list(site["candidates"].items())[:4]:
                terms = sorted({term for x in g["transcripts"] for term in x["consequence_terms"]})
                distances = [p["distance_bp"] for p in g["position"]]
                genes.append(
                    dict(
                        gene=name,
                        consequences=terms,
                        distance=min(distances, default=None),
                        protein=[p["accession"] for p in g.get("uniprot", [])],
                        papers=[r.get("doi") or r.get("id") for r in g.get("literature_leads", [])][:2],
                    )
                )
            nearby.setdefault(
                site["snp"],
                dict(
                    position=site["chrom"] + ":" + str(site["pos"]),
                    terms=site.get("variant_terms", []),
                    candidates=genes,
                ),
            )
    if len(mapped) < len(hits):
        gaps.append("部分过线标记未作位置注释，见查询范围与映射记录")
    lead_sites = [dict(snp=r.SNP, chrom=r.Chr, pos=r.bp) for r in leads.itertuples()]
    audits = audit(
        plan.prefix,
        plan.root / "prepare" / t / "pheno.tsv",
        t,
        lead_sites,
        plan.cfg["assembly"],
        None if plan.remap else ann.get("vcf"),
        plan.review.get("trace"),
    )
    if audits and audits[0].get("selected"):
        first = audits[0]["selected"][0]
        if "表型极值" in first["flags"] or len(first["flags"]) > 1:
            if audits[0]["descriptive_only"]["leave_one_slope"] is None:
                audits[0]["sensitivity"] = dict(reason="排除后缺少足够有效分型或剂量无变异，原峰不可检验")
            else:
                audits[0]["sensitivity"] = sensitivity(plan, t, model, d, audits[0]["snp"], first)
    groups = dict(zip(hits.SNP, hits.ld_lead))
    review_config = dict(plan.review)
    if plan.traits[t].get("literature_term"):
        review_config["literature_term"] = plan.traits[t]["literature_term"]
    args = (plan.cfg["species"], core["assembly"], t, views, groups, audits, review_config)
    result = biology.review(*args)
    biology.store(d, [result])
    biology.store(
        d,
        [
            biology.review(
                *args, replay=result["enrichment"]["responses"], gene_replay=result["gene_responses"]
            )
        ],
        check=True,
    )
    return dict(
        review=biology.summary(result),
        hits=len(hits),
        ld_groups=len(leads),
        submitted=len(mapped),
        supported=len(annotated),
        target=core["assembly"],
        leads=nearby,
        gaps=sorted(set(gaps))[:12],
    )


def annotate(plan, folder):
    scans = read_object(plan.root / "associate/summary.json")
    results = {}
    for t, models in scans.items():
        if models.get("skipped"):
            continue
        results[t] = {}
        for model, meta in models.items():
            d = folder / t / model
            d.mkdir(parents=True, exist_ok=True)
            path = plan.root / "associate" / t / model / "signals.tsv"
            hits = pd.read_csv(path, sep="\t", dtype={"SNP": str}, keep_default_na=False)
            require(len(hits) == meta["hits"], "显著标记数与本模型不一致")
            groups = group_ld(plan, t, hits)
            groups.to_csv(d / "ld.tsv", sep="\t", index=False)
            results[t][model] = evidence(plan, t, model, d, groups)
    return results


def plot(test, d, title):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    xs = test.groupby("Chr").bp.max().sort_index()
    offsets = xs.cumsum() - xs
    x = test.bp + test.Chr.map(offsets)
    y = -np.log10(test.p.clip(lower=1e-300))
    fig, (a, b) = plt.subplots(
        1, 2, figsize=(12, 3.6), gridspec_kw={"width_ratios": [3, 1]}, layout="constrained"
    )
    for chrom, chunk in test.groupby("Chr"):
        a.scatter(x.loc[chunk.index], y.loc[chunk.index], s=3, color=("#12658b", "#62a6b3")[chrom % 2], lw=0)
    a.set_xticks(offsets + xs / 2, xs.index, fontsize=7)
    a.set(xlabel="Chromosome", ylabel="-log10(P)", title=title)
    rank = -np.log10((np.arange(len(y)) + 0.5) / len(y))
    b.scatter(rank, np.sort(y)[::-1], s=5, color="#117e70", lw=0)
    b.plot([0, max(rank)], [0, max(rank)], ls="--", lw=0.9, color="#b35436")
    b.set(xlabel="Expected -log10(P)", ylabel="Observed -log10(P)", title="Q-Q")
    fig.savefig(d, dpi=155)
    plt.close(fig)
    return float(chi2.isf(np.median(test.p), 1) / chi2.ppf(0.5, 1))


def report(plan, folder):
    prep = read_object(plan.root / "prepare/summary.json")
    h2 = read_object(plan.root / "heritability/summary.json")
    scans = read_object(plan.root / "associate/summary.json")
    ann = read_object(plan.root / "annotate/summary.json")
    refs = read_object(plan.root / "compare/summary.json") if "compare" in plan.steps else {}
    result = {}
    lines = [
        "# GWAS 分析报告",
        "",
        f"{plan.cfg['species']} / {plan.cfg['assembly']} · GCTA MLMA · {prep['markers']} 个标记",
        "按性状完整记录拟合。SNP 遗传力及区间对应主模型。LD 使用 1 Mb 内样本剂量 r² ≥ 0.2 分组，不能推断条件独立或因果。",
        "参考 P 值按同组装坐标配对，不推断效应方向。未提供对照的性状只作独立分析。",
        "",
    ]
    rows = []
    for t, models in scans.items():
        h = h2[t]
        lines.extend(
            [
                f"## {t}",
                f"N = {h['n']}，h² = {h['h2']:.4f}，95% CI [{h['ci_low']:.4f}, {h['ci_high']:.4f}]，门控 {h['decision']}。",
            ]
        )
        result[t] = {"heritability": h}
        if models.get("skipped"):
            lines.append("按清单跳过关联与解读。")
            continue
        for model, stats in models.items():
            test = read_mlma(plan.root / "associate" / t / model / "scan.mlma")
            ev = ann[t][model]
            paired = refs.get(t, {}).get(model)
            name = t + "-" + model + ".png"
            inflation = plot(test, folder / name, t + " / " + model)
            lead = ev["leads"].get(stats["lead"])
            result[t][model] = dict(
                review=ev.get("review"),
                review_brief=biology.brief(ev["review"]) if ev.get("review") else None,
                scan=stats,
                comparison=paired,
                ld_groups=ev["ld_groups"],
                supported=ev["supported"],
                annotation_assembly=ev["target"],
                peak_evidence=lead,
                gaps=ev["gaps"],
                lambda_gc=inflation,
            )
            rows.append(
                dict(trait=t, model=model, **stats, h2_primary=h["h2"], lambda_gc=inflation, **(paired or {}))
            )
            lines.extend(
                [
                    "",
                    f"### {model}",
                    f"峰 {stats['lead']} ({stats['chrom']}:{stats['bp']})，P = {stats['p']:.6g}。"
                    f"按 {stats['rule']} 过线 {stats['hits']}，λGC = {inflation:.3f}。",
                    f"LD 分组 {ev['ld_groups']}，提交注释 {ev['submitted']}，有候选或变异证据 {ev['supported']}。",
                    f"[位点证据与缺口](../annotate/{t}/{model}/s6/report.md) · [完整统计](../associate/{t}/{model}/scan.mlma)",
                    f"![Manhattan & QQ]({name})",
                ]
            )
            if ev.get("review"):
                lines += [
                    biology.brief(ev["review"]),
                    f"[逐条证据、分型和富集回查](../annotate/{t}/{model}/review.md)",
                ]
            if paired:
                lines.append(
                    f"同坐标 {paired['matched']}，同峰 {paired['same_peak']}，全表相关 {paired['full_r']}，"
                    f"前 {paired['top_n']} 重叠 {paired['overlap']}，共同过线 {paired['shared_hits']}。"
                )
            lines.extend(ev["gaps"])
            if lead:
                lines.append(f"注释组装 {ev['target']}，已核对位置 {lead['position']}。")
                lines.extend(lead["terms"])
                for gene in lead["candidates"]:
                    text = "、".join(gene["consequences"]) or "位置候选"
                    lines.append(f"- {gene['gene']} · {text}")
            elif stats["hits"]:
                lines.append("未获得可核实的主峰映射。请勿把其他位点的注释转移到该峰。")
    pd.DataFrame(rows).to_csv(folder / "metrics.tsv", sep="\t", index=False)
    (folder / "report.md").write_text("\n\n".join(lines), encoding="utf-8")
    return result
