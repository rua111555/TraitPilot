"""Build inspectable, scope-limited assertions from checked S6 evidence and independent tests."""

from __future__ import annotations

from collections import Counter, defaultdict
import json

from gene_sets import analyze
from gene_lookup import retrieve
from locus_evidence import table
from genotype_qc import file_id

FILES = ("gmt", "background", "claims", "facts", "trace")
DECISIONS = {
    "supported": "支持",
    "partial": "部分支持",
    "refuted": "反驳",
    "insufficient": "证据不足",
    "unavailable": "查询失败",
    "conflict": "相互矛盾",
}
KINDS = {
    "within",
    "near",
    "consequence",
    "go",
    "eqtl",
    "pathway",
    "trait",
    "causal",
    "direction",
    "interaction",
    "function",
}


def validate(cfg):
    if (
        not isinstance(cfg, dict)
        or set(cfg) - {*FILES, "online", "gene_online", "literature_term", "max_queries"}
        or type(cfg.get("online", False)) is not bool
        or type(cfg.get("gene_online", False)) is not bool
        or type(cfg.get("max_queries", 12)) is not int
        or not 1 <= cfg.get("max_queries", 12) <= 500
    ):
        raise ValueError("review 配置无效，注意两类联网授权和查询预算")
    if any(not isinstance(cfg[k], str) or not cfg[k] for k in FILES if k in cfg):
        raise ValueError("review 文件需使用非空路径")


