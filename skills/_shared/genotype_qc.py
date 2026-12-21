"""Stream sample-level VCF quality and verify the missing-call mask in PLINK 1 BED."""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
import threading
from functools import lru_cache
from pathlib import Path


def scan_timeout():
    value = int(os.environ.get("TRAITPILOT_VCF_TIMEOUT", "14400"))
    if value <= 0:
        raise ValueError("TRAITPILOT_VCF_TIMEOUT 必须是正整数秒")
    return value


def query_lines(cmd, timeout):
    """Bound memory and enforce the deadline even if the child stops writing."""
    with tempfile.TemporaryFile() as err, subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=err, bufsize=1024 * 1024) as proc:
        expired = threading.Event()

        def expire():
            if proc.poll() is None:
                expired.set()
                proc.kill()

        timer = threading.Timer(timeout, expire)
        timer.daemon = True
        timer.start()
        try:
            yield from proc.stdout
            rc = proc.wait()
            if expired.is_set() or rc == 124:
                raise TimeoutError(f"bcftools query 超时（{timeout}s），未完成全量校验")
            err.seek(0)
            msg = err.read(2048).decode(errors="replace").strip()
            if rc or "EOF marker is absent" in msg or "[E::" in msg:
                raise OSError(f"bcftools query rc={rc} {msg[:400]}")
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()
            proc.wait()


def header_fields(header):
    samples = next((line.split("\t")[9:] for line in header.splitlines()
                    if line.startswith("#CHROM\t")), None)
    if not samples or len(set(samples)) != len(samples):
        raise ValueError("VCF 样本表头缺失、为空或含重名")
    tags = set(re.findall(r"^##FORMAT=<ID=([^,>]+)", header, re.M))
    if "GT" not in tags:
        raise ValueError("VCF 头部没有 FORMAT/GT 定义")
    return samples, tags


# Mutually exclusive DP bins and GQ bins for *called* genotypes. A dot is unknown,
# never zero. GT missing includes half-calls, which PLINK imports as missing.
@lru_cache(maxsize=32768)
def _bins(cell):
    gt, dp, gq = cell.split(b":")
    if b"." in gt:
        return 0, 9 if dp == b"0" else None
    if not gt or not re.fullmatch(rb"[0-9]+(?:[/|][0-9]+)*", gt):
        raise ValueError(f"无效 GT {gt!r}")
    d = -1 if dp == b"." else int(dp)
    q = -1 if gq == b"." else int(gq)
    if (d < 0 and dp != b".") or (q < 0 and gq != b"."):
        raise ValueError(f"无效 DP 或 GQ {cell!r}")
    return (1 if d == 0 else 2 if d < 0 else 3 if d < 3 else 4,
            5 if q == 0 else 6 if q < 0 else 7 if q < 20 else 8)


def _summary(bins):
    missing, zero, unknown, low, normal, q0, qu, qlow, _, missing_zero, assessed = bins
    called = zero + unknown + low + normal
    return dict(called=called, missing=missing, dp_zero_called=zero,
                dp_zero_missing=missing_zero, dp_gq_assessed=assessed,
                dp_unknown_called=unknown, dp_1_2_called=low,
                gq_zero_called=q0, gq_unknown_called=qu, gq_lt20_called=q0 + qlow,
                usable_after_dp0=called - zero, missing_after_dp0=missing + zero)


def _chrom(chrom, autosomes):
    chrom = chrom.lower().removeprefix(b"chr")
    if chrom.isdigit():
        return int(chrom)
    # PLINK 1 encodes X, Y, XY and MT numerically in BIM files.
    if chrom in (b"x", b"y", b"xy", b"mt", b"m"):
        return (autosomes or 22) + {b"x": 1, b"y": 2, b"xy": 3, b"mt": 4, b"m": 4}[chrom]
    return chrom


