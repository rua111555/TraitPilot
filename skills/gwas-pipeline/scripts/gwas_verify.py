#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""gwas_verify.py —— GWAS 管线各阶段的**结果值**校验器（阶段间门禁）

它解决什么问题
==============
GWAS 各阶段脚本原本只在末尾 `date > "${RUN_DIR}/.done/<stage>.done"`。`set -e` 能挡住
"工具返回非零"，但挡不住**返回 0 而产物是错的**：

    plink -maf 0.6 把位点全滤光 → 空 bfile，rc=0 → `.done` 照写 → GEMMA/rMVP 拿到 0 个
    位点（或直接报"没有可分析个体"，也可能安静地吐出只有表头的结果）
    样本在 `--keep` 里被丢了一半 → 关联结果少了一半人 → 无任何环节会报错
    `-maf` 参数写错/没传进去 → 过滤没生效，结果看起来完全正常

本脚本把这些"结果值是否可信"变成**可执行判据**，供阶段脚本在写 `.done` 之前调用：
不通过 → 写 `.failed` 而不写 `.done` → 编排层停止推进。

判据分级（与 WGS 门禁同一套语义，见 `skills/_shared/verify_core.py`）
------------------------------------------------------------------
  hard  不过 → 该阶段判失败，**不写 .done**
  warn  不过 → 仍写 .done，但告警进 `.verify/<stage>.json` 与 stdout，编排层汇报时带出

设计约束
--------
- **只解析产物，不重跑重活**：判据读 `.bed/.bim/.fam`、过滤后 `.frq/.lmiss/.hwe`、
  关联结果表与图文件；不替用户重跑 plink/gemma/rMVP。S0 流式核对原 VCF 与 BED 的缺失分型。
- **不变量优先于阈值**：`.bed` 的字节数必须等于 `3 + n_var × ⌈n_ind/4⌉`（PLINK 1
  SNP-major 格式的结构不变量，抓截断，不需要任何工具）；样本集只能减不能凭空变；
  位点数只能减不能增。这些是**等式**，不是经验阈值。
- **阈值必须由调用方声明**（`--maf/--geno/--hwe/--min-snps/--min-samples`，或
  `run.params.json` 的 `filter` / `min_*`）：声明后按 hard 判；未声明则登记一条 warn
  **明说"未做该判定"** —— 不静默通过，也不误拦。
- 工具用 `command -v` 语义的 `tool()` 运行时探测（S0 需 bcftools）。

用法（由阶段脚本在写 .done 前调用）
-----------------------------------
    python "${VERIFIER}" --stage 00_format_convert --run-dir "${RUN_DIR}" \\
        --prefix "${PREFIX}" --vcf "${IN_VCF}"

    python "${VERIFIER}" --stage 00.5_qc_filter --run-dir "${RUN_DIR}" \\
        --prefix "${OUT_PREFIX}" --input-bfile "${IN_BFILE}" \\
        --qc-prefix "${OUT_PREFIX}.qc" --maf 0.01 --geno 0.2 --hwe 1e-6

⚠️ 参数缺省时回落到 `{RUN_DIR}/run.params.json`，键名见 `_PARAM_KEYS`。
退出码：0=通过（含仅告警），1=有 hard 项未过。
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import os
import sys
from pathlib import Path

# 判据容器/进程调用/阶段注册与 WGS 门禁**共用同一份**（skills/_shared/verify_core.py）。
# ⚠️ sys.path 注入而非相对 import：本脚本被阶段脚本以绝对路径调用，不在任何包内。
_SHARED = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "_shared")
if _SHARED not in sys.path:
    sys.path.insert(0, _SHARED)
from genotype_qc import BedMask, file_id, header_fields, report_quality, scan  # noqa: E402
from verify_core import (  # noqa: E402
    Report, have, make_stage_registry, run, tool,
)
from heritability_gate import (  # noqa: E402
    STAGE as HERITABILITY_STAGE, association_input, checked_summary, eligible_traits,
    load_summary, read_object, sha256, summary_path,
)

from gwas_qc_evidence import (fraction, hwe_metrics, hwe_rows, plink_rows, related_pairs,
                         sample_metrics)
from gwas_result_evidence import (association_rows, candidate_genes, summarize_models, write_tsv)
from gwas_analysis_plan import design, plan_key

_STAGES, stage = make_stage_registry()

# 从 run.params.json 读取的键（CLI 优先）。集中列出便于将来加 schema 时对账：
# 校验器读的每个键都必须能在 Stage 0 的 schema 里声明，否则就是"读得到、写不出"
# 的纸面通路（WGS 侧踩过：min_variants_indel 只在 warn 文案里教用户怎么写）。
_PARAM_KEYS = ("prefix", "vcf", "input_bfile", "qc_prefix", "filter",
               "min_snps", "min_samples", "keep", "remove",
               # S1–S5（Phase 2/3）
               "bfile", "grm_prefix", "pca_prefix", "assoc", "kinship", "pheno",
               "trait", "methods", "csv_dir", "map", "source", "sig_file",
               "sig_thresh", "images_dir", "region", "region_gt", "out_prefix",
               "top_site", "keep_file", "gff", "assembly_report", "pre_qc_prefix", "relatedness")

# 位点数/样本数下限的"显式不做"语义（与 WGS 的 min_variants 一致）：
#   正整数 → 判定并 hard；整数 0 → 明确不做（登记 warn 说明）；其它 → 畸形，hard。
def _parse_floor(raw, label):
    """返回 (value, err)。value=None 表示"未声明"，err 非空表示畸形值。"""
    if raw is None or raw == "":
        return None, None
    try:
        v = int(raw)
    except (TypeError, ValueError):
        return None, f"{label} 不是整数：{raw!r}"
    if v < 0:
        return None, f"{label} 不能为负：{raw!r}"
    return v, None


class GwasReport(Report):
    """GWAS 报告：去掉 reads 相关字段（那是 WGS 的概念），加上跨阶段可复用的实测值。

    ⚠️ 为什么不直接改基类：WGS 的 `.verify/*.json` 被下游 `--prev-reads-file` 直接读
    `read_totals`/`primary_totals`，改基类会让 WGS 的报告 JSON 变样。子类化让两边
    各自稳定 —— 这也是共享骨架能落地的前提。
    """

    def __init__(self, stage_name, run_dir):
        super().__init__(stage_name, run_dir)
        # 跨阶段对账用的实测值：下一阶段可以比 n_samples / sample_ids_sha / n_variants
        self.extras: dict = {}

    def as_dict(self):
        d = super().as_dict()
        d.pop("read_totals", None)
        d.pop("primary_totals", None)
        d.update(self.extras)
        return d


# --------------------------------------------------------------------------- #
# PLINK 数据集的读取（bfile / ped+map 两种形态都认）
# --------------------------------------------------------------------------- #

def _read_lines(path):
    """逐行读文本（.gz 自动解压）。文件不存在返回 None。"""
    if not have(path):
        return None
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8", errors="replace") as f:
        return f.read().splitlines()


def load_bfile(prefix):
    """读取 `.bed/.bim/.fam` 三件套；不完整则返回 (None, 缺什么)。"""
    need = {ext: prefix + ext for ext in (".bed", ".bim", ".fam")}
    missing = [p for p in need.values() if not have(p)]
    if missing:
        return None, missing

    fam = _read_lines(prefix + ".fam") or []
    n_var = 0
    with open(prefix + ".bim", "rb") as bim:
        for n_var, line in enumerate(bim, 1):
            if len(line.split()) != 6:
                return None, [f"{prefix}.bim 第 {n_var} 行不是 6 列"]
    samples = []
    for i, ln in enumerate(fam, 1):
        cols = ln.rstrip("\n").split("\t")
        if len(cols) < 2:
            cols = ln.split()
        if len(cols) != 6:
            return None, [f"{prefix}.fam 第 {i} 行不是 6 列（{len(cols)} 列）"]
        samples.append((cols[0], cols[1]))
    return {"form": "bfile", "prefix": prefix, "n_var": n_var,
            "n_ind": len(samples), "samples": samples}, []


def load_pedmap(prefix):
    """读取 `.ped/.map`；逐行校验 `ped` 的字段数 == 6 + 2×n_var（结构不变量）。"""
    need = {ext: prefix + ext for ext in (".ped", ".map")}
    missing = [p for p in need.values() if not have(p)]
    if missing:
        return None, missing

    maps = _read_lines(prefix + ".map") or []
    for i, ln in enumerate(maps, 1):
        if len(ln.split()) != 4:
            return None, [f"{prefix}.map 第 {i} 行不是 4 列"]
    n_var = len(maps)
    peds = _read_lines(prefix + ".ped") or []
    expect = 6 + 2 * n_var
    samples = []
    for i, ln in enumerate(peds, 1):
        cols = ln.split()
        if len(cols) != expect:
            return None, [f"{prefix}.ped 第 {i} 行有 {len(cols)} 个字段，"
                          f"按 {n_var} 个位点应为 {expect}（6+2×{n_var}）"]
        samples.append((cols[0], cols[1]))
    return {"form": "pedmap", "prefix": prefix, "n_var": n_var,
            "n_ind": len(peds), "samples": samples}, []


def load_dataset(prefix):
    """自动识别 bfile / pedmap。同时存在时以 bfile 为准（下游用 --bfile）。"""
    bf, miss_b = load_bfile(prefix)
    if bf is not None:
        return bf, []
    pm, miss_p = load_pedmap(prefix)
    if pm is not None:
        return pm, []
    return None, (miss_b or []) + (miss_p or [])


def bed_expected_size(n_var, n_ind):
    """PLINK 1 SNP-major `.bed` 的字节数：3 字节魔数 + 每个位点 ⌈n_ind/4⌉ 字节。

    这是**格式定义**推导出的等式，不是经验阈值；已在真实 GWAS 产物上标定
    （20000 SNP × 162 个体 → 820003 字节，实测吻合）。
    """
    return 3 + n_var * math.ceil(n_ind / 4)


BED_MAGIC = b"\x6c\x1b\x01"          # 0x6c 0x1b 0x01 = PLINK 1, SNP-major


def check_bed(rep, prefix, n_var, n_ind, label="bed"):
    """`.bed` 的魔数 + 字节数不变量（抓截断/错位，不需要 plink）。"""
    path = prefix + ".bed"
    if not have(path):
        rep.add(f"{label}.exists", "hard", False, f"文件不存在或为空: {path}")
        return
    with open(path, "rb") as f:
        magic = f.read(3)
    rep.add(f"{label}.magic", "hard", magic == BED_MAGIC,
            f"{os.path.basename(path)} 魔数={magic.hex()}（期望 6c1b01）"
            if magic != BED_MAGIC else "6c1b01（PLINK 1 SNP-major）")
    actual = os.path.getsize(path)
    expect = bed_expected_size(n_var, n_ind)
    rep.add(f"{label}.size", "hard", actual == expect,
            f"{actual} 字节 = 3 + {n_var} 位点 × ⌈{n_ind}/4⌉={math.ceil(n_ind / 4)}"
            f" → 期望 {expect}" if actual == expect else
            f"**字节数不符**：实际 {actual}，按 {n_var} 位点 × {n_ind} 个体应为 {expect}"
            f"（差 {actual - expect:+d} 字节）—— 抓截断/写了一半的 .bed")


def _read_keep_file(path):
    """读 `keep.txt`（FID IID；也接受只有 IID 的单列）。返回 (set, err)。"""
    if not have(path):
        return None, f"keep 文件不存在或为空：{path}"
    pairs = set()
    for ln in (_read_lines(path) or []):
        toks = ln.split()
        if len(toks) >= 2:
            pairs.add((toks[0], toks[1]))
        elif len(toks) == 1:
            pairs.add((toks[0], toks[0]))
    if not pairs:
        return None, f"keep 文件里没有有效样本：{path}"
    return pairs, None


def sample_key(samples):
    """样本集指纹（排序后的 FID\\tIID 的 sha256 前 16 位）——跨阶段对账用。"""
    h = hashlib.sha256()
    for fid, iid in sorted(samples):
        h.update(f"{fid}\t{iid}\n".encode())
    return h.hexdigest()[:16]


# --------------------------------------------------------------------------- #
# VCF 侧：样本表头
# --------------------------------------------------------------------------- #

