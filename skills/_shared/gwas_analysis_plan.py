"""Bind an explicitly chosen GWAS design to the inputs used for each association."""
from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path

from heritability_gate import association_input, eligible_traits, keyed_rows, read_fam, read_object, sha256


MODELS = {"GEMMA", "GLM", "MLM", "FarmCPU"}


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _validate_design(spec):
    if not isinstance(spec, dict) or type(spec.get("pcs")) is not int or spec["pcs"] < 0:
        raise ValueError("请分别声明关联分析的非负整数 pcs 和固定效应 covariates")
    for key in ("models", "covariates"):
        names = spec.get(key)
        if (not isinstance(names, list) or any(not isinstance(name, str) or not name.strip()
                                              or name != name.strip() or "\t" in name or "\n" in name for name in names)
                or len(names) != len(set(names))):
            raise ValueError(f"{key} 必须是不重复的名称数组")
    if not spec["models"] or not set(spec["models"]) <= MODELS:
        raise ValueError("models 只支持 GEMMA、GLM、MLM、FarmCPU")
    if any(re.fullmatch(r"PC\d+|Taxa|IID|FID", name, re.I) for name in spec["covariates"]):
        raise ValueError("ID 和 PC 不得重复列入固定效应 covariates")
    threshold = spec.get("threshold", "bonferroni")
    if threshold != "bonferroni" and (type(threshold) not in (int, float) or not 0 < threshold <= 1):
        raise ValueError("threshold 需为 bonferroni 或 (0,1] 内的数值")


def plan_key(root, params, *, bind=False):
    path = Path(root) / ".verify" / "analysis_plan.json"
    if "analysis_plan" not in params:
        if path.exists():
            raise ValueError("本轮已绑定分析方案，不能移除 analysis_plan")
        return None
    plan = params["analysis_plan"]
    _validate_design(plan)
    role = plan.get("role", "primary")
    if role not in ("primary", "sensitivity"):
        raise ValueError("role 必须为 primary 或 sensitivity")
    reason = plan.get("reason", "")
    if not isinstance(reason, str) or (role == "sensitivity" and not reason.strip()):
        raise ValueError("敏感性分析须记录独立于关联结果的原因 reason")
    if plan.get("mode") == "replication":
        paper = plan.get("paper")
        _validate_design(paper)
        if (not isinstance(paper.get("source"), str) or not paper["source"].strip()
                or type(paper.get("n_samples")) is not int or paper["n_samples"] < 1):
            raise ValueError("论文复现必须记录 paper.source 和 paper.n_samples")
    elif plan.get("mode") != "independent" or "paper" in plan:
        raise ValueError("mode 必须为 independent（不带 paper）或 replication（带 paper）")
    key = _digest([plan, params.get("filter"), params.get("heritability")])
    if bind and not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with path.open("x", encoding="utf-8") as stream:
                json.dump({"key": key, "plan": plan}, stream, ensure_ascii=False, indent=2)
        except FileExistsError:
            pass
    if path.exists() and read_object(path).get("key") != key:
        raise ValueError("本目录的分析方案已锁定，变更分析目的、模型、阈值或协变量请另建运行目录")
    return key


