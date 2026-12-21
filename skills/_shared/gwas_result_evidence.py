"""Stream association results and annotate candidate windows from the source GFF."""
from collections import defaultdict
from contextlib import contextmanager
import csv
import gzip
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import unquote


def open_text(path):
    opener = gzip.open if str(path).endswith(".gz") else open
    return opener(path, "rt", encoding="utf-8-sig", newline="")


def chromosome(value):
    return re.sub(r"^chr", "", value.strip(), flags=re.I).upper()


def p_value(value):
    try:
        number = float(value)
    except (ValueError, TypeError):
        return None
    return number if 0 <= number <= 1 else None


@contextmanager
def association_rows(path, p_column=None):
    """Yield records with explicitly named P, SNP and optional position columns."""
    with open_text(path) as handle:
        if str(path).endswith((".csv", ".csv.gz")):
            rows = csv.reader(handle)
        else:
            rows = (line.strip().lstrip("#").split() for line in handle
                    if line.strip() and not line.startswith("##"))
        header = [cell.strip() for cell in next(rows, ())]
        names = [cell.lower() for cell in header]
        if not p_column:
            candidates = [name for name in header if name.lower() in ("p.value", "p_wald")
                          or name.endswith((".GLM", ".MLM", ".FarmCPU"))]
            if len(candidates) != 1:
                raise ValueError(f"{path} 无法唯一确定 P 值列，请声明 p_column")
            p_column = candidates[0]
        if names.count(p_column.lower()) != 1:
            raise ValueError(f"{path} 缺少唯一的 P 值列 {p_column}")
        p = names.index(p_column.lower())
        snp = next((names.index(key) for key in ("snp", "rs", "id") if key in names), None)
        if snp is None:
            raise ValueError(f"{path} 缺少 SNP/rs/ID 列")
        chrom = next((names.index(k) for k in ("chrom", "chr") if k in names), None)
        pos = next((names.index(k) for k in ("pos", "ps", "bp") if k in names), None)

        def records():
            for row in rows:
                if not any(cell.strip() for cell in row):
                    continue
                if len(row) != len(header) or not row[snp].strip():
                    raise ValueError(f"{path} 存在缺列或缺少 SNP ID 的记录")
                yield (row[snp].strip(), chromosome(row[chrom]) if chrom is not None else "",
                       int(row[pos]) if pos is not None else None, p_value(row[p]))

        yield records(), p_column


def summarize_models(sources, identify):
    """Compute model-specific thresholds, minima and a trait-specific union."""
    if not isinstance(sources, list) or not sources:
        raise ValueError("significance_sources 必须列出本轮全部待汇总的关联结果")
    models, union, seen = [], defaultdict(dict), set()
    for spec in sources:
        label, trait, path = (spec[key] for key in ("label", "trait", "path"))
        if not label or not trait or (trait, label) in seen:
            raise ValueError(f"重复或空的性状、模型名称 {trait}/{label}")
        seen.add((trait, label))
        before = identify(path)
        n = total = 0
        best = None
        with association_rows(path, spec.get("p_column")) as (records, column):
            for snp, chrom, pos, p in records:
                total += 1
                if p is not None:
                    n += 1
                    best = min(best, (p, snp)) if best else (p, snp)
        if not n:
            raise ValueError(f"{path} 没有有效 P 值")
        threshold = float(spec.get("threshold", 0.05 / n))
        if not 0 < threshold <= 1:
            raise ValueError(f"{trait}/{label} 的显著阈值必须在 (0, 1] 内")
        count = 0
        if best[0] < threshold:
            with association_rows(path, column) as (records, _):
                for snp, chrom, pos, p in records:
                    if p is None or p >= threshold:
                        continue
                    key = (trait, snp)
                    entry = union[key]
                    if label in entry:
                        raise ValueError(f"{trait}/{label} 的显著 SNP 重复 {snp}")
                    if any(previous[:2] != (chrom, pos) for previous in entry.values()):
                        raise ValueError(f"同一 SNP 在不同模型的坐标冲突 {snp}")
                    entry[label] = (chrom, pos, p)
                    count += 1
        if before != identify(path):
            raise ValueError(f"统计期间关联结果已改变 {path}")
        models.append(dict(trait=trait, label=label, source=before, p_column=column,
                           tested=n, invalid_p=total-n, threshold=threshold, significant=count,
                           top_snp=best[1], top_p=best[0]))
    rows = []
    for (trait, snp), hits in sorted(union.items()):
        chrom, pos, _ = next(iter(hits.values()))
        rows.append((trait, snp, chrom, pos, len(hits),
                     json.dumps({m: t[2] for m, t in sorted(hits.items())}, ensure_ascii=False)))
    return models, rows


