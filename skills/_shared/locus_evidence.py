"""S6 evidence builder. Input coordinates are 1-based, closed, on the forward strand."""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
import csv
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from functional_sources import Sources
from genotype_qc import file_id
from gwas_result_evidence import candidate_genes, chromosome, open_text, write_tsv
from heritability_gate import read_object

STAGE = "06_functional_annotation"
INPUTS = ("gff", "assembly_report", "vcf", "evidence")
FIELDS = ("trait", "snp", "chrom", "pos", "ref", "alt")
COLUMNS = (*FIELDS, "gene", "support", "consequences", "sources", "proteins", "papers")


def table(path, required):
    with open_text(path) as stream:
        rows = csv.DictReader(stream, delimiter="\t")
        names = rows.fieldnames or []
        if len(set(names)) != len(names) or not set(required).issubset(names):
            raise ValueError(f"{path} 缺字段或表头重复，需要 {required}")
        for row in rows:
            if None in row or None in row.values() or any(not row[k].strip() for k in required):
                raise ValueError(f"{path} 第 {rows.line_num} 行缺值或列数不齐")
            yield {k: v.strip() for k, v in row.items()}


def alleles(ref, alt):
    ref, alt = ref.upper(), alt.upper()
    if not ref and not alt:
        return "", ""
    if ref == alt or not all(re.fullmatch("[ACGT]+", s) for s in (ref, alt)):
        raise ValueError("需要明确的双等位 REF/ALT，请先规范化多等位或符号变异")
    return ref, alt


def load_signals(path, cfg):
    sites, seen, by_pos = [], set(), defaultdict(list)
    for row in table(path, FIELDS[:4]):
        key = (row["trait"], row["snp"])
        chrom, pos = chromosome(row["chrom"]), int(row["pos"])
        if key in seen or pos < 1 or not re.fullmatch(r"[A-Z0-9_.-]+", chrom):
            raise ValueError("性状/SNP 重复或坐标无效")
        seen.add(key)
        ref, alt = alleles(row.get("ref", ""), row.get("alt", ""))
        site = dict(trait=key[0], snp=key[1], chrom=chrom, pos=pos, ref=ref, alt=alt,
                    significant_p_by_model=row.get("significant_p_by_model", ""),
                    candidates={}, gaps=[], interval_qtl=[])
        sites.append(site)
        by_pos[chrom, pos].append(site)
    if cfg.get("vcf") and sites:
        hits = defaultdict(list)
        with open_text(cfg["vcf"]) as stream:
            for line in stream:
                if line.startswith("##assembly=") and line.strip().split("=", 1)[1] != cfg["assembly"]:
                    raise ValueError("VCF 组装与配置冲突")
                if line.startswith("#") or not line.strip():
                    continue
                chrom, pos, ident, ref, alt, _ = line.split("\t", 5)
                key = chromosome(chrom), int(pos)
                if key in by_pos:
                    hits[key].append((ident.split(";"), ref, alt))
        for key, group in by_pos.items():
            for site in group:
                matches = [r for r in hits[key] if site["snp"] in r[0]]
                if not matches and len(hits[key]) == 1 and hits[key][0][0] == ["."]:
                    matches = hits[key]  # A uniquely positioned, originally unnamed VCF marker.
                if len(matches) != 1:
                    raise ValueError(f"{key} 在 VCF 中缺失或不唯一")
                ref, alt = alleles(*matches[0][1:])
                if site["ref"] and (ref, alt) != (site["ref"], site["alt"]):
                    raise ValueError(f"{key} 与 VCF 的 REF/ALT 不符")
                site.update(ref=ref, alt=alt)
    return sites


def gene(site, name):
    return site["candidates"].setdefault(name, dict(position=[], transcripts=[], molecular=[]))