def decisions(species, trait, sites, enrichment, cfg, gaps, retrieved=None):
    """A key is a typed proposition, never a substring match on prose or a publication title."""
    evidence = defaultdict(lambda: defaultdict(set))
    proposals = {}
    candidates = set()
    papers = defaultdict(set)
    positions = {}
    retrieved = retrieved or {}

    def add(key, ref, vote="supported", propose=True):
        if propose:
            proposals[key] = ""
        evidence[key][vote].add(ref)

    for s in sites:
        snp = s["snp"]
        for gene, ev in s["candidates"].items():
            candidates.add((snp, gene))
            annotation = retrieved.get(gene, {})
            if annotation.get("summary"):
                add((snp, gene, "function", annotation["summary"]), "NCBI Gene " + annotation["gene_id"])
            for pmid in annotation.get("pmids") or []:
                papers[snp, gene].add("PMID " + pmid)
            for pos in ev["position"]:
                dist = pos["distance_bp"]
                ref = f"{pos['id']} {s['chrom']}:{pos['start']}-{pos['end']} Δ{dist}bp"
                add((snp, gene, "near" if dist else "within", str(dist) if dist else ""), ref)
                positions.setdefault((snp, gene), set()).add(dist)
            for tr in ev["transcripts"]:
                for term in tr["consequence_terms"]:
                    add(
                        (snp, gene, "consequence", term),
                        "VEP " + tr.get("transcript_id", tr.get("gene_id", gene)),
                    )
            for record in ev["molecular"]:
                target = record["tissue"] if record["kind"] == "eqtl" else record["detail"]
                add(
                    (snp, gene, record["kind"], target),
                    " ".join(record[k] for k in ("source", "release", "record")),
                )
            for p in ev.get("uniprot", []):
                for term in p["go"]:
                    add((snp, gene, "go", term), "UniProt " + p["accession"])
                for text in p["functions"][:1]:
                    add((snp, gene, "function", text), "UniProt " + p["accession"])
            for p in ev.get("literature_leads", []):
                papers[snp, gene].add(str(p.get("doi") or p.get("pmid") or p.get("id")))
            proposals[snp, gene, "trait", trait] = ""
    if cfg.get("facts"):
        for r in table(
            cfg["facts"], ("species", "gene", "kind", "value", "decision", "source", "release", "record")
        ):
            if r["species"] != species:
                raise ValueError("生物学证据物种不一致")
            if r["kind"] not in {"go", "function", "interaction", "trait"} or r["decision"] not in (
                "supported",
                "refuted",
                "partial",
            ):
                raise ValueError("外部注释仅支持基因功能、互作、GO 和性状证据")
            if r["kind"] == "trait" and r["value"] != trait:
                continue
            for snp, gene in sorted(candidates):
                if gene == r["gene"]:
                    add(
                        (snp, gene, r["kind"], r["value"]),
                        " ".join(r[k] for k in ("source", "release", "record")),
                        r["decision"],
                    )
    # Pass 1 checks the set-level topic. It never licenses gene- or variant-level inferences.
    for term in enrichment["terms"]:
        add(
            ("", "", "pathway", term["id"]),
            f"{term['name']} · q={term['q']:.5g} · " + ", ".join(term["genes"]),
        )
    if cfg.get("claims"):
        for r in table(cfg["claims"], ("trait", "kind")):
            if r["trait"] != trait:
                continue
            snp, gene, kind, value = (r.get(k, "") for k in ("snp", "gene", "kind", "value"))
            if (
                kind not in KINDS
                or (kind == "pathway" and (gene or snp))
                or (kind != "pathway" and not (gene and snp))
            ):
                raise ValueError("待核验陈述的类型或范围无效")
            if kind not in {"within", "causal"} and not value:
                raise ValueError("待核验陈述缺少 value")
            proposals[snp, gene, kind, value] = r.get("text", "")

    # Pass 2 checks each scoped assertion and regenerates the sentence from typed fields only.
    results = []
    for key in sorted(proposals):
        snp, gene, kind, value = key
        votes = evidence[key]
        refs = sorted(set().union(*votes.values()))
        if "refuted" in votes and len(votes) > 1:
            status = "conflict"
        elif "supported" in votes:
            status = "supported"
        elif votes:
            status = next(iter(votes))
        elif kind == "within" and (snp, gene) in positions and min(positions[snp, gene]) > 0:
            status = "refuted"
            refs = ["同组装注释最近距离 %s bp" % min(positions[snp, gene])]
        elif (
            (kind == "function" and retrieved.get(gene, {}).get("gene_status") == "unavailable")
            or (kind == "trait" and retrieved.get(gene, {}).get("pmids", []) is None)
            or (kind == "pathway" and enrichment["status"] == "unavailable")
        ) or any(
            service in gap and ("不可用" in gap or "预算" in gap)
            for gap in gaps
            for service in {
                "go": ["UniProt"],
                "function": ["UniProt"],
                "trait": ["Europe PMC"],
                "consequence": ["VEP"],
            }.get(kind, [])
        ):
            status = "unavailable"
        elif (
            kind in {"causal", "direction"}
            and (snp, gene, "trait", trait) in evidence
            and "supported" in evidence[snp, gene, "trait", trait]
            and len(evidence[snp, gene, "trait", trait]) == 1
        ):
            status = "partial"
            refs = sorted(evidence[snp, gene, "trait", trait]["supported"])
        else:
            status = "insufficient"
        prefix = f"{snp} / {gene}" if snp else trait
        wording = {
            "within": "位于该基因区间",
            "near": "距该基因区间（bp）",
            "consequence": "变异后果注释",
            "go": "基因 GO 注释",
            "eqtl": "同位点 eQTL 组织",
            "pathway": "候选集富集条目",
            "trait": "基因与性状的关系",
            "causal": "因果作用",
            "direction": "效应方向",
            "interaction": "基因功能互作",
            "function": "已注释的基因功能",
        }[kind]
        proposition = f"{prefix} · {wording} {value}".strip()
        sentence = proposition if status == "supported" else f"{DECISIONS[status]}，暂不采纳「{proposition}」"
        if kind in {"causal", "direction"} and status == "partial":
            sentence += "。仅有基因层面性状证据"
        results.append(
            dict(
                snp=snp,
                gene=gene,
                kind=kind,
                value=value,
                original=proposals[key],
                status=status,
                refs=refs,
                decision=sentence,
                literature_leads=sorted(papers[snp, gene]) if kind == "trait" else [],
            )
        )
    return results


