"""Read PLINK QC outputs without retaining per-marker tables in memory."""
from contextlib import contextmanager
import math
import statistics


@contextmanager
def plink_rows(path, required):
    with open(path, encoding="utf-8") as handle:
        header = next(handle, "").split()
        if len(header) != len(set(header)) or not set(required).issubset(header):
            raise ValueError(f"{path} 缺少或重复列，预期 {required}")
        def rows():
            for number, line in enumerate(handle, 2):
                cells = line.split()
                if not cells:
                    continue
                if len(cells) != len(header):
                    raise ValueError(f"{path}:{number} 列数与表头不一致")
                yield dict(zip(header, cells))
        yield rows()


def fraction(value):
    try:
        number = float(value)
    except ValueError:
        if value.upper() in {"NA", "NAN", "."}:
            return None
        raise
    if math.isnan(number):
        return None
    if not 0 <= number <= 1:
        raise ValueError(f"比例或 P 值超出范围 {value}")
    return number


def hwe_metrics(path, threshold):
    totals = {}
    for row in hwe_rows(path, detailed=True):
        obs, expected, p = (fraction(row[k]) for k in ("O(HET)", "E(HET)", "P"))
        for key in ("all", row["CHR"]):
            item = totals.setdefault(key, dict(records=0, tested=0, below=0, het_deficit=0, het_excess=0))
            item["records"] += 1
            if p is not None:
                item["tested"] += 1
            if p is None or p >= threshold:
                continue
            item["below"] += 1
            if obs is not None and expected is not None:
                item["het_deficit"] += obs < expected
                item["het_excess"] += obs > expected
    if "all" not in totals:
        raise ValueError(f"{path} 无 TEST=ALL 的 HWE 记录")
    return {"overall": totals.pop("all"), "by_chromosome": totals, "threshold": threshold}


def hwe_rows(path, detailed=False):
    cols = ["SNP", "TEST", "P"]
    if detailed:
        cols += ["CHR", "O(HET)", "E(HET)"]
    with plink_rows(path, cols) as rows:
        yield from (row for row in rows if row["TEST"].startswith("ALL"))


def fences(values):
    """Three-IQR fences for diagnostics, including a nonconstant zero-IQR cohort."""
    if len(values) < 4 or len(set(values)) == 1:
        return None
    q1, _, q3 = statistics.quantiles(values, n=4, method="inclusive")
    spread = q3 - q1
    return q1 - 3 * spread, q3 + 3 * spread


def sample_metrics(prefix, expected):
    metrics = {}
    with plink_rows(prefix + ".imiss", ["FID", "IID", "N_MISS", "N_GENO", "F_MISS"]) as rows:
        for row in rows:
            pair = row["FID"], row["IID"]
            tested, missing = int(row["N_GENO"]), int(row["N_MISS"])
            if pair in metrics or not 0 <= missing <= tested or not tested:
                raise ValueError(f"{prefix}.imiss 样本重复或缺失数无效 {pair}")
            metrics[pair] = {"fid": pair[0], "iid": pair[1], "missing_rate": missing / tested,
                             "called": tested - missing}
    observed = set()
    with plink_rows(prefix + ".het", ["FID", "IID", "O(HOM)", "E(HOM)", "N(NM)", "F"]) as rows:
        for row in rows:
            pair = row["FID"], row["IID"]
            if pair in observed or pair not in metrics:
                raise ValueError(f"{prefix}.het 存在重复或不明样本 {pair}")
            observed.add(pair)
            n, hom, e_hom = int(row["N(NM)"]), int(row["O(HOM)"]), float(row["E(HOM)"])
            if not 0 <= hom <= n <= metrics[pair]["called"] or not 0 <= e_hom <= n:
                raise ValueError(f"{prefix}.het 杂合度统计不一致 {pair}")
            value = float(row["F"])
            metrics[pair].update(het_sites=n, observed_het=(n-hom)/n if n else None,
                                 expected_het=(n-e_hom)/n if n else None,
                                 inbreeding_f=value if math.isfinite(value) else None)
    if set(metrics) != expected or observed != expected:
        raise ValueError("样本缺失率、杂合度报告与本轮分析样本不一致")
    missing_fence = fences([v["missing_rate"] for v in metrics.values()])
    values = [v["inbreeding_f"] for v in metrics.values() if v["inbreeding_f"] is not None]
    het_fence = fences(values)
    for row in metrics.values():
        flags = []
        if row["missing_rate"] >= .10 or (missing_fence and row["missing_rate"] > missing_fence[1]):
            flags.append("high_missingness")
        f = row["inbreeding_f"]
        if f is None:
            flags.append("heterozygosity_unavailable")
        elif het_fence and not het_fence[0] <= f <= het_fence[1]:
            flags.append("heterozygosity_outlier")
        row["flags"] = flags
    return list(metrics.values())


def related_pairs(path, expected, minimum=.185):
    pairs, found = set(), []
    with plink_rows(path, ["FID1", "IID1", "FID2", "IID2", "PI_HAT"]) as rows:
        for row in rows:
            a, b = (row["FID1"], row["IID1"]), (row["FID2"], row["IID2"])
            pair = tuple(sorted((a, b)))
            if a == b or pair in pairs or a not in expected or b not in expected:
                raise ValueError(f"亲缘报告含重复或不匹配样本 {pair}")
            pairs.add(pair)
            value = fraction(row["PI_HAT"])
            if value is None:
                raise ValueError(f"亲缘估计不可用 {pair}")
            if value >= minimum:
                found.append({"first": list(a), "second": list(b), "pi_hat": value})
    required_pairs = len(expected) * (len(expected) - 1) // 2
    if len(pairs) != required_pairs:
        raise ValueError(f"亲缘报告仅有 {len(pairs)}/{required_pairs} 对，请检查全集与 LD 剪枝")
    return {"tested_pairs": len(pairs), "threshold": minimum, "flagged_pairs": found}