def write_tsv(path, header, rows):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=path.parent,
                                     delete=False) as handle:
        temporary = Path(handle.name)
        try:
            writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
            writer.writerow(header)
            writer.writerows(rows)
            handle.close()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def candidate_genes(path, region, peak=None, assembly_report=None):
    """Overlap 1-based inclusive gene features with a region and optionally a peak."""
    chrom, start, end = region
    if start < 1 or end < start or (peak is not None and not start <= peak <= end):
        raise ValueError("GFF 查询区间无效或未覆盖峰顶位点")
    requested = chromosome(chrom)
    aliases = {requested}
    report_accessions = set()
    if assembly_report:
        with open_text(assembly_report) as handle:
            for line in handle:
                if "assembly accession:" in line.lower() and line.startswith("#"):
                    report_accessions.add(line.split(":", 1)[1].strip())
                if line.startswith("#") or not line.strip():
                    continue
                cells = line.rstrip().split("\t")
                if len(cells) >= 10:
                    # Assembly report columns Sequence-Name, GenBank, RefSeq, UCSC.
                    names = {chromosome(cells[i]) for i in (0, 4, 6, 9)
                             if cells[i].lower() not in ("", "na")}
                    if requested in names:
                        aliases.update(names)

    matched = set()
    genes = set()
    gff_assembly = None
    with open_text(path) as handle:
        for line in handle:
            if line.startswith("#!genome-build-accession"):
                gff_assembly = line.split()[-1].split(":")[-1]
            if line.startswith("##FASTA"):
                break
            if line.startswith("##sequence-region"):
                name = chromosome(line.split()[1])
                if name in aliases:
                    matched.add(name)
            if line.startswith("#") or not line.strip():
                continue
            parts = line.rstrip("\r\n").split("\t")
            if len(parts) != 9:
                raise ValueError(f"{path} 存在不是九列的 GFF 记录")
            seq, _, kind, lo, hi, _, strand, _, attributes = parts
            seq = chromosome(seq)
            if seq not in aliases:
                continue
            matched.add(seq)
            if kind not in ("gene", "pseudogene"):
                continue
            lo, hi = int(lo), int(hi)
            if lo < 1 or hi < lo:
                raise ValueError(f"GFF 中存在无效基因坐标 {seq}:{lo}-{hi}")
            if lo <= end and hi >= start:
                attr = dict(s.split("=", 1) for s in attributes.split(";") if "=" in s)
                ident = unquote(attr.get("ID", ""))
                name = unquote(attr.get("Name") or attr.get("gene") or ident)
                genes.add((chrom, lo, hi, strand, ident, name,
                           lo <= peak <= hi if peak is not None else None))
    if not matched:
        raise ValueError(f"GFF 中无法定位 {chrom}，请提供同一参考基因组的 NCBI assembly report")
    if len(matched) > 1:
        raise ValueError(f"GFF 中 {chrom} 对应多个序列 {sorted(matched)}")
    if gff_assembly and report_accessions and gff_assembly not in report_accessions:
        raise ValueError(f"GFF 组装 {gff_assembly} 与 assembly report 不匹配")
    return sorted(genes)
