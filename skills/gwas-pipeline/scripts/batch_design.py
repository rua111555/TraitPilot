"""Typed inputs, exact sample joins and fixed designs for manifest-driven GWAS."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import numpy as np
import pandas as pd

SKILLS = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SKILLS / "_shared"))
from heritability_gate import sha256, read_object as read_object

MISSING = {"", ".", "NA", "nan", "NaN"}
STEPS = ("prepare", "heritability", "associate", "annotate", "compare", "report")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def keys(d, allowed):
    require(isinstance(d, dict), "清单项应为对象")
    require(not (set(d) - set(allowed.split())), "未知字段 " + str(sorted(set(d) - set(allowed.split()))))


def bounded(v, low, high, name):
    require(type(v) is int and low <= v <= high, f"{name} 须为 {low}–{high} 之间的整数")
    return v


def fraction(v, name, positive=False):
    require(type(v) in (float, int) and 0 <= v <= 1 and (not positive or v > 0), name + " 取值不合法")
    return v


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def run(args, logfile, threads=1):
    logfile.parent.mkdir(parents=True, exist_ok=True)
    with logfile.open("w") as f:
        print(json.dumps(list(map(str, args))), file=f, flush=True)
        env = dict(
            os.environ,
            OPENBLAS_NUM_THREADS=str(threads),
            OMP_NUM_THREADS=str(threads),
            MKL_NUM_THREADS=str(threads),
            LC_ALL="C",
            PYTHONUTF8="1",
        )
        code = subprocess.run(
            list(map(str, args)), cwd=logfile.parent, env=env, stdout=f, stderr=subprocess.STDOUT
        ).returncode
    require(code == 0, f"{logfile.name} 失败，退出码 {code}。" + logfile.read_text(errors="replace")[-600:])


def read_table(path, header=True):
    """Whitespace-delimited PLINK-like files. Retain leading zeros in IDs."""
    with path.open(encoding="utf-8-sig") as f:
        first = f.readline().split()
    require(first and (not header or len(set(first)) == len(first)), f"空文件或表头重复 {path.name}")
    df = pd.read_csv(
        path,
        sep=r"\s+",
        header=0 if header else None,
        dtype=str,
        keep_default_na=False,
        encoding="utf-8-sig",
        quoting=3,
    )
    require(
        not df.empty
        and len(df.columns) == len(first)
        and not df.isna().any().any()
        and isinstance(df.index, pd.RangeIndex),
        f"{path.name} 表格为空或列数不符",
    )
    return df


def samples(df):
    require(
        len(df.columns) > 1 and (list(df.columns[:2]) in (["FID", "IID"], ["#FID", "IID"], [0, 1])),
        "需要前两列为 FID IID，或明确声明无表头",
    )
    df = df.set_index(list(df.columns[:2]))
    df.index.names = ["FID", "IID"]
    require(df.index.is_unique, "发现重复 FID/IID，禁止模糊合并")
    return df


def path_for(prefix, ext):
    return Path(str(prefix) + "." + ext)


class Plan:
    def __init__(self, path, digest, roots):
        self.path = Path(path).resolve(strict=True)
        self.roots = [Path(p).resolve() for p in roots]
        self.check(self.path)
        raw = self.path.read_bytes()
        require(hashlib.sha256(raw).hexdigest() == digest, "授权后清单已改变，请重新提交")
        self.digest = digest

        def unique(pairs):
            require(len(dict(pairs)) == len(pairs), "JSON 字段重复")
            return dict(pairs)

        self.cfg = c = json.loads(raw, object_pairs_hook=unique)
        keys(
            c,
            "species assembly autosomes bfile grm traits qc threads shards pcs annotation h2_threshold "
            "significance sensitivity allow_missing missing sha256 review",
        )
        self.root = self.path.with_suffix(".run")
        self.check(self.root)
        require(not self.root.is_symlink(), "运行目录不可为符号链接")
        require(
            re.fullmatch(r"[a-z][a-z0-9_]+", c["species"]) and re.fullmatch(r"[\w.-]+", c["assembly"]),
            "物种或组装格式不合法",
        )
        self.autosomes = bounded(c["autosomes"], 1, 95, "autosomes")
        self.threads = bounded(c.get("threads", 2), 1, 64, "threads")
        self.shards = bounded(c.get("shards", 1), 1, 64, "shards")
        self.pcs = bounded(c.get("pcs", 0), 0, 50, "pcs")
        self.h2 = fraction(c.get("h2_threshold", 0.1), "h2_threshold")
        self.traits = c["traits"]
        require(isinstance(self.traits, dict) and self.traits, "清单需登记至少一个性状")
        self.sensitivity = c.get("sensitivity")
        require(self.sensitivity in (None, "omit_quantitative"), "未知的敏感性设计")
        require(type(c.get("allow_missing", False)) is bool, "allow_missing 仅接受布尔值")
        self.missing = c.get("missing", [])
        require(
            isinstance(self.missing, list) and all(isinstance(x, str) for x in self.missing),
            "missing 应为字符串数组",
        )
        self.qc = c.get("qc", {})
        keys(self.qc, "maf geno mind hwe")
        for k, v in self.qc.items():
            fraction(v, k)
        require(self.qc.get("maf", 0) <= 0.5, "maf 不能大于 0.5")
        self.significance = c.get("significance", {"bonferroni": 0.05})
        keys(self.significance, "bonferroni p bh")
        require(len(self.significance) == 1, "显著性规则必须且只能选一个")
        criterion, level = next(iter(self.significance.items()))
        fraction(level, criterion, positive=True)
        self.ann = c.get("annotation", {})
        keys(
            self.ann,
            "online assembly remap_by_rsid forward_strand gff evidence vcf assembly_report flank_bp max_queries max_leads tissue",
        )
        for k in ("online", "remap_by_rsid", "forward_strand"):
            require(type(self.ann.get(k, False)) is bool, k + " 必须为布尔值")
        self.remap = self.ann.get("remap_by_rsid", False)
        target = self.ann.get("assembly", c["assembly"])
        if self.remap:
            require(
                self.ann.get("online") and target != "unknown" and re.fullmatch(r"[\w.-]+", target),
                "rsID 重定位需明确目标组装并授权在线查询",
            )
        else:
            require(
                target == c["assembly"] and (target != "unknown" or not self.ann),
                "未确认原始组装，不可直接套用其他组装的注释",
            )
        bounded(self.ann.get("max_queries", 40), 1, 500, "max_queries")
        bounded(self.ann.get("max_leads", 5), 1, 200, "max_leads")
        bounded(self.ann.get("flank_bp", 0), 0, 5000000, "flank_bp")
        self.files = []
        from biological_review import FILES, validate
        self.review = c.get("review", {})
        validate(self.review)
        require("literature_term" not in self.review,"清单检索词应填在各性状的 literature_term")
        for k in FILES:
            if k in self.review:
                resolved = self.resolve(self.review[k])
                self.files.append(resolved)
                self.review[k] = str(resolved)
        self.raw = self.resolve(c["bfile"])
        self.files.extend(self.check(path_for(self.raw, e)) for e in ("bed", "bim", "fam"))
        self.prefix = self.root / "prepare/panel"
        self.grm = self.root / "prepare/kinship"
        if c.get("grm"):
            require(not self.qc, "外部 GRM 要求原始面板不再执行 QC")
            self.grm = self.resolve(c["grm"])
            self.files.extend(self.check(path_for(self.grm, e)) for e in ("grm.id", "grm.N.bin", "grm.bin"))
        for k in ("gff", "evidence", "vcf", "assembly_report"):
            if k in self.ann:
                p = self.resolve(self.ann[k])
                self.files.append(p)
                self.ann[k] = str(p)
        for t, v in self.traits.items():
            require(re.fullmatch(r"[\w][\w.-]{0,79}", t), "性状名不能作为安全路径")
            keys(v, "pheno column fam_column covar qcovar p reference literature_term")
            require(("fam_column" in v) != ("pheno" in v), "每个性状应选择 FAM 列或独立表型表")
            if "fam_column" in v:
                bounded(v["fam_column"], 6, 10000, "fam_column")
                require("column" not in v, "fam_column 不能与 column 同时使用")
            if "p" in v:
                fraction(v["p"], "p", positive=True)
            for k in ("pheno", "covar", "qcovar"):
                if k in v:
                    spec = v[k]
                    if isinstance(spec, str):
                        spec = v[k] = {"path": spec}
                    keys(spec, "path header columns")
                    require(type(spec.get("header", True)) is bool, "header 必须为布尔值")
                    self.files.append(self.resolve(spec["path"]))
            if "reference" in v:
                ref = v["reference"]
                keys(ref, "path header chrom pos p assembly species")
                require(
                    ref["assembly"] == c["assembly"]
                    and ref["species"] == c["species"]
                    and c["assembly"] != "unknown",
                    "参考结果物种或坐标组装与输入不符",
                )
                require(type(ref.get("header", True)) is bool, "reference.header 必须为布尔值")
                self.resolve(ref["path"])  # contents remain unread until comparison
        self.steps = [
            s for s in STEPS if s != "compare" or any("reference" in v for v in self.traits.values())
        ]
        self.files = sorted(set(self.files))
        require(all(not p.is_relative_to(self.root) for p in self.files), "请将输入文件独立存放")
        self.expected = {self.resolve(p): h for p, h in c.get("sha256", {}).items()}
        require(set(self.expected) <= set(self.files), "sha256 中包含清单未使用的文件")
        for cmd in ("plink", "gcta64"):
            require(shutil.which(cmd), "PATH 中缺少 " + cmd)

    def check(self, path):
        real = path.resolve()
        require(
            not self.roots or any(real.is_relative_to(r) for r in self.roots),
            "输入或输出越过 permission_roots",
        )
        return real

    def resolve(self, value):
        require(isinstance(value, str) and value, "应为非空路径")
        return self.check(self.path.parent / value)

    def fingerprint(self):
        result = {str(p): sha256(p) for p in self.files}
        for p, h in self.expected.items():
            require(result[str(p)] == h, "SHA256 不一致 " + p.name)
        return result

    def models(self, t):
        return ["primary", "sensitivity"] if self.sensitivity and "qcovar" in self.traits[t] else ["primary"]

    def table(self, spec):
        df = samples(read_table(self.resolve(spec["path"]), spec.get("header", True)))
        if "columns" in spec:
            cols = spec["columns"]
            require(
                isinstance(cols, list) and cols and len(set(cols)) == len(cols), "columns 需要唯一的列名列表"
            )
            if not spec.get("header", True):
                cols = [bounded(x, 3, len(df.columns) + 2, "columns") - 1 for x in cols]
            df = df[cols]
        return df

    def align(self, t, raw_fam, ids, pcs, folder):
        v = self.traits[t]
        if "fam_column" in v:
            pheno = raw_fam[v["fam_column"] - 1].replace({"-9": np.nan, "-9.0": np.nan})
        else:
            frame = self.table(v["pheno"])
            column = v.get("column", t if v["pheno"].get("header", True) else 3)
            if type(column) is int:
                column -= 1
            pheno = frame[column]
        frames = [pheno.to_frame("value")]
        for k in ("covar", "qcovar"):
            if k in v:
                frames.append(self.table(v[k]).add_prefix(k + "_"))
        extras = [len(f.index.difference(ids)) for f in frames]
        joint = pd.concat([f.reindex(ids) for f in frames], axis=1)
        joint = joint.replace(list(MISSING | set(self.missing)), np.nan)
        valid = joint.notna().all(axis=1)
        require(
            self.cfg.get("allow_missing") or (valid.all() and not any(extras)),
            f"{t} 样本不完全匹配，需核实并显式允许按完整记录分析",
        )
        joint = joint.loc[valid]
        y = pd.to_numeric(joint.pop("value"), errors="raise").rename(t)
        require(np.isfinite(y).all() and y.nunique() >= 3, f"{t} 需要有变异的数量性状")
        require(not (y == -9).any(), f"{t} 存在 GCTA 保留缺失码 -9，请核实并显式登记 missing")
        cat = joint.filter(regex="^covar_")
        q = joint.filter(regex="^qcovar_").astype(float)
        x = (
            pd.get_dummies(cat, dtype=float, drop_first=True)
            if len(cat.columns)
            else pd.DataFrame(index=y.index)
        )
        if pcs is not None:
            x = x.join(pcs, validate="one_to_one")
        folder.mkdir(parents=True, exist_ok=True)
        y.to_csv(folder / "pheno.tsv", sep="\t")
        y.to_csv(folder / "pheno.txt", sep="\t", header=False)
        ids[~valid].to_frame(index=False).to_csv(folder / "excluded.tsv", sep="\t", index=False)
        if "covar" in v:
            cat.to_csv(folder / "covar.txt", sep="\t", header=False)
        for model in self.models(t):
            fixed = pd.concat([x, q], axis=1) if model == "primary" else x
            numeric = fixed.to_numpy(dtype=float)
            design = np.c_[np.ones(len(y)), numeric]
            require(
                np.isfinite(design).all()
                and design.shape[1] + 2 < len(y)
                and np.linalg.matrix_rank(design) == design.shape[1],
                t + " 固定效应缺失或不满秩",
            )
            if len(fixed.columns):
                fixed.to_csv(folder / (model + ".tsv"), sep="\t")
            quant = q if model == "primary" else pd.DataFrame(index=y.index)
            if pcs is not None:
                quant = quant.join(pcs)
            if len(quant.columns):
                require(not (quant.to_numpy() == -9).any(), "连续协变量含 GCTA 保留码 -9")
                quant.to_csv(folder / (model + ".qcov"), sep="\t", header=False)
        return dict(
            n=len(y),
            excluded=len(ids) - len(y),
            unmatched_input=extras,
            categorical=len(cat.columns),
            quantitative=len(q.columns),
            pcs=self.pcs,
        )

    def prepare(self, folder):
        fam = samples(read_table(path_for(self.raw, "fam"), False))
        bim = read_table(path_for(self.raw, "bim"), False)
        require(fam.shape[1] >= 4 and bim.shape[1] == 6, "需要标准 BIM 及至少六列 FAM")
        require(
            path_for(self.raw, "bed").stat().st_size == 3 + ((len(fam) + 3) // 4) * len(bim),
            "BED 长度与 FAM/BIM 不符",
        )
        with path_for(self.raw, "bed").open("rb") as f:
            require(f.read(3) == b"\x6c\x1b\x01", "需要 SNP-major BED")
        args = [
            "plink",
            "--bed",
            path_for(self.raw, "bed"),
            "--bim",
            path_for(self.raw, "bim"),
            "--fam",
            folder / "input.fam",
            "--chr-set",
            self.autosomes,
            "--autosome",
            "--keep-allele-order",
            "--allow-no-sex",
            "--nonfounders",
            "--threads",
            str(self.threads),
        ]
        std = fam.iloc[:, :4].copy()
        std[5] = -9
        std.to_csv(folder / "input.fam", sep="\t", header=False)
        for k, v in self.qc.items():
            args.extend(["--" + k, str(v)])
        run([*args, "--make-bed", "--out", self.prefix], folder / "qc.log.txt", self.threads)
        ids = samples(read_table(path_for(self.prefix, "fam"), False)).index
        require(ids.isin(fam.index).all(), "质控后样本不属于原始面板")
        markers = read_table(path_for(self.prefix, "bim"), False)
        require(
            markers[1].is_unique
            and not markers.duplicated([0, 3]).any()
            and (markers[3].astype(int) > 0).all(),
            "质控后 SNP ID 或坐标重复/无效",
        )
        if self.cfg.get("grm"):
            require(
                ids.equals(fam.index) and markers.equals(bim), "外部 GRM 不能套用到变更后的样本或标记面板"
            )
        base = [
            "plink",
            "--bfile",
            self.prefix,
            "--chr-set",
            self.autosomes,
            "--allow-no-sex",
            "--nonfounders",
            "--threads",
            str(self.threads),
        ]
        if not self.cfg.get("grm"):
            run([*base, "--make-grm-bin", "--out", self.grm], folder / "grm.log.txt", self.threads)
        pcs = None
        if self.pcs:
            run(
                [*base, "--pca", str(self.pcs), "--out", folder / "pcs"], folder / "pcs.log.txt", self.threads
            )
            pcs = samples(read_table(folder / "pcs.eigenvec", False)).astype(float)
            require(pcs.shape[1] == self.pcs and ids.isin(pcs.index).all(), "PCA 样本或维度不完整")
            pcs.columns = [f"PC{i+1}" for i in range(self.pcs)]
        aligned = {t: self.align(t, fam, ids, pcs, folder / t) for t in self.traits}
        return dict(
            samples=len(ids),
            markers=len(markers),
            raw_samples=len(fam),
            raw_markers=len(bim),
            nonpositive_bp=int((bim[3].astype(int) <= 0).sum()),
            traits=aligned,
        )
