"""Input and result contract for the GWAS heritability stage."""

from __future__ import annotations

import csv
import hashlib
import json
import math
from dataclasses import dataclass
from pathlib import Path

STAGE = "01.5_heritability"
DEFAULT_THRESHOLD = 0.10


def read_fam(prefix):
    path = Path(f"{prefix}.fam")
    rows = [line.split() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) < 3 or any(len(row) != 6 for row in rows):
        raise ValueError(f"{path} 至少需要 3 条有效的六列样本记录")
    ids = [(row[0], row[1]) for row in rows]
    if len(set(ids)) != len(ids):
        raise ValueError(f"{path} 存在重复 FID/IID")
    return ids, [row[5] for row in rows]


def keyed_rows(path, ids, *, covariates=False):
    """Read S0.2 Taxa tables or FID/IID tables, joining by ID rather than row."""
    with path.open(encoding="utf-8-sig", newline="") as handle:
        first = handle.readline()
        handle.seek(0)
        source = csv.reader(handle, delimiter="\t") if "\t" in first else (line.split() for line in handle)
        rows = [[value.strip() for value in row] for row in source if any(value.strip() for value in row)]
    if not rows:
        raise ValueError(f"输入表为空：{path}")
    head = [value.lstrip("#").casefold() for value in rows[0]]
    if head[:2] == ["fid", "iid"]:
        n_keys, names, body = 2, rows[0][2:], rows[1:]
    elif head[0] in ("taxa", "iid"):
        n_keys, names, body = 1, rows[0][1:], rows[1:]
    elif covariates:
        n_keys, names, body = 2, [f"covar{i}" for i in range(1, len(head) - 1)], rows
    else:
        raise ValueError(f"{path} 必须包含 Taxa 或 FID/IID 表头")
    if not names or any(not name for name in names) or len(set(names)) != len(names):
        raise ValueError(f"{path} 的数值列列名为空或重复")
    keys = [sample if n_keys == 2 else (sample[1],) for sample in ids]
    if len(set(keys)) != len(keys):
        raise ValueError(f"{path} 需要 FID/IID 两列，只有 IID 无法区分样本")
    values = {}
    for row in body:
        key = tuple(row[:n_keys])
        if len(row) != n_keys + len(names) or not all(key) or key in values:
            raise ValueError(f"{path} 有列数不齐、ID 为空或重复的记录：{key}")
        values[key] = row[n_keys:]
    if not any(key in values for key in keys):
        raise ValueError(f"{path} 的 ID 与 PLINK 样本没有交集")
    return names, [values.get(key, [""] * len(names)) for key in keys]


