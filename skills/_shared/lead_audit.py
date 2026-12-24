"""Local-only, diploid PLINK lead diagnostics. Never modify the primary sample."""

from __future__ import annotations
from collections import defaultdict
import csv
from pathlib import Path
import re

from gwas_result_evidence import chromosome, open_text


def _vcf(path, assembly, wanted):
    variants = defaultdict(list)
    samples = None
    with open_text(path) as stream:
        for line in stream:
            if line.startswith("##assembly=") and line.strip().split("=", 1)[1] != assembly:
                raise ValueError("分型回查 VCF 组装不符")
            if line.startswith("#CHROM\t"):
                samples = line.rstrip().split("\t")[9:]
                if len(samples) != len(set(samples)):
                    raise ValueError("VCF 样本名重复")
            if line.startswith("#") or not line.strip():
                continue
            c, p, tail = line.rstrip().split("\t", 2)
            key = chromosome(c), int(p)
            if key not in wanted:
                continue
            fields = tail.split("\t")
            if len(fields) < 8 or not samples:
                continue
            ident, ref, alt = fields[:3]
            names = fields[6].split(":")
            if len(fields[7:]) != len(samples) or "GT" not in names:
                raise ValueError("VCF 样本数或 FORMAT 不符")
            variants[key].append(
                (
                    ident.split(";"),
                    ref,
                    alt,
                    dict(zip(samples, (dict(zip(names, s.split(":"))) for s in fields[7:]))),
                )
            )
    return variants


def _rows(path):
    with Path(path).open(encoding="utf-8-sig") as stream:
        for line in stream:
            if line.strip():
                yield line.split()


def _int(value):
    return int(value) if value and value.isdigit() else None


def _trace(path):
    if not path:
        return {}
    result = {}
    with Path(path).open(encoding="utf-8-sig") as f:
        for row in csv.DictReader(f, delimiter="\t"):
            key = row["FID"], row["IID"]
            if key in result:
                raise ValueError("表型来源索引里有重复 FID/IID")
            result[key] = {k: row[k] for k in ("image", "mask", "reference") if row.get(k)}
    return result