def vcf_samples(path):
    """读 `#CHROM` 行取样本列表；读不到返回 None（不抛）。"""
    if not have(path):
        return None
    opener = gzip.open if path.endswith(".gz") else open
    try:
        with opener(path, "rt", encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("#CHROM"):
                    cols = line.rstrip("\n").split("\t")
                    return cols[9:] if len(cols) > 9 else []
                if not line.startswith("#"):
                    return None
    except Exception:                                        # noqa: BLE001
        return None
    return None


# --------------------------------------------------------------------------- #
# 过滤参数
# --------------------------------------------------------------------------- #

def parse_filter(v):
    """把 run.params.json 的 `filter` 解析成 dict。

    支持两种书写形态（都来自既有文档）：
      · dict：`{"geno": 0.2, "maf": 0.01, "hwe": 1e-6}`
      · 字符串：`"genos=0.2 maf=0.01 hwe=1e-6"`（编排层 --filter 的原样）
      以及无键名的三数字形态：`"0.2 0.01 1e-6"`（按 geno/maf/hwe 顺序）
    返回 (dict, err)。畸形值返回 (None, 原因) —— 调用方判 hard，不静默降级。
    """
    if v is None or v == "":
        return {}, None
    if isinstance(v, dict):
        out = {}
        for k, val in v.items():
            k2 = {"genos": "geno", "missing": "geno"}.get(str(k).lower(), str(k).lower())
            if k2 not in ("geno", "maf", "hwe"):
                continue
            try:
                out[k2] = float(val)
            except (TypeError, ValueError):
                return None, f"filter.{k} 不是数字：{val!r}"
        return out, None
    if isinstance(v, str):
        toks = v.replace(",", " ").split()
        kv = {}
        for t in toks:
            if "=" in t:
                k, val = t.split("=", 1)
                k = {"genos": "geno", "missing": "geno"}.get(k.lower(), k.lower())
                if k in ("geno", "maf", "hwe"):
                    try:
                        kv[k] = float(val)
                    except ValueError:
                        return None, f"filter 里的 {k}={val!r} 不是数字"
        if kv:
            return kv, None
        if len(toks) == 3:
            try:
                return {"geno": float(toks[0]), "maf": float(toks[1]),
                        "hwe": float(toks[2])}, None
            except ValueError:
                return None, f"filter 三数字形态无法解析：{v!r}"
        return {}, None
    return None, f"filter 类型不支持：{type(v).__name__}"


# --------------------------------------------------------------------------- #
# 通用判据
# --------------------------------------------------------------------------- #

def check_dataset_core(rep, ds, label):
    """两种形态共用的核心判据：位点数/个体数 > 0、ID 不重复。"""
    rep.add(f"{label}.variants", "hard", ds["n_var"] > 0,
            f"{ds['n_var']} 个位点" if ds["n_var"] > 0 else "**0 个位点** —— 空数据集")
    rep.add(f"{label}.samples", "hard", ds["n_ind"] > 0,
            f"{ds['n_ind']} 个个体" if ds["n_ind"] > 0 else "**0 个个体** —— 空数据集")
    pairs = ds["samples"]
    dup_pairs = len(pairs) - len(set(pairs))
    rep.add(f"{label}.ids_unique", "hard", dup_pairs == 0,
            f"FID/IID 唯一（{len(pairs)} 个）" if dup_pairs == 0 else
            f"有 {dup_pairs} 个重复的 FID/IID —— 下游关联会按 ID 连接，重复会让结果串行")


def _vcf_id_forms():
    """VCF 样本名与 PLINK FID/IID 的常见对应写法。

    ⚠️ 这不是"随便多认几种"——一条真实教训：本项目自己的 GWAS 产物
    （`Pig_geno/gwas_test`）里 `.fam` 是 `FID=IID=et10`，而同目录的 VCF 表头是
    `et10_et10`（PLINK `--recode vcf` 把样本名写成 `FID_IID`）。只比 IID 会把
    **162 个样本全部判成"丢了"**，而数据本身完全正确 —— 那是"拦下好数据"，
    与"放过坏数据"同样是致命的。
    """
    return (
        ("iid", lambda fid, iid: iid),
        ("fid", lambda fid, iid: fid),
        ("fid_iid", lambda fid, iid: f"{fid}_{iid}"),
        ("iid_iid", lambda fid, iid: f"{iid}_{iid}"),
        ("fid:iid", lambda fid, iid: f"{fid}:{iid}"),
    )


def check_samples_match_vcf(rep, ds, vcf):
    """`.fam` 的样本集必须与输入 VCF 的样本集**逐一对上**（允许几种常见命名约定）。

    判定方式是"在某个约定下**集合完全相等**"，不是"看起来差不多"：只要有一个样本
    对不上就判失败，并列出缺/多的前几个。
    """
    vs = vcf_samples(vcf) if vcf else None
    if vs is None:
        rep.incomplete("samples_vs_vcf",
                "未能读取输入 VCF 的样本表头（文件不存在 / 无 #CHROM 行）——"
                "**未做**样本集对账，本阶段不能声称样本没丢")
        return
    want = set(vs)
    forms = {name: {fn(fid, iid) for fid, iid in ds["samples"]}
             for name, fn in _vcf_id_forms()}
    matched = [name for name, s in forms.items() if s == want and len(s) == len(vs) == len(ds["samples"])]
    if matched:
        rep.extras["sample_id_convention"] = matched[0]
        rep.add("samples_vs_vcf", "hard", True,
                f"{len(want)} 个样本逐一匹配（命名约定 `{matched[0]}`）")
        return

    # 没匹配上：用"最接近"的约定给出可诊断的差异，并写明试过哪些约定
    best = min(forms, key=lambda n: len(forms[n] ^ want))
    got = forms[best]
    missing = sorted(want - got)
    extra = sorted(got - want)
    detail = (f"VCF {len(want)} 个 / PLINK {len(got)} 个；按 `{best}` 对账仍有差异"
              f"（已试 {', '.join(forms)}）")
    if missing:
        detail += f"；**丢了 {len(missing)} 个**: {', '.join(missing[:5])}"
    if extra:
        detail += f"；多出 {len(extra)} 个: {', '.join(extra[:5])}"
    rep.add("samples_vs_vcf", "hard", False, detail)


# --------------------------------------------------------------------------- #
# Stage S0：VCF → PLINK
# --------------------------------------------------------------------------- #

def _source_ids(vcf, prefix, form):
    extensions = (".bed", ".bim", ".fam") if form == "bfile" else (".ped", ".map")
    return [file_id(vcf)] + [file_id(prefix + ext) for ext in extensions]


def _conversion_qc(args, rep, ds):
    """Recheck the actual PLINK output, independently of how S0 was generated."""
    bcf = tool("bcftools")
    if not bcf:
        rep.need_tool("bcftools", "验证输入 VCF 与 PLINK 分型")
        return
    params = _load_params(args.run_dir)
    if params.get("vcf") and Path(params["vcf"]).resolve() != Path(args.vcf).resolve():
        rep.add("source.vcf", "hard", False, "必须核对 run.params.json 中的原始 VCF")
        return
    ids = _source_ids(args.vcf, args.prefix, ds["form"])
    rc, header, err = run([bcf, "view", "-h", args.vcf])
    if rc:
        rep.incomplete("vcf.readable", f"bcftools view -h rc={rc} {err[:240]}")
        return
    samples, tags = header_fields(header)
    gt_only = params.get("genotype_only") is True
    if gt_only and ({"DP", "GQ"} & tags or "##GATKCommandLine" in header
                    or args.vcf.endswith(".filter.vcf.gz")):
        raise ValueError("genotype_only 只适用于无 DP/GQ 的外部 GT 数据，不可绕过 WGS 校验")
    if ds["form"] == "pedmap":
        if not gt_only:
            raise ValueError("VCF 质控要求 BED/BIM/FAM，旧 PED 无法核验逐分型掩蔽")
        stats, _, _ = scan(bcf, args.vcf, samples, tags)
    else:
        fmt = dict(_vcf_id_forms())[rep.extras["sample_id_convention"]]
        names = [fmt(*pair) for pair in ds["samples"]]
        count = params.get("autosome_count")
        if count is not None and (type(count) is not int or not 1 <= count <= 95):
            raise ValueError("autosome_count 需要是 1–95 的整数")
        with BedMask(args.prefix, names, samples, count) as bed:
            stats, _, _ = scan(bcf, args.vcf, samples, tags, bed=bed)
        bad = stats["mask_mismatches"]
        rep.add("vcf.dp_zero_mask", "hard", bad == 0,
                f"逐样本缺失状态与原始 GT 及 DP=0 对账，差异 {bad}，"
                f"首个差异 {stats['first_mismatch'] or '无'}")
    report_quality(rep, "vcf", stats, require_quality=not gt_only)
    rep.add("variants_vs_vcf", "hard", ds["n_var"] == stats["selected"],
            f"原始 VCF {stats['records']} 条，目标 {stats['selected']}，PLINK {ds['n_var']}")
    if ids != _source_ids(args.vcf, args.prefix, ds["form"]):
        raise ValueError("校验期间 VCF 或 PLINK 文件发生变化")
    rep.extras.update(genotype_qc_version=1, source_files=ids,
                      genotype_only=gt_only, autosome_count=params.get("autosome_count"))


def require_conversion(run_dir, params, prefix=None):
    """Prevent old .done files or changed inputs from bypassing S0 on resume."""
    root = Path(run_dir)
    stage_name = "00_format_convert"
    report_path = root / ".verify" / (stage_name + ".json")
    if not (params.get("vcf") or report_path.exists()
            or (root / ".done" / (stage_name + ".done")).exists()
            or (root / "scripts" / (stage_name + ".sh")).exists()):
        return None  # standalone external bfile
    report = read_object(report_path)
    qc = report.get("genotype_qc", {}).get("vcf", {})
    if (report.get("stage") != stage_name or report.get("pass") is not True
            or report.get("status") != "PASS" or report.get("genotype_qc_version") != 1
            or not qc.get("usable_after_dp0") or not report.get("checks")
            or report.get("output_form") not in ("bfile", "pedmap")
            or (not report.get("genotype_only") and (report.get("output_form") != "bfile"
                or not qc.get("by_sample")
                or not all(b.get("dp_gq_assessed") for b in qc["by_sample"].values())))
            or (report.get("output_form") == "bfile" and qc.get("mask_mismatches") != 0)
            or report.get("incomplete_checks") or report.get("hard_failures")
            or not (root / ".done" / (stage_name + ".done")).is_file()
            or (root / ".failed" / (stage_name + ".failed")).exists()):
        raise ValueError("S0 缺少有效的逐分型质量报告，需从原 VCF 重新转换并核验")
    if (report["genotype_only"] != (params.get("genotype_only") is True)
            or report["autosome_count"] != params.get("autosome_count")):
        raise ValueError("S0 质控模式或染色体范围已改变，请重跑 S0")
    files = report["source_files"]
    source = params.get("vcf") or files[0][0]
    original = prefix or params.get("input_bfile") or os.path.splitext(files[1][0])[0]
    if files != _source_ids(source, original, report["output_form"]):
        raise ValueError("S0 输入或产物已改变，请重新转换及质控")
    return files


def _qc_ids(prefix):
    return [file_id(prefix + ext) for ext in (".bed", ".bim", ".fam")]


def genotype_inputs(args, params, *, resume=False):
    """Bind downstream reports to the exact audited S0 and filtered files."""
    root = Path(args.run_dir)
    key = plan_key(root, params)
    if resume and key:
        report = read_object(root / ".verify" / (args.stage + ".json"))
        if report.get("plan_key") != key:
            raise ValueError("本阶段不是当前分析方案的产物，不能续跑")
        if args.stage in _ASSOC_FORMATS:
            _recheck_design(root, params, report, args.stage)
    qc_stage = "00.5_qc_filter"
    source = require_conversion(root, params, args.input_bfile if args.stage == qc_stage else None)
    if args.stage == "00_format_convert":
        if not source:
            raise ValueError("S0 缺少分型质量报告")
        return {}
    qc_path = root / ".verify" / (qc_stage + ".json")
    inputs = {"conversion_files": source} if source else {}
    if args.stage == qc_stage and not resume:
        return inputs
    # An external bfile can start at S0.2. Once QC is present, bind its output too.
    if not source and not qc_path.exists():
        return inputs
    qc = read_object(qc_path)
    if not source and not qc.get("qc_files"):
        return inputs  # legacy standalone QC report
    if not qc.get("qc_diagnostics"):
        raise ValueError("S0.5 缺少本轮样本/位点诊断，须重新质控")
    if (qc.get("stage") != qc_stage or qc.get("pass") is not True
            or qc.get("status") != "PASS" or not qc.get("checks")
            or qc.get("hard_failures") or qc.get("incomplete_checks")
            or qc.get("conversion_files") != source
            or not (root / ".done" / (qc_stage + ".done")).is_file()
            or (root / ".failed" / (qc_stage + ".failed")).exists()):
        raise ValueError("S0.5 与当前 S0 不匹配或未通过，请从质控阶段重新运行")
    files = qc["qc_files"]
    prefix = args.bfile or params.get("bfile") or os.path.splitext(files[0][0])[0]
    if files != _qc_ids(prefix):
        raise ValueError("过滤后的 PLINK 文件已变化，请重新质控")
    inputs["qc_files"] = files
    for info in qc.get("qc_selection_files", []) + qc.get("qc_diagnostic_files", []):
        if file_id(info[0]) != info:
            raise ValueError("S0.5 的输入或已确认样本名单已变化，请重新质控")
    alignment = root / "pheno_align" / "keep.txt"
    keep = params.get("keep_file") or (alignment if alignment.exists() else None)
    if keep and file_id(keep) not in qc.get("qc_selection_files", []):
        raise ValueError("本轮 keep_file 与 S0.5 不一致，请按批准的样本集重新质控")
    if args.stage in ("01.5_heritability", "02_gemma", "03_mvp"):
        upstream = "01_kinship_pca"
        report = read_object(root / ".verify" / (upstream + ".json"))
        if (report.get("stage") != upstream or report.get("pass") is not True
                or (root / ".failed" / (upstream + ".failed")).exists()
                or not (root / ".done" / (upstream + ".done")).is_file()
                or report.get("hard_failures") or report.get("incomplete_checks")
                or any(report.get(key) != value for key, value in inputs.items())
                or not report.get("analysis_files")):
            raise ValueError("S1 的 PCA/亲缘报告未通过或来自旧质控，需重新计算 S1")
        for info in report["analysis_files"]:
            if file_id(info[0]) != info:
                raise ValueError("PCA 或亲缘产物已变化，需重新校验 S1")
        recorded = {info[0]: info for info in report["analysis_files"]}
        options = params.get("heritability") or {}
        explicit = options.get("grm_prefix")
        grm = explicit or params.get("grm_prefix")
        pca = params.get("pca_prefix")
        expected = [pca + ".eigenvec", pca + ".eigenval"] if pca else []
        if grm:
            text = [grm + ".grm.gz", grm + ".grm.id"]
            binary = [grm + suffix for suffix in (".grm.bin", ".grm.N.bin", ".grm.id")]
            if all(Path(path).exists() for path in binary):
                expected.extend(binary)
            elif explicit or any(Path(path).exists() for path in text + binary):
                expected.extend(text)
        if any(file_id(path)[0] not in recorded for path in expected):
            raise ValueError("run.params.json 的 PCA/GRM 与本轮 S1 校验产物不一致")
        inputs["structure_files"] = report["analysis_files"]
    if resume and args.stage != qc_stage:
        report = read_object(root / ".verify" / (args.stage + ".json"))
        if any(report.get(key) != value for key, value in inputs.items()):
            raise ValueError("本阶段报告与当前分型或质控产物不一致，请重新运行")
    return inputs


def stage_evidence_files(report):
    yield from report.get("annotation_files", [])
    yield from report.get("design_files", [])
    yield from report.get("analysis_files", [])
    yield from report.get("association_files", [])
    union = report.get("significance")
    if union:
        yield union["tsv"]
        yield from (m["source"] for m in union["models"])
    genes = report.get("candidate_genes")
    if genes:
        yield genes["tsv"]
        yield from genes["sources"]


def check_artifact_freshness(rep, paths):
    """A validation rerun must not certify outputs older than their genotype input."""
    files = [file_id(path) for path in paths]
    if rep.extras.get("qc_files"):
        baseline = max(info[4] for info in rep.extras["qc_files"])
        if any(info[4] < baseline for info in files):
            rep.incomplete("analysis.freshness", "分析产物早于本轮质控数据，必须重新计算")
    return files


@stage("00_format_convert")
def verify_format_convert(args, rep):
    """S0：产出的 PLINK 数据集结构完整、样本一个不丢、位点数不是 0。"""
    prefix = args.prefix
    ds, miss = load_dataset(prefix)
    if ds is None:
        rep.add("dataset.exists", "hard", False,
                "PLINK 数据集不完整：" + ("; ".join(miss) if miss else "未知原因"))
        return

    rep.extras.update({"output_form": ds["form"], "n_variants": ds["n_var"],
                       "n_samples": ds["n_ind"],
                       "sample_ids_sha": sample_key(ds["samples"])})
    check_dataset_core(rep, ds, ds["form"])
    if ds["form"] == "bfile":
        check_bed(rep, prefix, ds["n_var"], ds["n_ind"])
    else:
        rep.add("pedmap.shape", "warn", True,
                "只产出 ped/map（未产出 bfile）—— 后续阶段若用 `--bfile` 会找不到文件")

    check_samples_match_vcf(rep, ds, args.vcf)

    if not rep.blocked:
        try:
            _conversion_qc(args, rep, ds)
        except OSError as exc:
            rep.incomplete("vcf.genotypes", str(exc))
        except ValueError as exc:
            rep.add("vcf.genotypes", "hard", False, str(exc))

    _declared_floors(rep, args, ds)


# --------------------------------------------------------------------------- #
# Stage S0.5：QC 过滤
# --------------------------------------------------------------------------- #

def check_post_filter_qc(rep, prefix, n_var, thresholds):
    specs = [(".frq", "MAF", "maf", min), (".lmiss", "F_MISS", "geno", max),
             (".hwe", "P", "hwe", min)]
    for extension, column, name, reducer in specs:
        path = prefix + extension
        count = 0
        value = None

        def collect(rows):
            nonlocal count, value
            for row in rows:
                count += 1
                number = fraction(row[column])
                if number is None:
                    raise ValueError(f"{column} 在 {row['SNP']} 无法评估")
                value = number if value is None else reducer(value, number)

        try:
            if extension == ".hwe":
                collect(hwe_rows(path))
            else:
                with plink_rows(path, ["SNP", column]) as rows:
                    collect(rows)
        except (OSError, ValueError) as exc:
            rep.add("qc" + extension, "hard", False, str(exc))
            continue
        rep.add(f"qc{extension}.rows", "hard", count == n_var,
                f"{count} 行，预期 {n_var} 个过滤后位点")
        threshold = thresholds.get(name)
        if threshold is None:
            rep.add(f"qc.{name}", "warn", False, f"未声明阈值，{reducer.__name__}({column})={value}")
        else:
            ok = value is not None and (value <= threshold + 1e-9 if name == "geno"
                                        else value >= threshold - (1e-12 if name == "hwe" else 1e-9))
            rep.add(f"qc.{name}", "hard", ok,
                    f"{reducer.__name__}({column})={value}，阈值 {threshold:g}")


def check_qc_diagnostics(args, rep, before_count, after):
    if not args.pre_qc_prefix:
        rep.incomplete("qc.diagnostics", "缺少过滤前 HWE、样本缺失率和杂合度报告，请用新模板重跑 S0.5")
        return
    try:
        threshold = _effective_filter(args)[0].get("hwe")
        diagnostic_p = threshold if threshold is not None and threshold > 0 else 1e-6
        pre, post = args.pre_qc_prefix, args.qc_prefix or args.prefix + ".qc"
        pairs = set(after["samples"])
        report = {
            "before": {"hwe": hwe_metrics(pre + ".hwe", diagnostic_p), "samples": sample_metrics(pre, pairs)},
            "after": {"hwe": hwe_metrics(post + ".hwe", diagnostic_p), "samples": sample_metrics(post, pairs)},
        }
        expected = {"before": before_count, "after": after["n_var"]}
        for key, rows in report.items():
            stats = rows["hwe"]["overall"]
            if stats["records"] != expected[key]:
                raise ValueError(f"{key} HWE 记录数 {stats['records']}，预期 {expected[key]}")
        stats = report["before"]["hwe"]["overall"]
        if not stats["tested"]:
            raise ValueError("过滤前没有可评估的 HWE 位点")
        flagged = [x for x in report["before"]["samples"] if x["flags"]]
        severe = stats["below"] / stats["tested"] >= .10
        rep.add("qc.hwe_distribution", "warn", not severe,
                f"P<{diagnostic_p:g}：{stats['below']}/{stats['tested']}，"
                f"杂合子不足 {stats['het_deficit']}，过多 {stats['het_excess']}；"
                "偏离超过 10% 时复核分层、亲缘、批次及覆盖")
        rep.add("qc.sample_distribution", "warn", not flagged,
                f"{len(flagged)} 个样本需复核，前 10 个 {[x['iid'] for x in flagged[:10]]}")
        rep.extras["qc_diagnostics"] = report
        rep.extras["qc_diagnostic_files"] = [file_id(prefix + ext) for prefix in (pre, post)
                                             for ext in (".imiss", ".het", ".hwe")]
        rep.extras["qc_review_required"] = bool(severe or flagged)
    except (OSError, ValueError) as exc:
        rep.incomplete("qc.diagnostics", str(exc))


@stage("00.5_qc_filter")
def verify_qc_filter(args, rep):
    """S0.5：输出 bfile 结构完整、样本不丢、位点只减不增、过滤参数真的生效。"""
    out = args.prefix
    alignment = Path(args.run_dir) / "pheno_align" / "keep.txt"
    if alignment.exists():
        command = Path(_SHARED).parent / "gwas-pheno-align/scripts/pheno_align.py"
        rc, stdout, stderr = run([sys.executable, str(command), "check", "--outdir", str(alignment.parent)])
        if rc:
            rep.incomplete("out.alignment", "样本对齐审批无效，" + (stderr or stdout).strip())
            return
    if alignment.exists() and (not args.keep_file or Path(args.keep_file).resolve() != alignment.resolve()):
        rep.add("out.expected_samples", "hard", False, "S0.5 必须使用本轮已确认的表型对齐 keep.txt")
        return
    ds, miss = load_dataset(out)
    if ds is None:
        rep.add("dataset.exists", "hard", False,
                "输出 PLINK 数据集不完整：" + ("; ".join(miss) if miss else "未知原因"))
        return
    if ds["form"] != "bfile":
        rep.add("output_form", "hard", False,
                "S0.5 的契约产物是 **bfile**（`--make-bed`），实际只看到 ped/map —— "
                "下游 GEMMA/rMVP 都需要 `--bfile`")
    rep.extras.update({"n_variants": ds["n_var"], "n_samples": ds["n_ind"],
                       "sample_ids_sha": sample_key(ds["samples"]),
                       "output_form": ds["form"]})
    check_dataset_core(rep, ds, "out")
    if ds["form"] == "bfile":
        check_bed(rep, out, ds["n_var"], ds["n_ind"], label="out.bed")

    # --- 与输入比：样本守恒 + 位点只减不增 ---
    in_ds, in_miss = load_dataset(args.input_bfile) if args.input_bfile else (None, [])
    if in_ds is None:
        rep.add("input.exists", "hard", False,
                "读不到 S0.5 的输入数据集（--input-bfile / run.params.json 的 "
                "input_bfile）：" + ("; ".join(in_miss) if in_miss else "未提供"))
    else:
        rep.extras.update({"n_variants_in": in_ds["n_var"],
                           "n_samples_in": in_ds["n_ind"]})
        rep.add("variants_monotonic", "hard", ds["n_var"] <= in_ds["n_var"],
                f"位点 {in_ds['n_var']} → {ds['n_var']}（过滤只能减少）"
                if ds["n_var"] <= in_ds["n_var"] else
                f"**位点数变多了**：{in_ds['n_var']} → {ds['n_var']} —— 输出不是这份输入的过滤结果")
        out_set = set(ds["samples"])
        in_set = set(in_ds["samples"])
        keep_ids = None
        if args.keep_file:
            keep_ids, kerr = _read_keep_file(args.keep_file)
            if kerr:
                rep.add("keep_file", "hard", False, kerr)
            else:
                missing = sorted(keep_ids - out_set)
                extra = sorted(out_set - keep_ids)
                rep.add("out.expected_samples", "hard", not missing and not extra,
                        f"输出样本集 == keep.txt 的 {len(keep_ids)} 个样本"
                        if not missing and not extra else
                        f"**输出与 keep.txt 不一致**：少 {len(missing)} 个（前 3：{missing[:3]}），"
                        f"多 {len(extra)} 个（前 3：{extra[:3]}）—— S0.5 没按 S0.2 的分析集过滤")
                rep.add("samples_subset", "hard", out_set <= in_set,
                        f"输出样本全部来自输入（{len(out_set)}/{len(in_set)}）"
                        if out_set <= in_set else
                        f"**输出里出现了输入没有的样本**：{sorted(out_set - in_set)[:5]}")
        # 没有 keep 文件时：样本默认必须一个不丢；只有参数显式声明 keep/remove 才是预期内减少
        declared = bool(args.keep or args.remove)
        same = (ds["n_ind"] == in_ds["n_ind"] and out_set == in_set)
        level = "warn" if declared else "hard"
        if keep_ids is not None:
            # 有 keep 文件时，"样本减少"是 S0.2 的正常结果，由 out.expected_samples 判
            rep.add("samples_conserved", "warn", True,
                    f"按 keep.txt 取子集：输入 {in_ds['n_ind']} → 分析 {ds['n_ind']} 个样本")
        else:
            rep.add("samples_conserved", level, same or declared,
                    "样本集与输入完全一致" if same else
                    (f"样本数 {in_ds['n_ind']} → {ds['n_ind']}（参数显式声明了 keep/remove，"
                     f"属预期）" if declared else
                     f"**样本集变了**：{in_ds['n_ind']} → {ds['n_ind']}，且 run.params.json "
                     f"没有声明 keep/remove —— 静默丢样本是最难发现的一类错误"))
        if in_ds["n_var"] > 0:
            keep_rate = ds["n_var"] / in_ds["n_var"]
            rep.extras["retention"] = round(keep_rate, 4)
            rep.add("retention", "warn", keep_rate >= 0.5,
                    f"位点保留率 {keep_rate:.1%}" if keep_rate >= 0.5 else
                    f"位点保留率只有 {keep_rate:.1%}（< 50%）—— 确认过滤阈值是否过严")

    # --- 过滤参数生效性（读过滤后自己的实测值）---
    flt, err = _effective_filter(args)
    if err:
        rep.add("filter_params", "hard", False, err)
        flt = {}
    qc_prefix = args.qc_prefix or (out + ".qc")
    check_post_filter_qc(rep, qc_prefix, ds["n_var"], flt)
    if not rep.blocked and (args.pre_qc_prefix or rep.extras.get("conversion_files")):
        check_qc_diagnostics(args, rep, in_ds["n_var"], ds)
        selection = [file_id(args.input_bfile + ext) for ext in
                     ((".bed", ".bim", ".fam") if in_ds["form"] == "bfile" else (".ped", ".map"))]
        if args.keep_file:
            selection.append(file_id(args.keep_file))
        rep.extras["qc_selection_files"] = selection

    _declared_floors(rep, args, ds)


def _declared_floors(rep, args, ds):
    """`--min-snps` / `--min-samples`：声明了才 hard，未声明登记 warn（不静默通过）。"""
    for label, raw, actual in (("min_snps", args.min_snps, ds["n_var"]),
                               ("min_samples", args.min_samples, ds["n_ind"])):
        val, err = _parse_floor(raw, label)
        if err:
            rep.add(label, "hard", False, err + "—— 想开这条判据却没生效，不放行")
        elif val is None:
            rep.add(label, "warn", False,
                    f"未声明 {label}，**未做该判定**（实测 {actual}）—— "
                    f"本阶段不声称已达到预期规模")
        elif val == 0:
            rep.add(label, "warn", False,
                    f"{label}=0：显式声明**不做**该判定（实测 {actual}）")
        else:
            rep.add(label, "hard", actual >= val,
                    f"实测 {actual} ≥ 声明下限 {val}" if actual >= val else
                    f"**实测 {actual} < 声明下限 {val}**")


# --------------------------------------------------------------------------- #
# Phase 2/3：S1–S5 的共用读取与判据
# --------------------------------------------------------------------------- #

def as_pvalue(raw):
    """把 P 值字符串解析成 [0,1] 的 float；不可用（NA/nan/空/越界）返回 None。

    ⚠️ 不把 `0` 当无效：极端效应下 P 会下溢成 0.0（rMVP 实测最小 5.7e-36），
    把它判无效会让**最强信号**反而被算成"缺值"。是否"全 0"由调用方单独判。
    """
    if raw is None:
        return None
    s = str(raw).strip().strip('"')
    if s.lower() in ("", "na", "nan", "null", "none", "."):
        return None
    try:
        v = float(s)
    except (TypeError, ValueError):
        return None
    return v if 0.0 <= v <= 1.0 else None


def read_assoc(path):
    """读 GEMMA 的 `.assoc.txt`：返回 (header, rows)。

    兼容头部 `##` 元信息行与 `#chr...` 列名行；没有列名行时以第一行数据为列名
    （实测存在这种产物：golden 样本的 assoc 就没有 `##` 段）。
    """
    lines = _read_lines(path) or []
    header, rows = None, []
    for ln in lines:
        if not ln.strip():
            continue
        if ln.startswith("##"):
            continue
        if ln.startswith("#"):
            toks = ln.lstrip("#").strip().split()
            if "p_wald" in toks or "rs" in toks:
                header = toks
            continue
        toks = ln.rstrip().split("\t")
        if len(toks) == 1:
            toks = ln.split()
        if header is None:
            header = toks
            continue
        if len(toks) != len(header):
            continue
        rows.append(dict(zip(header, toks)))
    return header, rows


def read_csv_rows(path):
    """读 rMVP 的 `{trait}.{method}.csv`（带表头）。"""
    import csv as _csv
    lines = _read_lines(path)
    if lines is None:
        return None, None
    rd = list(_csv.reader(lines))
    if not rd:
        return None, None
    header = [c.strip().strip('"') for c in rd[0]]
    rows = [[c.strip().strip('"') for c in r] for r in rd[1:] if any(c.strip() for c in r)]
    return header, rows


def find_p_column(header, trait, method):
    """定位 P 值列：优先 `P.value`，其次 `<trait>.<method>`（rMVP 实测列名）。

    返回 (idx, 说明) 或 (None, 原因)。rMVP 的 CSV 里 P 值列名是**表型名.方法名**
    （实测 `IMF.MLM`），不是 `P.value` —— 只认 `P.value` 会把真实产物判成"缺 P 列"。
    """
    norm = [h.strip().strip('"') for h in header]
    if "P.value" in norm:
        return norm.index("P.value"), "P.value"
    want = f"{trait}.{method}"
    if want in norm:
        return norm.index(want), want
    # 退化：列名以 trait 开头且方法出现在名字里
    for i, h in enumerate(norm):
        if h.lower().startswith(str(trait).lower()) and method.lower() in h.lower():
            return i, h
    return None, f"表头里既没有 P.value 也没有 {want}（实际：{norm}）"


def image_kind(path):
    """按文件头判图片类型；不是已知图片格式返回 None。"""
    with open(path, "rb") as f:
        head = f.read(12)
    if head.startswith(b"%PDF"):
        return "pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head.startswith(b"GIF8"):
        return "gif"
    return None


def read_eigenvec(path):
    """读 `.eigenvec`（gcta64 无表头，PLINK 有 `#FID IID PC1…` 表头）。

    返回 (ids, n_pc) 或 (None, 原因)。
    """
    lines = _read_lines(path)
    if lines is None:
        return None, f"文件不存在或为空：{path}"
    ids, n_pc = [], None
    for ln in lines:
        if not ln.strip():
            continue
        toks = ln.split()
        if any(t.upper() == "PC1" for t in toks) or toks[0].startswith("#"):
            continue
        if len(toks) < 3:
            return None, f"{os.path.basename(path)} 有一行少于 3 列：{ln[:60]}"
        ids.append(toks[1])
        n_pc = len(toks) - 2
    if not ids:
        return None, f"{os.path.basename(path)} 里没有任何个体"
    return (ids, n_pc), None


def read_eigenval(path):
    vals = []
    for ln in (_read_lines(path) or []):
        try:
            vals.append(float(ln.split()[0]))
        except (IndexError, ValueError):
            continue
    return vals


def parse_region(region):
    """解析 `chr:start-end` / `chr:start:end` → (chr, start, end)。失败返回 None。"""
    if not region:
        return None
    s = str(region).strip().replace(",", "")
    if ":" not in s:
        return None
    chrom, rest = s.split(":", 1)
    parts = rest.replace("-", ":").split(":")
    if len(parts) != 2:
        return None
    try:
        return chrom, int(parts[0]), int(parts[1])
    except ValueError:
        return None


def count_region_variants(prefix, region):
    """从 `.bim` 数区域内的位点数（不调 plink —— 纯文本，零依赖）。"""
    parsed = parse_region(region)
    if parsed is None:
        return None
    chrom, start, end = parsed
    lines = _read_lines(prefix + ".bim")
    if lines is None:
        return None
    n = 0
    for ln in lines:
        toks = ln.split()
        if len(toks) < 4:
            continue
        if str(toks[0]) != str(chrom):
            continue
        try:
            pos = int(toks[3])
        except ValueError:
            continue
        if start <= pos <= end:
            n += 1
    return n


def read_source_pvalues(path):
    """把上游关联结果读成 {SNP: P}（GEMMA assoc 或 rMVP CSV 都认）。

    返回 (pairs, err)。`pairs` 只含 P 值可解析的位点。
    """
    if not have(path):
        return None, f"源结果文件不存在或为空：{path}"
    try:
        with association_rows(path) as (records, _):
            out = {snp: p for snp, _, _, p in records if p is not None}
    except (OSError, ValueError) as exc:
        return None, str(exc)
    return (out, None) if out else (None, f"{path} 没有有效 P 值")


def _gzip_lines(path):
    """gzip 文本行；文件不存在/解压失败返回 (None, 原因)。"""
    if not have(path):
        return None, f"文件不存在或为空：{path}"
    try:
        with gzip.open(path, "rt", encoding="utf-8", errors="replace") as f:
            return f.read().splitlines(), None
    except Exception as e:                                    # noqa: BLE001
        return None, f"gzip 解压失败：{path}: {e!r}"


def _check_images(rep, images_dir, label="plots", required=True):
    """`images_dir` 下至少一张图，且每张的**文件头**必须是真图片。

    `required=False` 时"没有图"只记 warn —— 给 S1 的回退路径用（没有 gcta64/R 时
    只出 PCA 数值，不产热图；数值产物仍按 hard 判）。
    

    只判"文件存在且非空"不够：R 崩溃时常常留下 0 字节文件，或把错误信息写进
    `.pdf`。实测真实产物里既有 `.pdf`（`%PDF`）也有 `.jpg`（`\\xff\\xd8\\xff`）。
    """
    if not images_dir or not os.path.isdir(images_dir):
        rep.add(f"{label}.dir", "warn" if not required else "hard", False,
                f"图片目录不存在：{images_dir!r}" +
                (" —— 本阶段的核心产物是图，必须有" if required else "（未核对图）"))
        return
    found = [os.path.join(images_dir, f) for f in sorted(os.listdir(images_dir))
             if f.lower().endswith((".pdf", ".png", ".jpg", ".jpeg", ".gif"))]
    rep.add(f"{label}.count", "warn" if not required else "hard", len(found) >= 1,
            f"{len(found)} 张图" if found else
            ("**一张图都没有** —— 作图步骤没跑或没落盘" if required else "没有图（未核对图）"))
    if len(found) < 2:
        rep.add(f"{label}.manhattan_qq", "warn", False,
                f"只有 {len(found)} 张图：文档要求曼哈顿图 + QQ 图至少各一张")
    bad = [(os.path.basename(p), image_kind(p)) for p in found if image_kind(p) is None]
    rep.add(f"{label}.magic", "hard", not bad,
            f"{len(found)} 张图的文件头都合法" if not bad else
            f"这些文件的文件头不是图片（大概率是 0 字节或错误信息）：{bad[:5]}")
    tiny = [os.path.basename(p) for p in found if os.path.getsize(p) < 1024]
    if tiny:
        rep.add(f"{label}.size", "warn", False,
                f"这些图小于 1KB，可能是空图：{tiny[:5]}")


# --------------------------------------------------------------------------- #
# Stage S1：亲缘矩阵 + PCA
# --------------------------------------------------------------------------- #

@stage("01_kinship_pca")
def verify_kinship_pca(args, rep):
    """S1：GRM 形状正确、亲缘矩阵方阵对称、PCA 每个个体都在且有主成分。"""
    bf = args.bfile or args.input_bfile
    ds, miss = load_dataset(bf) if bf else (None, [])
    if ds is None:
        rep.add("bfile.exists", "hard", False,
                "读不到输入 bfile：" + ("; ".join(miss) if miss else "未提供"))
        return
    rep.extras.update({"n_samples": ds["n_ind"],
                       "sample_ids_sha": sample_key(ds["samples"])})
    check_dataset_core(rep, ds, "in")

    # --- GRM（GCTA 三件套的 .grm.id 与 .grm.gz）---
    grm = args.grm_prefix
    if not grm:
        rep.add("grm", "warn", False, "未提供 --grm-prefix，**未核对** GRM")
    else:
        ids = _read_lines(grm + ".grm.id")
        if ids is None:
            # 回退路径（无 gcta64 → plink --pca）本来就不产 GRM：如实登记"未核对"，
            # 不硬拦（那样回退路径永远过不了门禁），也不假装核过。
            rep.add("grm.id", "warn", False,
                    f"找不到 {grm}.grm.id —— GRM 未产出（gcta64 回退路径下属预期），"
                    f"**本阶段未核对 GRM**")
        else:
            rep.add("grm.id.rows", "hard", len(ids) == ds["n_ind"],
                    f"{len(ids)} 行 == {ds['n_ind']} 个个体" if len(ids) == ds["n_ind"]
                    else f"**{len(ids)} 行 ≠ {ds['n_ind']} 个个体** —— GRM 与输入不是同一批人")
        if ids is None:
            # GRM 整体未产出（回退路径）→ 不再要求 .grm.gz；否则会"承诺未核对、
            # 却仍把缺文件判 hard"，回退路径永远过不了门禁。
            pass
        else:
            lines, err = _gzip_lines(grm + ".grm.gz")
            if err:
                rep.add("grm.gz", "hard", False, err)
            else:
                bad = next((i for i, ln in enumerate(lines, 1)
                            if len(ln.split()) != 4), None)
                rep.add("grm.gz.shape", "hard", bad is None,
                        f"{len(lines)} 行，都是 4 列（V1 V2 值）" if bad is None else
                        f"第 {bad} 行不是 4 列 —— .grm.gz 损坏或不是 GCTA 产物")

    # --- 对称亲缘矩阵（GCTA 输出只有下三角，R 补全后才可判）---
    kt = args.kinship
    if not kt:
        rep.add("kinship", "warn", False,
                "未提供 --kinship（对称矩阵文件），**未核对**亲缘矩阵")
    elif not have(kt):
        rep.add("kinship", "warn", False,
                f"声明了亲缘矩阵但文件不存在：{kt} —— 回退路径下属预期，**未核对**对称性")
    else:
        lines = [ln for ln in (_read_lines(kt) or []) if ln.strip()]
        # R's write.table(col.names=NA) adds an empty header cell for row IDs.
        head = lines[0].split()
        n = len(head)
        body = [line.split() for line in lines[1:]]
        if body and len(body[0]) == n + 1:
            rep.add("kinship.row_order", "hard", [row[0] for row in body] == head,
                    "按行号核对亲缘矩阵的行和列 ID")
            body = [row[1:] for row in body]
        square = n == len(body) == ds["n_ind"] and all(len(row) == n for row in body)
        rep.add("kinship.square", "hard", square,
                f"{n}×{len(body)}，输入 {ds['n_ind']} 个个体"
                if square else
                f"**不是 {ds['n_ind']}×{ds['n_ind']} 方阵**（列名 {n}、数据行 {len(body)}）")
        rep.add("kinship.ids", "hard", set(head) == {i for _, i in ds["samples"]},
                "行名集合 == 输入样本集" if set(head) == {i for _, i in ds["samples"]} else
                "**行名集合与输入样本集不一致** —— 个体对不上号")
        # 对称性抽查（全查对 162×162 也就 2.6 万次比较，但大群体用抽样）
        try:
            mat = [[float(x) for x in row] for row in body]
            pairs = min(n, 200)
            asym = max((abs(mat[i][j] - mat[j][i]) for i in range(pairs)
                        for j in range(pairs)), default=0.0)
            rep.add("kinship.symmetric", "hard", asym <= 1e-6,
                    f"抽样对称性最大偏差 {asym:.2g}" if asym <= 1e-6 else
                    f"**矩阵不对称**（最大偏差 {asym:.4g}）—— 下三角补全那一步可能漏了")
            diag = [mat[i][i] for i in range(n)]
            bad_diag = [d for d in diag if not (0.5 <= d <= 2.0)]
            rep.add("kinship.diag", "warn", not bad_diag,
                    f"对角 {min(diag):.3f}~{max(diag):.3f}（GRM 应接近 1）" if not bad_diag
                    else f"{len(bad_diag)} 个个体的对角值不在 0.5~2.0：{bad_diag[:5]}")
        except (ValueError, IndexError):
            rep.add("kinship.matrix", "hard", False, "亲缘矩阵里有无法解析的数值")

    # --- PCA ---
    pca = args.pca_prefix
    if not pca:
        rep.add("pca", "hard", False,
                "未提供 --pca-prefix —— PCA 是本阶段的**核心产物**（后续协变量），必须有")
    else:
        ev, err = read_eigenvec(pca + ".eigenvec")
        if err:
            rep.add("pca.eigenvec", "hard", False, err)
        else:
            ids, n_pc = ev
            rep.add("pca.rows", "hard", len(ids) == ds["n_ind"],
                    f"{len(ids)} 个体，{n_pc} 个主成分"
                    if len(ids) == ds["n_ind"] else
                    f"**{len(ids)} 行 ≠ {ds['n_ind']} 个个体** —— PCA 掉了个体")
            rep.add("pca.ids", "hard", set(ids) == {i for _, i in ds["samples"]},
                    "个体 ID 集合 == 输入样本集"
                    if set(ids) == {i for _, i in ds["samples"]} else
                    "**个体 ID 集合不一致** —— 协变量会按行序错配到别人身上")
        vals = read_eigenval(pca + ".eigenval")
        if not vals:
            rep.add("pca.eigenval", "hard", False, f"找不到或读不出 {pca}.eigenval")
        else:
            mono = all(vals[i] + 1e-9 >= vals[i + 1] for i in range(len(vals) - 1))
            rep.add("pca.eigenval.order", "hard", mono,
                    f"{len(vals)} 个特征值，降序" if mono else
                    "**特征值不是降序** —— 主成分顺序错了，协变量会取错")
            rep.add("pca.eigenval.positive", "hard", vals[0] > 0,
                    f"PC1 特征值 {vals[0]:.4g}" if vals[0] > 0 else
                    "**PC1 特征值 ≤ 0** —— PCA 没真正算出来")

    if not rep.blocked:
        files = ([pca + suffix for suffix in (".eigenvec", ".eigenval")] if pca else [])
        files.extend(path for path in (kt, grm + ".grm.id" if grm else "",
                                       grm + ".grm.gz" if grm else "", args.relatedness) if have(path))
        if grm:
            files.extend(grm + suffix for suffix in (".grm.bin", ".grm.N.bin") if have(grm + suffix))
        rep.extras["analysis_files"] = check_artifact_freshness(rep, files)
    if args.relatedness:
        try:
            metrics = related_pairs(args.relatedness, set(ds["samples"]))
            flags = len(metrics["flagged_pairs"])
            rep.extras["relatedness"] = metrics
            rep.add("kinship.related_pairs", "warn", not flags,
                    f"估计 {metrics['tested_pairs']} 对，{flags} 对 PI_HAT ≥ {metrics['threshold']:g}")
        except (ValueError, OSError) as exc:
            rep.incomplete("kinship.related_pairs", str(exc))
    elif rep.extras.get("qc_files"):
        rep.incomplete("kinship.related_pairs", "缺少质控后样本的 PLINK 亲缘诊断")
    _check_images(rep, args.images_dir or os.path.join(args.run_dir, "out"),
                  "plots", required=False)


# --------------------------------------------------------------------------- #
# Stage S1.5：遗传力估计
# --------------------------------------------------------------------------- #

@stage(HERITABILITY_STAGE)
def verify_heritability(args, rep):
    run_dir = Path(args.run_dir)
    try:
        summary = load_summary(run_dir)
        allowed = eligible_traits(summary)
        for trait in allowed:
            association_input(run_dir, "gemma", summary, trait)
            if "mvp" in summary["files"]:
                association_input(run_dir, "mvp", summary, trait)
        if "mvp" in summary["files"]:
            association_input(run_dir, "mvp", summary)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        rep.add("heritability.result", "hard", False, str(exc))
        return
    estimated = sum(model["decision"] != "unavailable" for model in summary["traits"].values())
    rep.add("heritability.result", "hard", estimated > 0,
            f"{estimated}/{len(summary['traits'])} 个性状完成估计，{len(allowed)} 个可进入 GWAS"
            if estimated else "没有可估计遗传力的性状，请查看各性状的失败原因")
    for trait, model in summary["traits"].items():
        decision = model["decision"]
        if decision == "unavailable":
            rep.add(f"trait[{trait}]", "warn", False, model["reason"])
            continue
        rep.add(f"trait[{trait}]", "warn", decision != "uncertain",
                f"h²={model['h2']:.4f}，95% CI [{model['ci_low']:.4f}, {model['ci_high']:.4f}]，"
                f"N={model['n']}，阈值={summary['options']['threshold']:g}，判定={decision}")
    rep.extras.update({"summary_sha256": sha256(summary_path(run_dir)), "eligible_traits": allowed,
                       "skip_gwas": not allowed})


# --------------------------------------------------------------------------- #
# Stage S2：GEMMA
# --------------------------------------------------------------------------- #

def _assoc_path(args):
    if args.assoc:
        return args.assoc
    if args.prefix:
        return os.path.join(args.run_dir, "output", args.prefix + "_GWAS.assoc.txt")
    return ""


@stage("02_gemma")
def verify_gemma(args, rep):
    """S2：assoc 有 P 列、模型真的拟合了（不是全 nan / beta 全 0）、行数与输入对得上。"""
    path = _assoc_path(args)
    if not path or not have(path):
        rep.add("assoc.exists", "hard", False,
                f"关联结果不存在或为空：{path!r}（--assoc / run.params.json 的 assoc）")
        return
    header, rows = read_assoc(path)
    if not header or "p_wald" not in header:
        rep.add("assoc.header", "hard", False,
                f"结果表没有 p_wald 列（实际列：{header}）—— 不是 GEMMA -lmm 的输出？")
        return
    files = check_artifact_freshness(rep, [path])
    rep.extras["association_files"] = files
    rep.extras["association_models"] = [
        {"path": files[0][0], "trait": args.trait or "", "label": "GEMMA", "p_column": "p_wald"}]
    rep.add("assoc.header", "hard", True, "列名含 p_wald")
    rep.add("assoc.rows", "hard", len(rows) > 0,
            f"{len(rows)} 个位点" if rows else "**0 个位点** —— 关联没有产出")
    if not rows:
        return

    # 1) 模型是否真的拟合：P 值不能整列 nan，beta/se 不能整列 0
    vals = [as_pvalue(r.get("p_wald")) for r in rows]
    valid = [v for v in vals if v is not None]
    frac = len(valid) / len(rows)
    rep.add("assoc.p_valid", "hard", frac >= 0.9,
            f"{len(valid)}/{len(rows)} 个 p_wald 可解析（{frac:.1%}）" if frac >= 0.9 else
            f"**只有 {len(valid)}/{len(rows)}（{frac:.1%}）个 p_wald 可解析** —— "
            f"大量 nan 说明模型根本没拟合出来（表型/协变量/亲缘矩阵对不上）")
    if 0.9 <= frac < 0.99:
        rep.add("assoc.p_valid_ratio", "warn", False,
                f"{1 - frac:.1%} 的位点 p_wald 是 nan（个别位点拟合失败，通常可接受）")

    def _col_floats(name):
        out = []
        for r in rows:
            try:
                out.append(float(r.get(name)))
            except (TypeError, ValueError):
                out.append(None)
        return out

    beta = _col_floats("beta")
    if all(v == 0 for v in beta if v is not None) and any(v is not None for v in beta):
        rep.add("assoc.beta", "hard", False,
                "**beta 整列为 0** —— 模型没有估计出效应（实测真实产物里就是这样："
                "beta=0、se=0、p_wald=nan，最后却被当成正常结果拿去作图）")
    else:
        rep.add("assoc.beta", "hard", True, "beta 不是整列 0")
    se = _col_floats("se")
    if all(v == 0 for v in se if v is not None) and any(v is not None for v in se):
        rep.add("assoc.se", "warn", False, "se 整列为 0（与 beta 全 0 同源，模型可能退化）")

    # 2) 与输入规模对账
    bf = args.bfile or args.input_bfile
    ds, _miss = load_dataset(bf) if bf else (None, [])
    if ds is not None:
        rep.extras.update({"n_variants_in": ds["n_var"], "n_samples": ds["n_ind"]})
        rep.add("assoc.vs_bfile", "hard", len(rows) <= ds["n_var"],
                f"结果 {len(rows)} ≤ 输入 {ds['n_var']} 个位点"
                if len(rows) <= ds["n_var"] else
                f"**结果位点数 {len(rows)} 多于输入 {ds['n_var']}** —— 结果不是这份输入的")
        if len(rows) < 0.5 * ds["n_var"]:
            rep.add("assoc.coverage", "warn", False,
                    f"只分析了 {len(rows)}/{ds['n_var']}（{len(rows)/ds['n_var']:.0%}）个位点 —— "
                    f"查 -maf/-miss 阈值是否过严")

    # 3) 亲缘矩阵（-k）形状
    kin = args.kinship
    if kin and have(kin):
        lines = [ln for ln in (_read_lines(kin) or []) if ln.strip()]
        n = len(lines[0].split()) if lines else 0
        ok = n == len(lines) and (ds is None or n == ds["n_ind"])
        rep.add("kinship.shape", "hard", ok,
                f"亲缘矩阵 {n}×{len(lines)}" if ok else
                f"**亲缘矩阵 {n}×{len(lines)}** —— 与个体数（{ds['n_ind'] if ds else '?'}）不符")

    # 4) GEMMA 的 `##` 元信息（有则对账；没有不扣分，实测有产物不带）
    meta_n = meta_snp = None
    for ln in (_read_lines(path) or []):
        if not ln.startswith("##"):
            continue
        low = ln.lower()
        try:
            if "number of analyzed individuals" in low:
                meta_n = int(ln.split("=")[-1])
            elif "number of analyzed snps" in low:
                meta_snp = int(ln.split("=")[-1])
        except ValueError:
            pass
    if meta_snp is not None:
        rep.add("meta.snps", "hard", meta_snp == len(rows),
                f"元信息声明 {meta_snp} 个位点 == 实际 {len(rows)} 行"
                if meta_snp == len(rows) else
                f"**元信息说分析了 {meta_snp} 个位点，实际只有 {len(rows)} 行** —— 结果被截断")
    if meta_n is not None and ds is not None:
        if rep.extras.get("analysis_design"):
            effective = next(iter(rep.extras["analysis_design"]["n_effective"].values()))
            rep.add("analysis.sample_count", "hard", meta_n == effective,
                    f"GEMMA 报告 {meta_n}，方案实际有效样本 {effective}")
        rep.add("meta.samples", "hard", meta_n <= ds["n_ind"],
                f"分析了 {meta_n}/{ds['n_ind']} 个个体"
                if meta_n <= ds["n_ind"] else
                f"**分析了 {meta_n} 个个体，多于输入的 {ds['n_ind']}** —— 结果不是这份输入的")


# --------------------------------------------------------------------------- #
# Stage S3：rMVP
# --------------------------------------------------------------------------- #

@stage("03_mvp")
def verify_mvp(args, rep):
    """S3：每个 trait×method 都有结果、P 列对得上、三种方法的位点集合一致。"""
    traits = getattr(args, "association_traits", None) or ([args.trait] if args.trait else [])
    if not traits:
        rep.add("trait", "hard", False,
                "未提供 --trait / run.params.json 的 trait —— 无法定位 {trait}.{method}.csv")
        return
    for trait in traits:
        _verify_mvp_trait(args, rep, trait, label_prefix=f"trait[{trait}]." if len(traits) > 1 else "")


def _verify_mvp_trait(args, rep, trait, label_prefix):
    methods = [m.strip() for m in str(args.methods or "GLM,MLM,FarmCPU").split(",") if m.strip()]
    csv_dir = args.csv_dir or "."
    snp_sets = {}
    for m in methods:
        path = os.path.join(csv_dir, f"{trait}.{m}.csv")
        label = f"{label_prefix}{m}.csv"
        if not have(path):
            rep.add(f"{label}.exists", "hard", False, f"找不到 {path}")
            continue
        header, rows = read_csv_rows(path)
        if header is None:
            rep.add(f"{label}.parse", "hard", False, f"{path} 无法解析")
            continue
        files = check_artifact_freshness(rep, [path])
        rep.extras.setdefault("association_files", []).extend(files)
        rep.add(f"{label}.rows", "hard", len(rows) > 0,
                f"{len(rows)} 个位点" if rows else "**0 个位点**")
        idx, how = find_p_column(header, trait, m)
        if idx is None:
            rep.add(f"{label}.pcol", "hard", False, how)
            continue
        rep.extras.setdefault("association_models", []).append(
            {"path": files[0][0], "trait": trait, "label": m, "p_column": header[idx]})
        rep.add(f"{label}.pcol", "hard", True, f"P 值列 = 第 {idx + 1} 列（{how}）")
        if idx != len(header) - 1:
            rep.add(f"{label}.pcol.last", "warn", False,
                    f"P 值列不是最后一列（第 {idx + 1}/{len(header)} 列）—— "
                    f"下游按列名取用没问题，但按位置的旧脚本会取错")
        vals = [as_pvalue(r[idx]) for r in rows if len(r) > idx]
        valid = [v for v in vals if v is not None]
        frac = len(valid) / len(rows) if rows else 0
        rep.add(f"{label}.p_valid", "hard", frac >= 0.9,
                f"{len(valid)}/{len(rows)} 个 P 值可解析（{frac:.1%}）" if frac >= 0.9 else
                f"**只有 {len(valid)}/{len(rows)}（{frac:.1%}）个 P 值可解析** —— "
                f"模型没跑完或结果被写坏")
        if valid and len(set(valid)) == 1:
            rep.add(f"{label}.p_constant", "hard", False,
                    f"**P 值全等于 {valid[0]}** —— 关联没有实际进行")
        snp_sets[m] = {r[0] for r in rows if r}

    if len(snp_sets) >= 2:
        first = next(iter(snp_sets))
        same = all(snp_sets[k] == snp_sets[first] for k in snp_sets)
        rep.add(f"{label_prefix}methods.snp_set", "hard", same,
                f"{len(snp_sets)} 种方法的位点集合一致（{len(snp_sets[first])} 个）" if same else
                "**不同方法的位点集合不一致** —— 同一个性状应当用同一份基因型，"
                "集合不同说明某一方法用了别的输入或结果写坏了")

    if args.map and have(args.map):
        mlines = [ln for ln in (_read_lines(args.map) or []) if ln.strip()]
        # rMVP 的 `.geno.map` 带表头（SNP CHROM POS ...）；PLINK `.bim` 不带。
        # 按"首列是不是数字"判表头，而不是按行数差 1 去猜。
        if mlines and not mlines[0].split()[0].isdigit():
            mlines = mlines[1:]
        n_map = len(mlines)
        for m, snps in snp_sets.items():
            if len(snps) > n_map:
                rep.add(f"{m}.vs_map", "hard", False,
                        f"{m} 有 {len(snps)} 个位点，多于 map 的 {n_map} 个")
            elif len(snps) < n_map:
                rep.add(f"{m}.vs_map", "warn", False,
                        f"{m} 有 {len(snps)}/{n_map} 个位点 —— 有缺失位点被跳过")


# --------------------------------------------------------------------------- #
# Stage S4：可视化 + 显著位点清单
# --------------------------------------------------------------------------- #

def significance_sources(args, *, required=False):
    config = Path(args.run_dir) / "run.params.json"
    params = read_object(config) if config.exists() else {}
    key = plan_key(args.run_dir, params)
    plan = params.get("analysis_plan")
    sources = params.get("significance_sources")
    if sources is None:
        if required or key:
            raise ValueError("run.params.json 缺少 significance_sources，请列出全部已完成模型")
        return None
    if not isinstance(sources, list) or not sources:
        raise ValueError("significance_sources 必须是非空模型列表")
    root = Path(args.run_dir)
    expected = set()
    identities = {}
    for stage_name in ("02_gemma", "03_mvp"):
        done = root / ".done" / (stage_name + ".done")
        if not done.exists():
            continue
        report = read_object(root / ".verify" / (stage_name + ".json"))
        if (report.get("stage") != stage_name or report.get("pass") is not True
                or report.get("hard_failures") or report.get("incomplete_checks")
                or (root / ".failed" / (stage_name + ".failed")).exists()):
            raise ValueError(f"{stage_name} 未通过校验")
        inputs = genotype_inputs(argparse.Namespace(**{**vars(args), "stage": stage_name}), params)
        if any(report.get(key) != value for key, value in inputs.items()):
            raise ValueError(f"{stage_name} 与当前质控产物不一致，请重新计算")
        if key or report.get("analysis_design"):
            _recheck_design(root, params, report, stage_name)
        files = report.get("association_files") or []
        if not files:
            raise ValueError(f"{stage_name} 缺少结果来源清单，请用新校验器复核")
        identities.update({item["path"]: item for item in report.get("association_models", [])})
        for info in files:
            if file_id(info[0]) != info:
                raise ValueError(f"{stage_name} 结果文件已变化，请重新校验")
            expected.add(info[0])
    declared = [file_id(spec["path"])[0] for spec in sources]
    for spec, path in zip(sources, declared):
        identity = identities.get(path)
        if identity and ((identity["trait"] and identity["trait"] != spec.get("trait"))
                         or identity["label"] != spec.get("label")
                         or (identity["p_column"] != spec.get("p_column", identity["p_column"]))):
            raise ValueError(f"模型清单的性状、方法或 P 列与校验报告不符 {path}")
    if len(declared) != len(set(declared)):
        raise ValueError("significance_sources 重复使用了同一个结果文件")
    if (key or expected or (required and not args.summarize_results)) and expected != set(declared):
        raise ValueError("significance_sources 与本轮已通过的模型结果不一致")
    if key:
        for trait in {spec["trait"] for spec in sources}:
            if {spec["label"] for spec in sources if spec["trait"] == trait} != set(plan["models"]):
                raise ValueError(f"{trait} 的已完成模型与预定方案不一致")
        for spec in sources:
            if spec.get("threshold", "bonferroni") != plan.get("threshold", "bonferroni"):
                raise ValueError("汇总显著性阈值不符合预定方案")
    return sources


def build_significance(args, rep, *, required=False):
    try:
        sources = significance_sources(args, required=required)
        if not sources:
            return
        params = _load_params(args.run_dir)
        if "analysis_plan" in params:
            recorded = {}
            for stage_name in _ASSOC_FORMATS:
                root = Path(args.run_dir)
                if (root / ".done" / (stage_name + ".done")).is_file():
                    recorded[stage_name] = read_object(root / ".verify" / (stage_name + ".json"))["analysis_design"]
            rep.extras["analysis_plan"] = params["analysis_plan"]
            rep.extras["analysis_designs"] = recorded
            _comparison(rep, next(iter(recorded.values())))
        models, rows = summarize_models(sources, file_id)
        path = Path(args.run_dir) / "out" / "significant_snps.tsv"
        write_tsv(path, ("trait", "snp", "chrom", "pos", "model_count", "significant_p_by_model"), rows)
        counts = {m["trait"]: 0 for m in models}
        for row in rows:
            counts[row[0]] += 1
        rep.extras["significance"] = {"models": models, "union_by_trait": counts, "specifications": sources,
                                       "tsv": file_id(path)}
        rep.add("sig.union", "hard", True, f"{len(models)} 个模型，按性状去重 {counts}")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        rep.incomplete("sig.union", str(exc))


@stage("04_visualize")
def verify_visualization(args, rep):
    """S4：图是真图；显著位点清单必须能由上游结果**重算出来**。"""
    images_dir = args.images_dir or os.path.join(args.run_dir, "out")
    _check_images(rep, images_dir, "plots")

    root = Path(args.run_dir)
    registered = any((root / ".done" / (stage + ".done")).exists() for stage in ("02_gemma", "03_mvp"))
    build_significance(args, rep, required=registered or bool(rep.extras.get("qc_files")))
    if rep.blocked:
        return

    # 显著位点清单 × 上游结果：这是本阶段最容易"看起来做完了"的地方
    sig_file, source = args.sig_file, args.source
    if rep.extras.get("significance") and not sig_file:
        pass
    elif not (sig_file and source):
        rep.add("sig.source", "warn", False,
                "未同时提供 --sig-file 与 --source，**未核对**显著位点清单是否与上游结果一致")
    elif not Path(sig_file).is_file():
        rep.add("sig.exists", "hard", False, f"显著位点清单不存在或为空：{sig_file}")
    else:
        pairs, err = read_source_pvalues(source)
        if err:
            rep.add("sig.source", "hard", False, err)
        else:
            thresh = float(args.sig_thresh) if args.sig_thresh not in (None, "") else None
            if not thresh or thresh <= 0:
                thresh = 0.05 / max(len(pairs), 1)      # 文档约定：0.05/n
            expect = {snp for snp, p in pairs.items() if p < thresh}
            got = {ln.strip().strip('"') for ln in (_read_lines(sig_file) or []) if ln.strip()}
            rep.add("sig.threshold", "warn", True,
                    f"重算阈值 {thresh:.3g}（= 0.05/{len(pairs)}，或 --sig-thresh 显式给出）")
            rep.add("sig.matches", "hard", got == expect,
                    f"清单 {len(got)} 个 == 按阈值重算的 {len(expect)} 个" if got == expect else
                    f"**显著位点清单与上游结果对不上**：清单 {len(got)} 个、重算 {len(expect)} 个；"
                    f"多出 {len(got - expect)} 个（前 3：{sorted(got - expect)[:3]}），"
                    f"少了 {len(expect - got)} 个（前 3：{sorted(expect - got)[:3]}）")
            rep.extras.update({"n_sig": len(got), "sig_threshold": thresh})

    # 区域基因型（S4 的副产品）
    if args.region and args.bfile:
        n_reg = count_region_variants(args.bfile, args.region)
        rep.add("region.size", "hard", bool(n_reg),
                f"区域 {args.region} 内有 {n_reg} 个位点" if n_reg else
                f"**区域 {args.region} 内 0 个位点** —— 染色体编号或区间写错了？")
        if args.region_gt and n_reg:
            if not have(args.region_gt):
                rep.add("region.genotype", "hard", False,
                        f"声明了区域基因型文件但不存在：{args.region_gt}")
            else:
                n = len([ln for ln in (_read_lines(args.region_gt) or []) if ln.strip()])
                rep.add("region.genotype.rows", "hard", n == n_reg,
                        f"{n} 行 == 区域 {n_reg} 个位点" if n == n_reg else
                        f"**{n} 行 ≠ 区域 {n_reg} 个位点** —— 提取区间与结果不一致")


# --------------------------------------------------------------------------- #
# Stage S5：LD block
# --------------------------------------------------------------------------- #

@stage("06_functional_annotation")
def verify_annotation(args, rep):
    from locus_evidence import pipeline_inputs, verify
    from biological_review import post_annotation
    root = Path(args.run_dir)
    params = read_object(root / "run.params.json")
    out = root / "out" / "annotation"
    try:
        path, cfg, extra = pipeline_inputs(root, params)
        upstream = read_object(extra[0])["significance"]
        if significance_sources(args, required=True) != upstream["specifications"]:
            raise ValueError("S4 模型或阈值与当前方案不同")
        result = verify(path, cfg, extra, out)
        rep.extras["annotation_files"] = result["inputs"] + [
            file_id(out / name) for name in ("evidence.json", "responses.json", "candidates.tsv", "report.md")]
        rep.extras["annotation_files"].extend(
            post_annotation(result, path, out, params.get("review", {}), root, check=True))
        rep.add("locus.review", "hard", True, "逐条解释、个体与富集证据已重建")
        missing = len(result["gaps"]) + sum(len(s["gaps"]) for s in result["sites"])
        rep.add("locus.evidence", "hard", True, f"{len(result['sites'])} 个性状位点已逐项重建")
        rep.add("locus.coverage", "warn", not missing, f"证据缺口 {missing} 项，见 report.md")
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
        rep.incomplete("locus.evidence", str(exc))


@stage("05_ld_block")
def verify_ld_block(args, rep):
    """S5：LDBlockShow 真的出了图、位点表非空、区域不过小（工具会除零）。"""
    prefix = args.out_prefix
    if not prefix:
        rep.add("out_prefix", "hard", False, "未提供 --out-prefix")
        return

    # 区域位点数下限 10：LDBlockShow 在过小区间上会 division by zero（错误预防 #10）
    if args.region and args.bfile:
        n_reg = count_region_variants(args.bfile, args.region)
        rep.add("region.size", "hard", n_reg is None or n_reg >= 10,
                f"区域 {args.region} 内 {n_reg} 个位点" if n_reg is not None and n_reg >= 10
                else f"**区域 {args.region} 内只有 {n_reg} 个位点（<10）** —— "
                     f"LDBlockShow 会在过小区间上除零失败")

    svg = prefix + ".svg"
    if not have(svg):
        rep.add("svg.exists", "hard", False, f"找不到 {svg} —— LD 图没有产出")
    else:
        text = open(svg, encoding="utf-8", errors="replace").read()
        rep.add("svg.content", "hard", "<svg" in text,
                f"{os.path.getsize(svg)} 字节，含 <svg" if "<svg" in text else
                "**文件里没有 <svg** —— 不是有效的 SVG（可能是错误信息）")
        if os.path.getsize(svg) < 1024:
            rep.add("svg.size", "warn", False,
                    f"SVG 只有 {os.path.getsize(svg)} 字节，可能是空图")

    png = prefix + ".png"
    if have(png):
        rep.add("png.magic", "hard", image_kind(png) == "png",
                "PNG 文件头合法" if image_kind(png) == "png" else "**PNG 文件头不合法**")
    else:
        rep.add("png", "warn", False, "没有 .png（只要 .svg 可用，不算失败）")

    sites, err = _gzip_lines(prefix + ".site.gz")
    if err:
        rep.add("site.gz", "hard", False, err)
    else:
        rep.add("site.gz.rows", "hard", len(sites) > 0,
                f"{len(sites)} 个位点参与作 LD" if sites else "**位点表为空**")

    blocks, err = _gzip_lines(prefix + ".blocks.gz")
    if err:
        rep.add("blocks.gz", "hard", False, err)
    else:
        body = [ln for ln in blocks if ln.strip() and not ln.upper().lstrip().startswith("CHR")]
        rep.add("blocks.count", "warn", len(body) > 0,
                f"{len(body)} 个 LD block" if body else
                "0 个 LD block —— 可能真实（该区域无强连锁），但值得看一眼")

    try:
        peak = None
        region = parse_region(args.region) if args.region else None
        if args.top_site and args.source:
            p_column = next((spec.get("p_column") for spec in _load_params(args.run_dir).get("significance_sources", [])
                             if Path(spec["path"]).resolve() == Path(args.source).resolve()), None)
            with association_rows(args.source, p_column) as (records, _):
                matches = [(chrom, pos) for snp, chrom, pos, p in records
                           if snp == args.top_site and p is not None]
            if len(matches) != 1:
                raise ValueError(f"上游结果无法唯一定位峰顶位点 {args.top_site}")
            chrom, peak = matches[0]
            if region and chrom and chrom != region[0].upper().removeprefix("CHR"):
                raise ValueError(f"峰顶染色体 {chrom} 与窗口 {args.region} 不一致")
            rep.add("top_site.found", "hard", True, f"上游结果已定位 {args.top_site}")
        if not args.gff:
            rep.add("genes.annotated", "warn", False, "未提供原始 GFF，未评估候选基因")
            rep.extras["annotation_status"] = "not_requested"
        elif not region:
            raise ValueError("基因注释需要有效的 --region")
        else:
            if peak is None and args.top_site:
                chrom, sep, value = args.top_site.rpartition(":")
                if not sep or chrom.upper().removeprefix("CHR") != region[0].upper().removeprefix("CHR"):
                    raise ValueError("峰顶需要源结果中的位置列或 chr:pos 格式")
                peak = int(value)
            sources = [file_id(p) for p in (args.gff, args.assembly_report, args.source) if p]
            genes = candidate_genes(args.gff, region, peak, args.assembly_report)
            if sources != [file_id(p) for p in (args.gff, args.assembly_report, args.source) if p]:
                raise ValueError("注释期间 GFF、assembly report 或关联结果已变化")
            path = prefix + ".genes.tsv"
            write_tsv(path, ("chrom", "start", "end", "strand", "gene_id", "gene", "contains_peak"), genes)
            rep.extras["candidate_genes"] = {"window": args.region, "count": len(genes),
                                              "config": {key: str(Path(getattr(args, key)).resolve())
                                                         for key in ("gff", "assembly_report", "source")
                                                         if getattr(args, key)},
                                              "at_peak": [g[5] for g in genes if g[-1]],
                                              "sources": sources, "tsv": file_id(path)}
            rep.add("genes.annotated", "hard", True, f"窗口相交 {len(genes)} 个基因")
    except (OSError, ValueError) as exc:
        rep.incomplete("genes.annotated", str(exc))


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #

_ASSOC_FORMATS = {"02_gemma": "gemma", "03_mvp": "mvp"}


def _requires_heritability(run_dir, params):
    if "heritability" in params:
        return True
    run_dir = Path(run_dir)
    # An independently invoked S1.5 also applies its decision to this run.
    return any((run_dir / folder / f"{HERITABILITY_STAGE}.{ext}").is_file()
               for folder, ext in (("scripts", "sh"), (".pid", "pid"),
                                   (".done", "done"), (".failed", "failed")))


def _association_preflight(args, params):
    genotype_inputs(args, params)
    if not _requires_heritability(args.run_dir, params):
        return args.pheno, None
    summary = checked_summary(args.run_dir, args.bfile)
    fmt = _ASSOC_FORMATS[args.stage]
    path = association_input(args.run_dir, fmt, summary, args.trait)
    return str(path), summary


def _comparison(rep, evidence):
    differences = evidence["differences"]
    label = {"independent": "独立分析", "partial": "仅部分对照，不能称为论文复现成功",
             "design_matched": "已核对的设计项一致，不代表结果已复现"}[evidence["status"]]
    rep.add("analysis.comparison", "warn", not differences,
            f"{label}，{evidence['role']}，有效样本 {evidence['n_effective']}；" + "；".join(differences))


def _check_design(args, params, summary, rep):
    evidence = design(args, params, summary)
    if not evidence:
        return
    receipt = Path(args.design_file).with_suffix(".json")
    rep.extras["analysis_design"] = evidence
    rep.extras["design_files"] = [file_id(args.design_file), file_id(receipt)]
    rep.add("analysis.plan", "hard", True, f"已核对模型 {evidence['models']}、PC 数 {evidence['pcs']} 和固定效应 {evidence['covariates']}")
    _comparison(rep, evidence)


def _recheck_design(root, params, report, stage_name):
    evidence = report.get("analysis_design")
    if not evidence or report.get("plan_key") != plan_key(root, params):
        raise ValueError("关联报告未绑定本轮分析方案")
    files = report.get("design_files", [])
    if len(files) != 2 or any(file_id(info[0]) != info for info in files):
        raise ValueError("关联设计矩阵或开工记录已改变，请重跑关联")
    traits = list(evidence["n_effective"])
    args = argparse.Namespace(run_dir=root, stage=stage_name, methods=",".join(evidence["models"]),
                              trait=traits[0] if len(traits) == 1 else "", design_file=files[0][0])
    if design(args, params, checked_summary(root)) != evidence:
        raise ValueError("当前输入与关联阶段的分析方案不一致")


def _preflight_issue(args, name, error):
    report = GwasReport(args.stage, args.run_dir)
    report.incomplete(name, str(error))
    report.notify_learning()


def _load_params(run_dir):
    path = os.path.join(run_dir, "run.params.json")
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:                                        # noqa: BLE001
        return {}


def _fill(args, params):
    """CLI 优先，其次 run.params.json；返回 args（原地补值）。"""
    for key in _PARAM_KEYS:
        if key in ("filter", "keep", "remove"):
            continue
        if (key == "trait" and args.stage == "03_mvp" and args.trait is not None
                and _requires_heritability(args.run_dir, params)):
            # An explicit empty --trait requests all eligible traits in the template.
            continue
        if not getattr(args, key, ""):
            setattr(args, key, params.get(key, ""))
    if not getattr(args, "filter", ""):
        args.filter = params.get("filter", "")
    if not getattr(args, "keep", ""):
        args.keep = params.get("keep", "")
    if not getattr(args, "remove", ""):
        args.remove = params.get("remove", "")
    return args


def _effective_filter(args):
    """合并过滤阈值：CLI 的 `--maf/--geno/--hwe` 优先于 run.params.json 的 `filter`。

    ⚠️ 早期实现把合并结果写回 `args.filter`，于是 `verify_qc_filter` 里再解析一次时
    只剩 params 那一份 —— **CLI 传的阈值被静默丢掉**（实测：`--maf 0.01` 传了却报
    "未声明 --maf 阈值，未核对"）。这类"参数传了没生效"正是本门禁要防的形态，
    不能让它出现在门禁自己身上。故合并逻辑只在这里做一次。
    """
    flt, err = parse_filter(getattr(args, "filter", ""))
    if err:
        return None, err
    out = dict(flt)
    for name in ("geno", "maf", "hwe"):
        raw = getattr(args, name, None)
        if raw in (None, ""):
            continue
        try:
            out[name] = float(raw)
        except (TypeError, ValueError):
            return None, f"--{name} 不是数字：{raw!r}"
    return out, None


def main():
    ap = argparse.ArgumentParser(description="GWAS 管线阶段结果校验器（写 .done 前的门禁）")
    ap.add_argument("--stage", required=True,
                    help="阶段名（= 脚本名去掉 .sh），如 00_format_convert / 00.5_qc_filter")
    ap.add_argument("--run-dir", required=True, help="RUN_DIR（含 .verify/）")
    ap.add_argument("--design-file", default="", help="关联模型实际使用的 out/analysis/<stage>.tsv")
    ap.add_argument("--prefix", default="", help="本阶段输出前缀（S0/S0.5 的 .bed 等）")
    ap.add_argument("--vcf", default="", help="S0 的输入 VCF（用于样本/位点对账）")
    ap.add_argument("--input-bfile", default="",
                    help="S0.5 的输入 PLINK 前缀（S0 的产物）")
    ap.add_argument("--qc-prefix", default="",
                    help="过滤后 QC 报告前缀（默认 <prefix>.qc，产出 .frq/.lmiss/.hwe）")
    ap.add_argument("--geno", default=None, help="声明的 -geno 阈值（缺失率上限）")
    ap.add_argument("--maf", default=None, help="声明的 -maf 阈值（MAF 下限）")
    ap.add_argument("--hwe", default=None, help="声明的 -hwe 阈值（HWE P 下限）")
    ap.add_argument("--min-snps", default=None,
                    help="位点数下限（正整数判 hard；0 = 显式不做）")
    ap.add_argument("--min-samples", default=None,
                    help="样本数下限（正整数判 hard；0 = 显式不做）")
    # ── S1–S5（Phase 2/3）：路径/名字全部可省略，缺省回落到 run.params.json ──
    ap.add_argument("--bfile", default="", help="输入 PLINK 前缀（S1/S2/S4/S5 的上游 bfile）")
    ap.add_argument("--grm-prefix", default="", help="S1 的 GRM 前缀（.grm.id/.grm.gz）")
    ap.add_argument("--pca-prefix", default="", help="S1 的 PCA 前缀（.eigenvec/.eigenval）")
    ap.add_argument("--assoc", default="", help="S2 的 GEMMA 结果 assoc.txt")
    ap.add_argument("--kinship", default="", help="S2 的 GEMMA 亲缘矩阵 / S1 的对称矩阵")
    ap.add_argument("--pheno", default="", help="表型文件（保留给后续判据）")
    ap.add_argument("--trait", default=None, help="S2/S3/S4 的性状名（S3 可显式留空分析全部获准性状）")
    ap.add_argument("--methods", default="", help="S3 的方法列表，逗号分隔（默认 GLM,MLM,FarmCPU）")
    ap.add_argument("--csv-dir", default="", help="S3 的 CSV 目录（默认当前目录）")
    ap.add_argument("--map", default="", help="S3/S4 的位点表（rMVP 的 .geno.map / PLINK .bim 前缀）")
    ap.add_argument("--source", default="", help="S4/S5 的上游关联结果（assoc.txt 或 rMVP CSV）")
    ap.add_argument("--sig-file", default="", help="S4 的显著位点清单")
    ap.add_argument("--sig-thresh", default=None,
                    help="S4 的显著阈值；省略时按文档约定 0.05/n 重算")
    ap.add_argument("--images-dir", default="", help="S4/S1 的图片目录（默认 {RUN_DIR}/out）")
    ap.add_argument("--region", default="", help="区域，chr:start-end（S4/S5）")
    ap.add_argument("--region-gt", default="", help="S4 的区域基因型文件")
    ap.add_argument("--out-prefix", default="", help="S5 的输出前缀（.svg/.site.gz/.blocks.gz）")
    ap.add_argument("--top-site", default="", help="S5 的峰顶位点（须在上游结果中）")
    ap.add_argument("--keep-file", default="",
                    help="S0.5：S0.2 对齐产出的 keep.txt（FID IID）—— 有它时以它为分析集基准")
    ap.add_argument("--pre-qc-prefix", default="", help="过滤前 HWE/缺失率/杂合度报告前缀")
    ap.add_argument("--relatedness", default="", help="S1 的 PLINK .genome 报告")
    ap.add_argument("--gff", default="", help="与参考组装一致的原始 GFF3")
    ap.add_argument("--assembly-report", default="", help="NCBI assembly report，用于染色体别名")
    modes = ap.add_mutually_exclusive_group()
    modes.add_argument("--analysis-input-status", action="store_true", help="开工前核对 QC/PCA/亲缘产物")
    modes.add_argument("--analysis-plan-status", action="store_true", help="只读预览 S2/S3 实际分析设计与论文差异")
    modes.add_argument("--summarize-results", action="store_true", help="独立汇总全部声明的关联结果")
    modes.add_argument("--conversion-status", action="store_true",
                       help="开工或恢复时核对 S0 分型质量报告和输入")
    modes.add_argument("--resume-genotypes", action="store_true",
                       help="恢复时确认当前报告仍对应本轮分型和质控文件")
    modes.add_argument("--association-input", action="store_true",
                       help="S2/S3 开工前核遗传力门禁并输出可用的表型路径")
    modes.add_argument("--heritability-status", action="store_true",
                       help="恢复流程时核对 S1.5 并输出本轮性状判定")
    ap.add_argument("--json", action="store_true", help="以 JSON 输出到 stdout")
    ap.add_argument("--quiet", action="store_true", help="只在失败时输出")
    args = ap.parse_args()

    if args.summarize_results:
        rep = GwasReport(args.stage, args.run_dir)
        build_significance(args, rep, required=True)
        rep.notify_learning()
        print(json.dumps(rep.as_dict(), ensure_ascii=False))
        return int(rep.blocked)

    if args.conversion_status or args.resume_genotypes or args.analysis_input_status:
        try:
            params = read_object(Path(args.run_dir) / "run.params.json")
            if args.analysis_input_status:
                _fill(args, params)
                genotype_inputs(args, params)
            elif args.resume_genotypes:
                _fill(args, params)
                genotype_inputs(args, params, resume=True)
                report = read_object(Path(args.run_dir) / ".verify" / (args.stage + ".json"))
                for info in stage_evidence_files(report):
                    if file_id(info[0]) != info:
                        raise ValueError("阶段产物或证据已变化，请重新校验")
                if args.stage == "04_visualize" and report.get("significance"):
                    current = significance_sources(args, required=True)
                    if current != report["significance"].get("specifications"):
                        raise ValueError("汇总模型或显著阈值已变化，请重新汇总")
                if args.stage == "05_ld_block" and report.get("candidate_genes"):
                    genes = report["candidate_genes"]
                    for key in ("gff", "assembly_report", "source"):
                        value = getattr(args, key, "")
                        if value and file_id(value)[0] != genes.get("config", {}).get(key):
                            raise ValueError("基因注释来源已变化，请重新计算")
            elif not require_conversion(args.run_dir, params, args.input_bfile):
                print("外部 PLINK 输入，不含原始 DP/GQ，无法核实测序深度", file=sys.stderr)
            return 0
        except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
            _preflight_issue(args, "conversion.gate", exc)
            print(f"分型质量复核未通过，{exc}", file=sys.stderr)
            return 1

    if args.association_input or args.analysis_plan_status or args.heritability_status:
        try:
            if args.heritability_status:
                genotype_inputs(args, read_object(Path(args.run_dir) / "run.params.json"))
                summary = checked_summary(args.run_dir)
                allowed = eligible_traits(summary)
                print(json.dumps({"threshold": summary["options"]["threshold"],
                                  "eligible_traits": allowed, "skip_gwas": not allowed,
                                  "traits": summary["traits"]}, ensure_ascii=False))
            else:
                if args.stage not in _ASSOC_FORMATS:
                    raise ValueError("--association-input 只适用于 02_gemma 和 03_mvp")
                params = read_object(Path(args.run_dir) / "run.params.json")
                _fill(args, params)
                path, summary = _association_preflight(args, params)
                if args.analysis_plan_status:
                    evidence = design(args, params, summary, preview=True)
                    print(json.dumps(evidence, ensure_ascii=False))
                    return 0
                evidence = design(args, params, summary, prepare=True)
                if evidence and evidence["differences"]:
                    print("仅部分对照：" + "；".join(evidence["differences"]), file=sys.stderr)
                print(path)
        except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
            if not args.analysis_plan_status:
                _preflight_issue(args, "analysis.plan" if args.association_input else "heritability.gate", exc)
            print(f"GWAS 前置校验：{exc}", file=sys.stderr)
            return 1
        return 0

    params = _load_params(args.run_dir)
    _fill(args, params)
    # ⚠️ 阈值合并（CLI > run.params.json 的 `filter`）只在 _effective_filter 里做一次。
    #    这里**不要**把 args.filter 改写成解析后的 dict —— 那会让 CLI 的
    #    --maf/--geno/--hwe 被静默丢掉（实测踩到过，见 _effective_filter 的说明）。

    rep = GwasReport(args.stage, args.run_dir)

    config_path = Path(args.run_dir) / "run.params.json"
    try:
        key = plan_key(args.run_dir, params)
        if key:
            rep.extras["plan_key"] = key
    except (OSError, ValueError, TypeError, KeyError) as exc:
        rep.incomplete("analysis.plan", str(exc))
    if config_path.exists() and not params:
        try:
            read_object(config_path)
        except (OSError, ValueError) as exc:
            rep.incomplete("params.readable", str(exc))
    fn = _STAGES.get(args.stage)
    if fn is None:
        rep.add("stage_known", "hard", False,
                f"未知阶段 {args.stage!r}；已注册: {sorted(_STAGES)}")
    else:
        try:
            if args.stage != "00_format_convert":
                try:
                    inputs = genotype_inputs(args, params)
                    rep.extras.update(inputs)
                    verified = bool(inputs)
                    if verified or args.stage == "00.5_qc_filter":
                        rep.add("conversion.gate", "hard" if verified else "warn", verified,
                                "S0 逐分型质控和文件身份已核对" if verified else
                                "外部 PLINK 输入，无法从 BED 判断测序深度及原始 DP/GQ")
                except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
                    rep.incomplete("conversion.gate", str(exc))
            if args.stage in _ASSOC_FORMATS and not rep.blocked:
                summary = None
                try:
                    path, summary = _association_preflight(args, params)
                    if summary and (not args.pheno or Path(args.pheno).resolve() != Path(path)):
                        raise ValueError("关联阶段必须使用遗传力门禁返回的表型文件")
                    if summary:
                        args.association_traits = [args.trait] if args.trait else eligible_traits(summary)
                        rep.add("heritability.gate", "hard", True, f"允许关联：{args.association_traits}")
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    rep.add("heritability.gate", "hard", False, str(exc))
                if not rep.blocked:
                    try:
                        _check_design(args, params, summary, rep)
                    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
                        rep.incomplete("analysis.plan", str(exc))
            if args.stage == "05_ld_block" and "analysis_plan" in params:
                sources = significance_sources(args, required=True)
                if not args.source or file_id(args.source)[0] not in {file_id(spec["path"])[0] for spec in sources}:
                    rep.incomplete("analysis.plan", "LD 来源不是本轮方案中的关联结果")
            if not rep.blocked:
                fn(args, rep)
                if rep.extras.get("design_files") and not rep.blocked:
                    baseline = max(info[4] for info in rep.extras["design_files"])
                    if any(info[4] < baseline for info in rep.extras["association_files"]):
                        rep.incomplete("analysis.plan", "关联结果早于本次模型输入，不能复用旧结果")
                if args.stage == "00.5_qc_filter" and not rep.blocked and "analysis_plan" in params:
                    plan_key(args.run_dir, params, bind=True)
                if args.stage == "00.5_qc_filter" and not rep.blocked and rep.extras.get("qc_diagnostics"):
                    files = _qc_ids(args.prefix)
                    baseline = max(f[4] for f in rep.extras["qc_selection_files"])
                    if min(f[4] for f in files) < baseline:
                        rep.incomplete("conversion.gate", "质控产物早于本轮基因型或样本名单，须重新执行过滤")
                    rep.extras["qc_files"] = files
        except Exception as e:                                # noqa: BLE001
            # 校验器自己出错 → 判失败而不是假装通过（与 WGS 门禁同一条 fail-closed）
            rep.incomplete("verifier_internal",
                    f"校验器内部异常（该阶段结果**未经校验**，不放行）: {e!r}")

    # 报告落盘：它是编排层硬门禁的输入（存在 / stage 匹配 / pass=true / checks 非空），
    # 写不进去就必须判失败，否则下游会把"没有报告"当成"没跑过"，用户被迫重跑整个阶段。
    vdir = os.path.join(args.run_dir, ".verify")
    try:
        os.makedirs(vdir, exist_ok=True)
        with open(os.path.join(vdir, f"{args.stage}.json"), "w",
                  encoding="utf-8") as f:
            json.dump(rep.as_dict(), f, ensure_ascii=False, indent=2)
    except Exception as e:                                    # noqa: BLE001
        rep.add("report_persisted", "hard", False,
                f"校验报告无法写入 {vdir}: {e} —— 编排层硬门禁依赖它（检查写权限）")

    rep.notify_learning()
    if args.json:
        print(json.dumps(rep.as_dict(), ensure_ascii=False, indent=2))
    elif not (args.quiet and not rep.blocked):
        print(rep.render())

    return 1 if rep.blocked else 0


if __name__ == "__main__":
    sys.exit(main())