def read_object(path):
    with path.open(encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError(f"需要 JSON 对象：{path}")
    return data


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def finite_number(value):
    return type(value) in (int, float) and math.isfinite(value)


@dataclass(frozen=True)
class Settings:
    bfile: Path
    pheno: Path | None
    covar: Path | None
    pca: Path | None
    grm_files: tuple[Path, ...]
    traits: tuple[str, ...]
    fam_trait: str
    threshold: float
    pcs: int
    autosome_count: int
    threads: int

    @classmethod
    def load(cls, run_dir):
        run_dir = Path(run_dir).resolve()
        params = read_object(run_dir / "run.params.json")
        options = params.get("heritability", {})
        if not isinstance(options, dict):
            raise ValueError("run.params.json 的 heritability 必须是对象")

        def resolve(key, value):
            if value in (None, ""):
                return None
            if not isinstance(value, str):
                raise ValueError(f"{key} 必须是路径字符串")
            return (run_dir / value).resolve()

        bfile = resolve("bfile", params.get("bfile"))
        if bfile is None:
            raise ValueError("run.params.json 缺少质控后 PLINK 前缀 bfile")
        aligned = run_dir / "pheno_align"
        pheno = resolve("heritability.pheno", options.get("pheno"))
        if pheno is None:
            candidate = aligned / "pheno_mvp.txt"
            if candidate.is_file():
                pheno = candidate.resolve()
            elif params.get("pheno"):
                raise ValueError("未找到对齐后的 pheno_align/pheno_mvp.txt，请先完成 S0.2")
        covar = resolve("heritability.covar", options.get("covar"))
        if covar is None:
            candidate = aligned / "covar_mvp.txt"
            covar = candidate.resolve() if candidate.is_file() else resolve("covar", params.get("covar"))

        threshold = options.get("threshold", DEFAULT_THRESHOLD)
        if not finite_number(threshold) or not 0 <= threshold <= 1:
            raise ValueError("heritability.threshold 必须是 0–1 之间的数字")
        pcs = options.get("pcs", 0)
        autosomes = options.get("autosome_count", 22)
        threads = options.get("threads", params.get("threads") or 1)
        for key, value, minimum in (("pcs", pcs, 0), ("autosome_count", autosomes, 1),
                                    ("threads", threads, 1)):
            if type(value) is not int or value < minimum:
                raise ValueError(f"heritability.{key} 必须是 ≥{minimum} 的整数")

        pca = None
        if pcs:
            prefix = resolve("pca_prefix", params.get("pca_prefix"))
            if prefix is None:
                raise ValueError("使用 PC 协变量时必须提供 S1 的 pca_prefix")
            pca = Path(f"{prefix}.eigenvec")

        traits = options.get("traits", [])
        if not isinstance(traits, list) or any(not isinstance(t, str) or not t.strip() for t in traits):
            raise ValueError("heritability.traits 必须是性状列名数组")
        if len(set(traits)) != len(traits):
            raise ValueError("heritability.traits 中有重复性状")
        fam_trait = params.get("trait") or "phenotype"
        if pheno is None and len(traits) == 1:
            fam_trait = traits[0]
        if not isinstance(fam_trait, str) or "\t" in fam_trait or "\n" in fam_trait:
            raise ValueError("trait 必须是单个性状名称")

        grm_files = ()
        explicit_grm = resolve("heritability.grm_prefix", options.get("grm_prefix"))
        grm = explicit_grm or resolve("grm_prefix", params.get("grm_prefix"))
        if grm is not None:
            ids = Path(f"{grm}.grm.id")
            binary = (Path(f"{grm}.grm.bin"), Path(f"{grm}.grm.N.bin"))
            text = (Path(f"{grm}.grm.gz"),)
            if all(path.is_file() for path in binary):
                grm_files = (ids, *binary)
            elif text[0].is_file():
                grm_files = (ids, *text)
            elif explicit_grm or any(path.exists() for path in (ids, *binary)):
                raise ValueError(f"GRM 文件不完整：{grm}")
        return cls(bfile, pheno, covar, pca, grm_files, tuple(traits), fam_trait,
                   threshold, pcs, autosomes, threads)

    def fingerprints(self):
        # 大型 SNP/GRM 文件用文件元数据对账，表型、协变量和样本顺序用内容哈希。
        files = [Path(f"{self.bfile}{ext}") for ext in (".bed", ".bim", ".fam")]
        fingerprints = {}
        for path in [*files[:2], *self.grm_files[1:]]:
            stat = path.stat()
            if not path.is_file() or not stat.st_size:
                raise ValueError(f"输入文件为空或不可读：{path}")
            fingerprints[str(path)] = [stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns]
        for path in (files[2], self.pheno, self.covar, self.pca, *self.grm_files[:1]):
            if path is not None:
                fingerprints[str(path)] = sha256(path)
        return fingerprints

    def model_options(self):
        return {"threshold": self.threshold, "traits": list(self.traits), "pcs": self.pcs,
                "autosome_count": self.autosome_count,
                "fam_trait": self.fam_trait if self.pheno is None else None}


def trait_decision(estimate, upper, threshold):
    if upper < threshold:
        return "skip"
    if estimate < threshold:
        return "uncertain"
    return "continue"


def output_dir(run_dir):
    return Path(run_dir).resolve() / "out" / "heritability"


def summary_path(run_dir):
    return output_dir(run_dir) / "summary.json"


def load_summary(run_dir):
    settings = Settings.load(run_dir)
    summary = read_object(summary_path(run_dir))
    if (summary.get("stage") != STAGE or summary.get("bfile") != str(settings.bfile)
            or summary.get("options") != settings.model_options()
            or summary.get("inputs") != settings.fingerprints()):
        raise ValueError("遗传力报告与本轮参数或输入不一致，请重跑 S1.5")
    models = summary.get("traits")
    if not isinstance(models, dict) or not models or (settings.traits and set(settings.traits) != set(models)):
        raise ValueError("遗传力报告中的性状集合无效")
    n_samples = summary.get("n_samples")
    if type(n_samples) is not int or n_samples < 3:
        raise ValueError("遗传力报告中的样本数无效")

    for trait, model in models.items():
        if not isinstance(model, dict):
            raise ValueError(f"{trait} 的遗传力记录无效")
        if model.get("decision") == "unavailable" and model.get("reason"):
            continue
        n = model.get("n")
        h2, lower, upper, vg, ve = (model.get(key) for key in ("h2", "ci_low", "ci_high", "vg", "ve"))
        if (type(n) is not int or not 3 <= n <= n_samples
                or not all(finite_number(v) for v in (h2, lower, upper, vg, ve))
                or not 0 <= lower <= h2 <= upper <= 1
                or min(vg, ve) < 0 or vg + ve <= 0
                or not math.isclose(vg / (vg + ve), h2, abs_tol=1e-9)
                or model.get("decision") != trait_decision(h2, upper, settings.threshold)):
            raise ValueError(f"{trait} 的方差分量、置信区间或判定不一致")
    return summary


def eligible_traits(summary):
    return [name for name, model in summary["traits"].items()
            if model["decision"] in ("continue", "uncertain")]


def checked_summary(run_dir, bfile=None):
    run_dir = Path(run_dir).resolve()
    if ((run_dir / ".failed" / f"{STAGE}.failed").exists()
            or not (run_dir / ".done" / f"{STAGE}.done").is_file()):
        raise ValueError("S1.5 遗传力估计还未成功完成")
    report = read_object(run_dir / ".verify" / f"{STAGE}.json")
    if (report.get("stage") != STAGE or report.get("pass") is not True
            or not report.get("checks") or report.get("summary_sha256") != sha256(summary_path(run_dir))):
        raise ValueError("S1.5 遗传力校验报告缺失或已失效，请重跑 S1.5")
    summary = load_summary(run_dir)
    if bfile and Path(bfile).resolve() != Path(summary["bfile"]):
        raise ValueError("GWAS 的 PLINK 前缀与遗传力估计使用的前缀不同")
    return summary


def association_input(run_dir, fmt, summary, trait=None):
    allowed = eligible_traits(summary)
    if not allowed:
        raise ValueError("没有通过遗传力筛查的性状，跳过 GWAS")
    if fmt == "gemma" and not trait:
        if len(allowed) != 1:
            raise ValueError("GEMMA 一次分析一个性状，请用 --trait 指定通过筛查的性状")
        trait = allowed[0]
    if trait and trait not in allowed:
        decision = summary["traits"].get(trait, {}).get("decision", "missing")
        raise ValueError(f"性状 {trait!r} 不可进入 GWAS（{decision}）")

    files = (summary["traits"][trait] if trait else summary).get("files", {})
    if fmt not in files:
        raise ValueError(f"报告没有可用的 {fmt} 表型文件；rMVP 要求 IID 唯一")
    name, digest = files[fmt]
    if not isinstance(name, str) or Path(name).name != name:
        raise ValueError("遗传力报告中的下游输入文件名非法")
    path = output_dir(run_dir) / name
    if sha256(path) != digest:
        raise ValueError(f"下游表型文件已改动：{path}")
    return path