def audit(prefix, pheno, trait, sites, assembly, vcf=None, trace=None, fam_trait=None):
    """Sites are significant lead variants in the *original* assembly."""
    import numpy as np

    if not sites:
        return []
    fam = list(_rows(str(prefix) + ".fam"))
    ids = [(r[0], r[1]) for r in fam]
    if not ids or len(set(ids)) != len(ids):
        raise ValueError("分型样本对缺失或重复")
    unique_iid = len({i for _, i in ids}) == len(ids)
    if pheno:
        rows = _rows(pheno)
        head = next(rows, [])
        if trait not in head or head.count(trait) != 1:
            return [
                dict(snp=s["snp"], status="unavailable", reason="对齐表型缺少唯一同名性状") for s in sites
            ]
        two = [k.upper() for k in head[:2]] in (["FID", "IID"], ["#FID", "IID"])
        if not two and (not unique_iid or head[0].lower() not in ("taxa", "iid", "sample", "id")):
            raise ValueError("表型必须提供唯一 FID/IID，或明确且唯一的 IID")
        col = head.index(trait)
        values = {}
        for row in rows:
            key = tuple(row[:2]) if two else row[0]
            if len(row) != len(head) or key in values:
                raise ValueError("表型回查发现重复样本或列数不一致")
            values[key] = row[col]
        raw = [values.get(k if two else k[1], "NA") for k in ids]
    elif trait == fam_trait:
        raw = [r[5] for r in fam]
    else:
        return [dict(snp=s["snp"], status="unavailable", reason="缺对齐表型") for s in sites]
    y = np.asarray(
        [
            np.nan
            if x.lower() in {".", "na", "nan", "null", "none", "-", "--"}
            or (not pheno and x in ("-9", "-9.0"))
            else float(x)
            for x in raw
        ]
    )
    if np.isinf(y).any():
        raise ValueError("回查表型中包含无穷值")
    keep = np.isfinite(y)
    if not keep.any():
        raise ValueError("表型与分型没有有效匹配")
    z = np.zeros(len(y))
    if np.nanstd(y) > 0:
        z = (y - np.nanmean(y)) / np.nanstd(y)
    linked = _trace(trace)
    wanted = {s["snp"]: (chromosome(str(s["chrom"])), int(s["pos"])) for s in sites}
    indexes = {}
    total = 0
    for row in _rows(str(prefix) + ".bim"):
        snp = row[1]
        if snp in wanted:
            if snp in indexes or (chromosome(row[0]), int(row[3])) != wanted[snp]:
                raise ValueError("先导位点 BIM 坐标不符或重复 " + snp)
            indexes[snp] = (total, row[4], row[5])
        total += 1
    variants = _vcf(vcf, assembly, set(wanted.values())) if vcf else {}
    results = []
    width = (len(fam) + 3) // 4
    with Path(str(prefix) + ".bed").open("rb") as bed:
        if bed.read(3) != b"\x6c\x1b\x01" or bed.seek(0, 2) != 3 + width * total:
            raise ValueError("PLINK BED 文件头或长度不符")
        for snp, key in wanted.items():
            if snp not in indexes:
                raise ValueError("先导位点缺失于 BIM " + snp)
            idx, a, b = indexes[snp]
            bed.seek(3 + idx * width)
            buf = np.frombuffer(bed.read(width), dtype=np.uint8)
            codes = ((buf[:, None] >> np.arange(0, 8, 2)) & 3).ravel()[: len(ids)]
            x = np.array([2.0, np.nan, 1.0, 0.0])[codes]
            subset = keep & np.isfinite(x)
            groups = {}
            for count, label in enumerate((b + "/" + b, a + "/" + b, a + "/" + a)):
                pick = keep & (x == count)
                groups[label] = dict(n=int(pick.sum()), mean=float(y[pick].mean()) if pick.any() else None)
            rec = dict(
                snp=snp,
                status="checked",
                n=int(keep.sum()),
                groups=groups,
                missing=int((keep & ~subset).sum()),
                warnings=[],
                vcf="not_supplied",
                checked_calls=0,
                low_quality=0,
                discordant=0,
                selected=[],
                quality_missing=0,
            )
            options = variants.get(key, [])
            matches = [r for r in options if snp in r[0] or (len(options) == 1 and r[0] == ["."])]
            calls = {}
            if vcf:
                if not unique_iid or len(matches) != 1:
                    rec["vcf"] = "ambiguous_or_missing"
                elif {a, b} != set(matches[0][1:3]):
                    rec["vcf"] = "allele_conflict"
                else:
                    _, ref, alt, calls = matches[0]
                    rec["vcf"] = "matched"
                if not calls:
                    rec["warnings"].append("VCF 样本、坐标或等位无法唯一核实")
            candidates = []
            for i in np.flatnonzero(keep):
                fid, iid = ids[i]
                dp = gq = None
                flags = []
                if iid in calls:
                    call = calls[iid]
                    gt = re.split(r"[|/]", call.get("GT", ""))
                    dp, gq = _int(call.get("DP")), _int(call.get("GQ"))
                    if len(gt) == 2 and set(gt) <= {"0", "1"}:
                        dose = gt.count("1" if alt == a else "0")
                    elif all(t == "." for t in gt):
                        dose = None
                    else:
                        rec["warnings"].append("存在非二倍体或无法比较的 GT")
                        continue
                    rec["checked_calls"] += 1
                    if (dose is None) != (not subset[i]) or (dose is not None and dose != x[i]):
                        rec["discordant"] += 1
                        flags.append("分型不一致")
                    if dose is not None:
                        if dp is None or gq is None:
                            rec["quality_missing"] += 1
                        if (dp is not None and dp < 5) or (gq is not None and gq < 20):
                            flags.append("低深度或低分型质量")
                            rec["low_quality"] += 1
                if subset[i]:
                    label = (b + "/" + b, a + "/" + b, a + "/" + a)[int(x[i])]
                    rare = groups[label]["n"] <= 2
                    if rare:
                        flags.append("稀少基因型")
                    if abs(z[i]) >= 3:
                        flags.append("表型极值")
                    if rare or "分型不一致" in flags or abs(z[i]) >= 3:
                        candidates.append(
                            (
                                int(rare) + int("分型不一致" in flags),
                                abs(z[i]),
                                dict(
                                    fid=fid,
                                    iid=iid,
                                    value=float(y[i]),
                                    genotype=label,
                                    dp=dp,
                                    gq=gq,
                                    flags=flags,
                                    trace=linked.get(ids[i], {}),
                                ),
                            )
                        )
            if calls and rec["checked_calls"] != rec["n"]:
                rec["warnings"].append("VCF 未覆盖全部有效样本")
            if rec["discordant"]:
                rec["warnings"].append("PLINK 与 VCF 分型不一致")
            if rec["low_quality"]:
                rec["warnings"].append("存在 DP<5 或 GQ<20 的分型")
            if any(0 < g["n"] <= 2 for g in groups.values()):
                rec["warnings"].append("存在仅一至两个个体的基因型组")
            rec["selected"] = [c[2] for c in sorted(candidates, key=lambda v: v[:2], reverse=True)[:5]]
            if rec["selected"]:
                first = rec["selected"][0]
                drop = ids.index((first["fid"], first["iid"]))

                def slope(mask):
                    if mask.sum() < 3 or np.ptp(x[mask]) == 0:
                        return None
                    dose = x[mask] - x[mask].mean()
                    return float(dose @ (y[mask] - y[mask].mean()) / (dose @ dose))

                rec["descriptive_only"] = dict(
                    allele=a, slope=slope(subset), leave_one_slope=slope(subset & (np.arange(len(x)) != drop))
                )
            rec["warnings"] = sorted(set(rec["warnings"]))
            results.append(rec)
    return results