def local_evidence(sites, cfg):
    indexed = defaultdict(list)
    for site in sites:
        indexed[site["chrom"]].append(site)
    positions = {}
    for chrom, group in indexed.items():
        group.sort(key=lambda s: s["pos"])
        positions[chrom] = [s["pos"] for s in group]

    def overlap(chrom, start, end):
        pos = positions.get(chrom, [])
        return indexed[chrom][bisect_left(pos, start):bisect_right(pos, end)]

    if cfg.get("gff") and sites:
        flank = cfg.get("flank_bp", 0)
        with open_text(cfg["gff"]) as gff:
            for line in gff:
                if not line.startswith("#"):
                    break
                if line.startswith("#!genome-build ") and line.split()[1] != cfg["assembly"]:
                    raise ValueError("GFF 组装与配置不符")
        for chrom, values in positions.items():
            region = (chrom, max(1, values[0] - flank), values[-1] + flank)
            for _, start, end, strand, ident, name, _ in candidate_genes(
                    cfg["gff"], region, assembly_report=cfg.get("assembly_report")):
                for site in overlap(chrom, start - flank, end + flank):
                    if not name:
                        site["gaps"].append("GFF 基因记录缺少标识")
                        continue
                    distance = max(0, start - site["pos"], site["pos"] - end)
                    gene(site, name)["position"].append(dict(id=ident, start=start, end=end,
                                                            strand=strand, distance_bp=distance))
    if not cfg.get("evidence"):
        return
    for row in table(cfg["evidence"], ("species", "assembly", "kind", "chrom", "start", "end",
                                      "source", "release", "record")):
        if (row["species"], row["assembly"]) != (cfg["species"], cfg["assembly"]):
            raise ValueError("本地证据物种或组装不符")
        kind, start, end = row["kind"], int(row["start"]), int(row["end"])
        if start <= 0 or end < start or kind not in ("qtl", "eqtl", "consequence"):
            raise ValueError("本地证据区间或类型无效")
        if kind != "qtl":
            ref, alt = alleles(row["ref"], row["alt"])
            if (not ref or not row["gene"] or not row["detail"] or end != start + len(ref) - 1
                    or (kind == "eqtl" and not row.get("tissue"))):
                raise ValueError("分子证据缺少基因、说明、等位基因或组织，或 REF 长度与区间不符")
        for site in overlap(chromosome(row["chrom"]), start, end):
            if row.get("trait") and row["trait"] != site["trait"]:
                continue
            if kind == "qtl":
                site["interval_qtl"].append(row)
            elif start == site["pos"] and site["ref"]:
                if (ref, alt) != (site["ref"], site["alt"]):
                    site["gaps"].append("同坐标存在其他 REF/ALT，已排除不匹配的分子证据，需复核")
                elif kind == "eqtl" and cfg.get("tissue") and cfg["tissue"] != row["tissue"]:
                    site["gaps"].append("其他组织的 eQTL 已排除")
                else:
                    gene(site, row["gene"])["molecular"].append(row)
                    if kind == "eqtl" and not cfg.get("tissue"):
                        site["gaps"].append("未限制 eQTL 组织，需核对性状相关组织")


def priority(ev):
    """Order follow-up work by evidence type, never by a putative causal probability."""
    effects = {term for t in ev["transcripts"] for term in t["consequence_terms"]}
    if ev["molecular"] or any(t.get("impact") in ("HIGH", "MODERATE") for t in ev["transcripts"]):
        return 1
    if effects - {"upstream_gene_variant", "downstream_gene_variant"} or any(
            p["distance_bp"] == 0 for p in ev["position"]):
        return 2
    return 3