def _reference(root, paper, samples, differences):
    if not paper.get("sample_file"):
        differences.append("缺少可核验的论文样本名单，人数相同也不能确认同一队列")
        return None
    path = root / paper["sample_file"]
    pairs = [tuple(line.split()) for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    if len(set(pairs)) != len(pairs) or len(pairs) != paper["n_samples"] or any(len(pair) != 2 for pair in pairs):
        raise ValueError("论文名单须为无表头、不重复的 FID IID 两列，行数须与论文一致")
    for trait, actual in samples.items():
        if actual != set(pairs):
            differences.append(f"{trait} 与论文名单不一致：缺 {len(set(pairs)-actual)}，多 {len(actual-set(pairs))}")
    return sha256(path)


def _matrix(root, params, ids, stage, differences):
    plan = params["analysis_plan"]
    names = plan["covariates"]
    columns = []
    sources = {}
    if names:
        path = root / (plan.get("covar_file") or "pheno_align/covar_mvp.txt")
        sources["covariates"] = sha256(path)
        if path.resolve() == (root / "pheno_align/covar_mvp.txt").resolve():
            alignment = read_object(path.parent / "align.params.json")
            approval = read_object(path.parent / "approval.json")
            if (approval.get("params_sha256") != sha256(path.parent / "align.params.json")
                    or approval.get("outputs_sha256", {}).get(path.name) != sources["covariates"]):
                raise ValueError("对齐协变量未获确认或已变化，请重新核对 S0.2 审批")
            if plan.get("paper") and "imputed_covariates" not in alignment:
                differences.append("旧版协变量记录无法核实填补情况")
            filled = set(alignment.get("imputed_covariates", {})) & set(names)
            if filled:
                differences.append(f"协变量存在均值填补，并非全部实测：{sorted(filled)}")
        labels, rows = keyed_rows(path, ids)
        for name in names:
            if name not in labels:
                raise ValueError(f"实际协变量表缺少 {name}，不得填造或静默省略")
            index = labels.index(name)
            columns.append([row[index] for row in rows])
    pcs = plan["pcs"]
    if pcs:
        if not params.get("pca_prefix"):
            raise ValueError("关联方案需要 S1 的 pca_prefix")
        path = root / (params["pca_prefix"] + ".eigenvec")
        sources["pcs"] = sha256(path)
        labels, rows = keyed_rows(path, ids, covariates=True)
        if len(labels) < pcs:
            raise ValueError(f"S1 未提供所需的 {pcs} 个主成分")
        columns.extend([row[index] for row in rows] for index in range(pcs))
    labels = names + [f"PC{index+1}" for index in range(pcs)]
    for name, column in zip(labels, columns):
        if any(not value or not math.isfinite(float(value)) for value in column):
            raise ValueError(f"{name} 缺失或非有限数值，请按样本核对原始记录")
        if len(set(map(float, column))) < 2:
            raise ValueError(f"{name} 为常量，不能作为协变量")
    gemma = stage == "02_gemma"
    lines = [] if gemma else ["\t".join(["Taxa", *labels])]
    for index, (_, iid) in enumerate(ids):
        lines.append("\t".join(["1" if gemma else iid, *(column[index] for column in columns)]))
    return ("\n".join(lines) + "\n").encode(), sources


def design(args, params, summary, *, prepare=False, preview=False):
    root = Path(args.run_dir).resolve()
    key = plan_key(root, params)
    if key is None:
        if args.design_file or preview:
            raise ValueError("新关联脚本需要在 run.params.json 中明确 analysis_plan")
        return None
    if summary is None:
        raise ValueError("分析方案需要本轮通过 S1.5 校验的表型")
    plan = params["analysis_plan"]
    gemma = args.stage == "02_gemma"
    expected = [name for name in plan["models"] if (name == "GEMMA") == gemma]
    requested = expected
    if not gemma and args.methods:
        requested = [name.strip() for name in args.methods.split(",")]
    if not requested or sorted(requested) != sorted(expected):
        raise ValueError(f"实际模型 {requested} 与本阶段预定模型 {expected} 不一致")
    if not gemma:
        args.methods = ",".join(requested)
    ids, _ = read_fam(summary["bfile"])
    source_ids = set(ids)
    if params.get("input_bfile"):
        source_ids = set(read_fam(root / params["input_bfile"])[0])
        if not set(ids) <= source_ids:
            raise ValueError("质控后的样本不属于本轮输入队列")
    traits = [args.trait] if args.trait else eligible_traits(summary)
    samples = {}
    for trait in traits:
        path = association_input(root, "gemma", summary, trait)
        cells = path.read_text(encoding="utf-8").splitlines()
        if len(cells) != len(ids):
            raise ValueError("获准的表型与 FAM 行数不一致")
        samples[trait] = {sample for sample, value in zip(ids, cells) if value != "NA"}
        if len(samples[trait]) != summary["traits"][trait]["n"]:
            raise ValueError("实际分析样本与遗传力报告不一致")
    if any(actual != source_ids for actual in samples.values()) and not plan.get("reason", "").strip():
        raise ValueError("分析样本少于输入队列，须先核对获准名单并记录筛选或缺失原因 reason")
    differences = []
    matrix, sources = _matrix(root, params, ids, args.stage, differences)
    paper = plan.get("paper")
    if paper:
        sources["reference"] = _reference(root, paper, samples, differences)
        for trait, actual in samples.items():
            if len(actual) != paper["n_samples"]:
                differences.append(f"{trait} 实际 {len(actual)}，论文 {paper['n_samples']} 个样本")
        for field, title in (("covariates", "固定效应"), ("models", "模型")):
            if set(plan[field]) != set(paper[field]):
                differences.append(f"{title}不同：实际 {plan[field]}，论文 {paper[field]}")
        if plan["pcs"] != paper["pcs"]:
            differences.append(f"主成分数不同：实际 {plan['pcs']}，论文 {paper['pcs']}")
        if paper.get("threshold") != plan.get("threshold", "bonferroni"):
            differences.append("显著性阈值不同或论文阈值未核实")
    status = ("partial" if differences else "design_matched") if paper else "independent"
    evidence = {"plan_key": key, "mode": plan["mode"], "role": plan.get("role", "primary"),
                "status": status, "differences": differences, "models": requested,
                "pcs": plan["pcs"], "covariates": plan["covariates"], "reason": plan.get("reason", ""),
                "threshold": plan.get("threshold", "bonferroni"), "n_input": len(source_ids),
                "n_effective": {trait: len(actual) for trait, actual in samples.items()},
                "sample_key": _digest({trait: sorted(actual) for trait, actual in samples.items()}),
                "source_hashes": sources, "summary": _digest(summary), "input_key": _digest(sorted(source_ids)),
                "matrix_sha256": hashlib.sha256(matrix).hexdigest()}
    if preview:
        return evidence
    folder = root / "out" / "analysis"
    matrix_path = folder / (args.stage + ".tsv")
    receipt = folder / (args.stage + ".json")
    if not args.design_file or Path(args.design_file).resolve() != matrix_path:
        raise ValueError(f"关联模型必须使用 --design-file {matrix_path}")
    if prepare:
        plan_key(root, params, bind=True)
        folder.mkdir(parents=True, exist_ok=True)
        matrix_path.write_bytes(matrix)
        receipt.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    elif read_object(receipt) != evidence or sha256(matrix_path) != evidence["matrix_sha256"]:
        raise ValueError("分析方案、样本或模型输入与开工时不一致，必须重新分析")
    return evidence