def review(species, assembly, trait, views, groups, audits, cfg, replay=None, gene_replay=None):
    validate(cfg)
    for view in views:
        source = view.get("config")
        if source and (source["species"], source["assembly"]) != (species, assembly):
            raise ValueError("不能合并物种或参考组装不同的 S6 证据")
    sites = [s for view in views for s in view["sites"] if s["trait"] == trait]
    gaps = sorted({gap for view in views for gap in view["gaps"]} |
                  {gap for site in sites for gap in site.get("gaps", [])})
    loci = defaultdict(set)
    for s in sites:
        for gene in s["candidates"]:
            leads = loci[gene]
            if s["snp"] in groups:
                leads.add(groups[s["snp"]])
    enrichment = analyze(species, loci, cfg, loci, replay, assembly)
    if replay is not None and gene_replay is None:
        gene_replay = {}
    extra, snapshots, issues = retrieve(species, assembly, sites, cfg, gene_replay)
    gaps.extend(issues)
    checked = decisions(species, trait, sites, enrichment, cfg, gaps, extra)
    return dict(
        species=species,
        assembly=assembly,
        trait=trait,
        claims=checked,
        counts=dict(Counter(x["status"] for x in checked)),
        audits=audits,
        enrichment=enrichment,
        gaps=gaps,
        gene_responses=snapshots,
        lookup=extra,
        inputs=[file_id(cfg[k]) for k in FILES if cfg.get(k)],
    )


def summary(result):
    e = result["enrichment"]
    audits = result["audits"]
    info = dict(
        claims=result["counts"],
        leads=sum(r["status"] == "checked" for r in audits),
        warnings=sum(bool(r.get("warnings")) for r in audits),
        enrichment=e["status"],
        terms=len(e["terms"]),
        reason=e.get("reason", ""),
        checked_calls=sum(r.get("checked_calls", 0) for r in audits),
    )
    if audits and audits[0].get("sensitivity"):
        info["sensitivity"] = audits[0]["sensitivity"]
    return info


def brief(info):
    counts = "、".join(f"{DECISIONS[k]} {n}" for k, n in sorted(info["claims"].items())) or "无可核验陈述"
    text = (
        f"回查 {info['leads']} 个先导位点，{info['warnings']} 个有警示，"
        f"核对 VCF 分型 {info['checked_calls']} 条。{counts}。"
    )
    if not info["checked_calls"] and info["leads"]:
        text += "未核实原始测序分型质量。"
    if info.get("sensitivity"):
        test = info["sensitivity"]
        if "p" in test:
            text += f"主峰事后单个体排除复算 P={test['p']:.6g}，{test['decision']}。"
        else:
            text += test["reason"] + "。"
    return text + (
        f"探索性富集保留 {info['terms']} 个条目。"
        if info["enrichment"] == "tested"
        else "富集未完成检验，" + info["reason"] + "。"
    )


def render(reports):
    lines = [
        "# 统计回查与生物学核验",
        "",
        "正文只采纳获得支持的限定陈述。位置、功能预测、文献命中、通路富集均不能单独证明变异因果。",
    ]
    if not reports:
        lines.append("本次没有提交位点，不作基因或通路归因。")
    for report in reports:
        lines += [
            "",
            f"## {report['trait']} · {report['species']} / {report['assembly']}",
            "",
            brief(summary(report)),
            *report["gaps"],
            "",
            "### 先导位点",
            "",
        ]
        if not report["audits"]:
            lines.append("未提供可核对的分型和表型，未作个体回查。")
        for a in report["audits"]:
            if a["status"] != "checked":
                lines.append(f"- {a['snp']} · {a['reason']}")
                continue
            groups = "，".join(k + " " + str(g["n"]) for k, g in a["groups"].items())
            state = {
                "not_supplied": "未提供 VCF",
                "matched": "VCF 已匹配",
                "allele_conflict": "等位基因冲突",
                "ambiguous_or_missing": "无法唯一匹配 VCF",
            }[a["vcf"]]
            quality = (
                f"低质量 {a['low_quality']}，质量字段缺失 {a['quality_missing']}，分型不符 {a['discordant']}。"
                if a["checked_calls"]
                else "未核实原始分型质量。"
            )
            lines.append(
                f"- {a['snp']} · {groups}，缺失 {a['missing']}，{state}。"
                + quality
                + "。".join(a["warnings"])
            )
            for x in a["selected"][:1]:
                dp, gq = (x[k] if x[k] is not None else "未提供" for k in ("dp", "gq"))
                lines.append(
                    f"  - 优先回查 {x['genotype']}，表型 {x['value']:.6g}，DP={dp}，GQ={gq}。"
                    + "、".join(x["flags"])
                    + "。本地个体索引见 review.json。"
                )
            if a.get("descriptive_only"):
                test = a["descriptive_only"]
                lines.append(
                    f"  - {test['allele']} 剂量的未调整描述性斜率 {test['slope']}，"
                    f"排除重点个体后 {test['leave_one_slope']}。不替代关联模型。"
                )
        e = report["enrichment"]
        if e["status"] == "tested":
            lines += [
                "",
                f"本次富集共提交 {len(e['query'])} 个基因，映射 {e['mapped']} 个，"
                f"来自 {e['ld_groups']} 个 LD 分组，背景 {e['background_size']} 个基因。" + e["scope"] + "。",
            ]
        lines += ["", "### 已核验的候选集与基因信息", ""]
        for accepted in (True, False):
            if not accepted:
                lines += ["", "### 未采纳的解释与证据缺口", ""]
            for r in report["claims"]:
                if (r["status"] == "supported") == accepted:
                    lines.append(
                        "- "
                        + r["decision"]
                        + "　"
                        + " / ".join(r["refs"])
                        + (" · 仅作线索 " + ", ".join(r["literature_leads"]) if r["literature_leads"] else "")
                    )
    return "\n".join(lines) + "\n"