def build(path, cfg, replay=None):
    allowed = {*INPUTS, "species", "assembly", "online", "literature_term", "max_queries", "flank_bp", "tissue",
               "prioritize_variants"}
    if not isinstance(cfg, dict) or set(cfg) - allowed:
        raise ValueError("annotation 配置无效或存在未识别的键")
    if not all(isinstance(cfg.get(k), str) and cfg[k].strip() for k in ("species", "assembly")):
        raise ValueError("必须登记物种和参考组装")
    flank = cfg.get("flank_bp", 0)
    if type(flank) is not int or flank < 0:
        raise ValueError("flank_bp 需要非负整数")
    sources = Sources(cfg, replay)
    sites = load_signals(path, cfg)
    if sources.online and sources.term and len({s["trait"] for s in sites}) > 1:
        raise ValueError("多个性状不能共用同一个文献关键词，请按性状拆分或移除 literature_term")
    local_evidence(sites, cfg)
    if type(cfg.get("prioritize_variants", False)) is not bool:
        raise ValueError("prioritize_variants 必须为布尔值")
    if cfg.get("prioritize_variants"):
        # Cache all requested VEP calls before one gene-rich locus spends the
        # whole budget on gene-level searches. Older snapshots keep their order.
        for site in sites:
            sources.consequences(site)
    for site in sites:
        if not site["ref"]:
            site["gaps"].append("缺 REF/ALT，仅能解读区间")
        for tr in sources.consequences(site):
            name = tr.get("gene_symbol") or tr.get("gene_id")
            if name:
                gene(site, name)["transcripts"].append({k: tr[k] for k in (
                    "gene_id", "transcript_id", "consequence_terms", "impact", "amino_acids",
                    "protein_start", "biotype") if k in tr})
            elif tr.get("consequence_terms"):
                terms = set(site.get("variant_terms", [])) | set(tr["consequence_terms"])
                site["variant_terms"] = sorted(terms)
        if not cfg.get("gff") and (not site["candidates"] or not site["ref"] or flank):
            for item in sources.overlap(site, flank):
                name = item.get("external_name") or item["id"]
                start, end = item["start"], item["end"]
                gene(site, name)["position"].append(dict(id=item["id"], start=start, end=end,
                    strand=item["strand"], distance_bp=max(0, start - site["pos"], site["pos"] - end)))
        if not site["candidates"]:
            site["gaps"].append("当前来源没有可核对的候选基因")
        site["gaps"] = sorted(set(site["gaps"]))
        site["candidates"] = dict(sorted(site["candidates"].items(), key=lambda item: (priority(item[1]), item[0])))
        for name, ev in site["candidates"].items():
            ev.update(sources.gene(name, site["snp"]))
            ev["priority"] = priority(ev)
            ev["support"] = "variant" if ev["molecular"] or ev["transcripts"] else "position"
    if replay is not None and replay.keys() != sources.responses.keys():
        raise ValueError("查询快照与分析计划不匹配")
    return dict(config=cfg, sites=sites, gaps=sorted(sources.gaps)), sources.responses