class BedMask:
    """Read one BIM row and one packed BED row per eligible VCF record."""
    def __init__(self, prefix, sample_names, vcf_names, autosomes=None):
        self.prefix = prefix
        self.autosomes = autosomes
        order = {s: i for i, s in enumerate(sample_names)}
        self.bits = [(order[s] // 4, (order[s] % 4) * 2) for s in vcf_names]
        self.stride = (len(order) + 3) // 4

    def __enter__(self):
        self.bed = open(self.prefix + ".bed", "rb")
        try:
            if self.bed.read(3) != b"\x6c\x1b\x01":
                raise ValueError("无效 BED 文件")
            self.bim = open(self.prefix + ".bim", "rb")
        except BaseException:
            self.bed.close()
            raise
        return self

    def __exit__(self, *exc):
        self.bed.close()
        self.bim.close()

    def row(self, chrom, pos, ref, alt, filt):
        c = _chrom(chrom, self.autosomes)
        if self.autosomes and not (isinstance(c, int) and 1 <= c <= self.autosomes):
            return None
        if (filt != b"PASS" or ref not in (b"A", b"C", b"G", b"T")
                or alt not in (b"A", b"C", b"G", b"T") or ref == alt):
            return None
        bim = self.bim.readline().split()
        if (len(bim) != 6 or _chrom(bim[0], self.autosomes) != c or bim[3] != pos
                or set(bim[4:]) != {ref, alt}):
            raise ValueError(f"BIM 与 PASS 双等位 SNP 顺序或等位基因不符，VCF {chrom!r}:{pos!r}，BIM {bim[:6]}")
        data = self.bed.read(self.stride)
        if len(data) != self.stride:
            raise ValueError("BED 被截断")
        return data

    def finish(self):
        if self.bim.readline() or self.bed.read(1):
            raise ValueError("PLINK 有未与输入 VCF 对齐的多余位点")


def scan(bcf, path, samples, tags, *, bed=None, gvcf=False, final=False):
    """One complete traversal. Keep only counts, endpoints and the current record."""
    dp = "%DP" if "DP" in tags else "."
    gq = "%GQ" if "GQ" in tags else "."
    fields = "%GT" if gvcf else f"%GT:{dp}:{gq}"
    fmt = "%CHROM\t%POS\t%REF\t%ALT\t%FILTER[\t" + fields + "]\n"
    rows = query_lines([bcf, "query", "-f", fmt, path], scan_timeout())
    # 0..4 GT/DP, 5..8 GQ, 9 missing GT at DP=0, 10 positive DP with GQ.
    counts = [[0] * 11 for _ in samples]
    n = passed = dots = selected = mismatches = residual = 0
    first = last = bad = None
    try:
        for line in rows:
            if not line.endswith(b"\n"):
                raise ValueError("VCF 查询输出在记录中途截断")
            chrom, pos, ref, alt, filt, *calls = line[:-1].split(b"\t")
            if not chrom or not pos.isdigit() or len(calls) != len(samples):
                raise ValueError(f"第 {n + 1} 条记录的坐标或样本列数异常")
            n += 1
            last = (chrom, pos)
            if first is None:
                first = last
            passed += filt == b"PASS"
            dots += filt == b"."
            if final and filt != b"PASS":
                for cell in calls:
                    residual += _bins(cell)[0] == 1
                continue
            if bed is not None:
                packed = bed.row(chrom, pos, ref, alt, filt)
                if packed is None:
                    continue
            selected += 1
            if gvcf:
                for bins, gt in zip(counts, calls):
                    if not gt or b"." in gt:
                        bins[0] += 1
                    else:
                        bins[2] += 1
                        bins[6] += 1
                continue
            for i, cell in enumerate(calls):
                d, q = _bins(cell)
                bins = counts[i]
                bins[d] += 1
                if q is not None:
                    bins[q] += 1
                    if d >= 3 and q != 6:
                        bins[10] += 1
                if bed is not None:
                    offset, shift = bed.bits[i]
                    is_missing = ((packed[offset] >> shift) & 3) == 1
                    if is_missing != (d <= 1):
                        mismatches += 1
                        if bad is None:
                            bad = f"{chrom.decode()}:{pos.decode()} {samples[i]} {cell.decode()}"
    finally:
        rows.close()
    if bed is not None:
        bed.finish()
    summary = _summary([sum(col) for col in zip(*counts)])
    summary.update(records=n, passed=passed, filter_missing=dots, selected=selected,
                   has_dp="DP" in tags, has_gq="GQ" in tags,
                   by_sample={s: _summary(b) for s, b in zip(samples, counts)})
    if final:
        summary["dp_zero_nonpass_called"] = residual
    if bed is not None:
        summary.update(mask_mismatches=mismatches, first_mismatch=bad)
    return summary, first, last


def report_quality(rep, label, stats, *, require_quality=False, final=False):
    """Report unknown measurements separately. Low depth/GQ are diagnostic bins only."""
    rep.genotype_qc[label] = stats
    usable = stats["usable_after_dp0"]
    total = stats["selected"] * len(stats["by_sample"])
    zero = stats["dp_zero_called"]
    empty = [s for s, b in stats["by_sample"].items() if not b["usable_after_dp0"]]
    rep.add(f"{label}.genotypes", "hard", usable > 0 and not empty,
            f"排除 DP=0 后有效分型 {usable}/{total}，无可用分型样本 {empty[:6]}")
    if total and usable / total < .5:
        rep.add(f"{label}.genotype_completeness", "warn", False,
                f"有效分型仅 {usable/total:.1%}，检查深度、缺失和过滤条件")
    if final:
        residual = zero + stats["dp_zero_nonpass_called"]
        rep.add(f"{label}.dp_zero", "hard", residual == 0,
                f"仍有 {residual} 个 DP=0 分型，须重做样本级掩蔽并重建索引" if residual else "无残留 DP=0 分型")
    if not usable:
        return
    unmeasured = [s for s, b in stats["by_sample"].items() if not b["dp_gq_assessed"]]
    detail = (f"非缺失分型 {stats['called']}，其中 DP=0 {zero}，另有 DP=0 且 GT 缺失 {stats['dp_zero_missing']}，"
              f"DP>0 且有 GQ {stats['dp_gq_assessed']}，DP=1–2 {stats['dp_1_2_called']}，"
              f"DP 未知 {stats['dp_unknown_called']}，GQ=0 {stats['gq_zero_called']}，"
              f"GQ<20 {stats['gq_lt20_called']}，GQ 未知 {stats['gq_unknown_called']}")
    if unmeasured:
        detail += f"。缺乏 DP 或 GQ 依据的样本 {unmeasured[:6]}"
    if require_quality and unmeasured:
        rep.incomplete(f"{label}.quality", detail)
    else:
        rep.add(f"{label}.quality", "warn", not (unmeasured or zero or
                stats["dp_unknown_called"] or stats["gq_unknown_called"]
                or stats["dp_1_2_called"] or stats["gq_lt20_called"]), detail)


def file_id(filename):
    path = Path(filename).resolve(strict=True)
    stat = path.stat()
    return [str(path), stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns]