def store(directory, reports, check=False):
    for name, text in [
        ("review.md", render(reports)),
        ("review.json", json.dumps(reports, ensure_ascii=False, allow_nan=False, indent=2) + "\n"),
    ]:
        path = directory / name
        if check:
            if path.read_text(encoding="utf-8") != text:
                raise ValueError(f"{name} 与证据重建结果不符")
        else:
            tmp = path.with_suffix(path.suffix + ".tmp")
            with tmp.open("w", encoding="utf-8") as stream:
                tmp.chmod(0o600)
                stream.write(text)
            tmp.replace(path)


def post_annotation(report, path, out, cfg, root=None, check=False):
    """Review a verified S6 result. Standard GWAS also links the QC panel and aligned phenotype."""
    from lead_audit import audit
    from heritability_gate import Settings, read_object

    validate(cfg)
    previous = json.loads((out / "review.json").read_text(encoding="utf-8")) if check else []
    saved = {r["trait"]: r["enrichment"]["responses"] for r in previous}
    gene_saved = {r["trait"]: r["gene_responses"] for r in previous}
    settings = None
    if root and read_object(root / "run.params.json").get("bfile"):
        settings = Settings.load(root)
    inputs = []
    if settings:
        inputs = [file_id(str(settings.bfile) + "." + ext) for ext in ("bed", "bim", "fam")]
        if settings.pheno:
            inputs.append(file_id(settings.pheno))
    ann = report["config"]
    groups = defaultdict(dict)
    for row in table(path, ("trait", "snp", "chrom", "pos")):
        if row.get("ld_lead"):
            groups[row["trait"]][row["snp"]] = row["ld_lead"]
    reports = []
    traits = sorted({s["trait"] for s in report["sites"]})
    if cfg.get("literature_term") and len(traits) > 1:
        raise ValueError("多性状不能共用一个文献关键词")
    for trait in traits:
        sites = [s for s in report["sites"] if s["trait"] == trait]
        ld = groups[trait]
        if ld and (set(ld) != {s["snp"] for s in sites} or any(ld.get(v) != v for v in ld.values())):
            raise ValueError("LD 分组不全或引用了非先导位点")
        leads = [s for s in sites if not ld or s["snp"] == ld[s["snp"]]]
        audits = []
        if settings:
            audits = audit(
                settings.bfile,
                settings.pheno,
                trait,
                leads,
                ann["assembly"],
                ann.get("vcf"),
                cfg.get("trace"),
                settings.fam_trait,
            )
        item = review(
            ann["species"],
            ann["assembly"],
            trait,
            [report],
            ld,
            audits,
            cfg,
            saved.get(trait, []) if check else None,
            gene_saved.get(trait, {}) if check else None,
        )
        item["inputs"].extend(inputs)
        reports.append(item)
    store(out, reports, check)
    return (
        inputs
        + [file_id(cfg[k]) for k in FILES if cfg.get(k)]
        + [file_id(out / n) for n in ("review.json", "review.md")]
    )