def outputs(directory, report):
    rows = []
    cfg = report["config"]
    lines = ["# GWAS 位点证据", "", f"{cfg['species']} / {cfg['assembly']} · {len(report['sites'])} 条性状位点",
             "以下为候选证据。位置、功能预测、eQTL 同位点及文献命中均不能单独证明因果或共定位。",
             "复核顺序 1 为匹配的分子记录或中高影响预测，2 为其他转录本后果或基因内位置，3 为邻近。顺序不代表因果概率。",
             "外部文献只作检索线索，须核对物种、性状和研究方向。", *report["gaps"]]
    for site in report["sites"]:
        lines.extend(["", f"## {site['trait']} · {site['snp']} · {site['chrom']}:{site['pos']} "
                      f"{site['ref'] or '?'}>{site['alt'] or '?'}", *site["gaps"]])
        for qtl in site["interval_qtl"]:
            lines.append(f"- 区间重叠 {qtl['source']} {qtl['release']} {qtl['record']}")
        if site.get("variant_terms"):
            terms = " | ".join(site["variant_terms"])
            lines.append(f"- VEP 位点预测（未归属于基因） {terms}")
            rows.append([*(site[k] for k in FIELDS), "", "variant", terms, "Ensembl VEP", "", ""])
        for name, ev in site["candidates"].items() or ([] if site.get("variant_terms") else [("", {})]):
            terms = sorted({t for tr in ev.get("transcripts", []) for t in tr["consequence_terms"]})
            tags = [f"{m['kind']} {m['source']} {m['release']} {m['record']} {m.get('tissue','')} {m['detail']}"
                    for m in ev.get("molecular", [])]
            prots = [p["accession"] for p in ev.get("uniprot", [])]
            papers = [p.get("doi") or f"{p['source']}:{p['id']}" for p in ev.get("literature_leads", [])]
            rows.append([*(site[k] for k in FIELDS), name, ev.get("support", "unresolved"),
                         *("|".join(a) for a in (terms, tags, prots, papers))])
            if not name:
                continue
            positions = [f"{p['id']} 距基因区间 {p['distance_bp']} bp" for p in ev["position"]]
            lines.append(f"- {name} · 复核顺序 {ev['priority']} · " + " / ".join(positions + terms + tags))
            for tr in ev["transcripts"]:
                if tr.get("amino_acids") and tr.get("protein_start"):
                    lines.append(f"  - {tr.get('transcript_id', '')} · 氨基酸 {tr['protein_start']} "
                                 f"{tr['amino_acids']} · {', '.join(tr['consequence_terms'])}")
                elif tr.get("impact") in ("HIGH", "MODERATE"):
                    lines.append(f"  - {tr.get('transcript_id', '')} · {', '.join(tr['consequence_terms'])}")
            for prot in ev.get("uniprot", []):
                acc = prot["accession"]
                lines.append(f"  - [UniProt {acc}](https://www.uniprot.org/uniprotkb/{acc}) "
                             + " ".join(prot["functions"][:1] + prot["go"][:5]))
            for p, ident in zip(ev.get("literature_leads", []), papers):
                scope = "变异" if p["scope"] == "variant" else "基因"
                lines.append(f"  - 待复核{scope}文献 {ident} · {p.get('title', '')}")
    write_tsv(directory / "candidates.tsv", COLUMNS, rows)
    (directory / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def pipeline_inputs(root, params):
    stage = "04_visualize"
    proof = root / ".verify" / (stage + ".json")
    done = root / ".done" / (stage + ".done")
    upstream = read_object(proof)
    if (upstream.get("stage") != stage or upstream.get("pass") is not True or not upstream.get("checks")
            or upstream.get("hard_failures") or upstream.get("incomplete_checks") or upstream.get("status") != "PASS"
            or not done.is_file() or (root / ".failed" / (stage + ".failed")).exists()):
        raise ValueError("S4 未通过校验或尚未完成")
    union = upstream["significance"]
    if params.get("significance_sources") != union["specifications"]:
        raise ValueError("模型或显著阈值已变化，须重新核验 S4")
    signals = root / "out" / "significant_snps.tsv"
    if union["tsv"] != file_id(signals) or not union["models"]:
        raise ValueError("S4 位点文件已变化或模型缺失")
    for m in union["models"]:
        if file_id(m["source"][0]) != m["source"]:
            raise ValueError("S4 关联来源已变化")
    return signals, params["annotation"], [proof, done, root / "run.params.json"]


def identities(path, cfg, extra):
    return [file_id(p) for p in (path, *extra, *(cfg[k] for k in INPUTS if cfg.get(k)))]


def run(path, cfg, extra, out):
    out.mkdir(parents=True, exist_ok=True)
    before = identities(path, cfg, extra)
    report, responses = build(path, cfg)
    if before != identities(path, cfg, extra):
        raise ValueError("分析期间输入变化")
    report["inputs"] = before
    with TemporaryDirectory(dir=out) as tmp:
        stage = Path(tmp)
        outputs(stage, report)
        for name, data in (("responses.json", responses), ("evidence.json", report)):
            (stage / name).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        for name in ("responses.json", "candidates.tsv", "report.md", "evidence.json"):
            (stage / name).replace(out / name)
    return report


def verify(path, cfg, extra, out):
    report = read_object(out / "evidence.json")
    before = identities(path, cfg, extra)
    if report["inputs"] != before or report["config"] != cfg:
        raise ValueError("输入、注释配置或上游报告已变化")
    expected, _ = build(path, cfg, read_object(out / "responses.json"))
    if report != dict(expected, inputs=before) or before != identities(path, cfg, extra):
        raise ValueError("位点、基因或来源无法从本轮输入和快照重建")
    with TemporaryDirectory() as tmp:
        outputs(Path(tmp), report)
        for name in ("candidates.tsv", "report.md"):
            if (Path(tmp) / name).read_bytes() != (out / name).read_bytes():
                raise ValueError(f"{name} 与证据不一致")
    return report


def check_summary(report, text):
    """Check traceable identifiers in a single-locus brief. This cannot verify free-text claims."""
    if len(report["sites"]) != 1:
        raise ValueError("摘要核对只接受单个位点报告")
    site, missing = report["sites"][0], []
    if site["snp"] not in text:
        missing.append(site["snp"])
    for name, ev in site["candidates"].items():
        if ev["priority"] != 1:
            continue
        if name not in text:
            missing.append(name)
        accessions = [p["accession"] for p in ev.get("uniprot", [])]
        if accessions and not any(acc in text for acc in accessions):
            missing.append("UniProt " + "/".join(accessions))
        transcripts = [t["transcript_id"] for t in ev["transcripts"]
                       if t.get("transcript_id") and t.get("impact") in ("HIGH", "MODERATE")]
        if transcripts and not any(tr in text for tr in transcripts):
            missing.append("转录本 " + "/".join(transcripts))
    if missing:
        raise ValueError("摘要缺少可追溯标识，请回查报告：" + "，".join(missing))
