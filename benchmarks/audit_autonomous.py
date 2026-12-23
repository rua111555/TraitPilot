"""Check completed public trials without invoking a model, a GWAS tool or the network."""

import argparse
import hashlib
import json
from pathlib import Path

import pandas as pd


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def check(condition, label):
    if not condition:
        raise ValueError(label)


def audit(path, previous=None):
    folder = path.with_suffix(".run")
    manifest = read(path)
    events = [json.loads(line) for line in (folder / ".events.jsonl").read_text().splitlines()]
    steps = ["status", "prepare", "heritability", "associate", "annotate"]
    if any(v.get("reference") for v in manifest["traits"].values()):
        steps.append("compare")
    steps.append("report")
    check([e["action"] for e in events] == steps, "不是一次顺序完成的验收")
    check([e["next"] for e in events] == steps[1:] + [None], "阶段没有依次通过")
    check(all(e["ok"] and e["manifest"] == digest(path) for e in events), "运行有失败或清单变化")
    identity = read(folder / "identity.json")
    check(identity["manifest"] == digest(path), "清单摘要不符")
    for key, value in identity["inputs"].items():
        check(digest(Path(key)) == value, "数据已改变")
    for step in steps[1:]:
        expected = read(folder / ".stages" / (step + ".json"))
        actual = {
            str(p.relative_to(folder / step)): digest(p) for p in (folder / step).rglob("*") if p.is_file()
        }
        check(expected and expected == actual, step + " 产物不符")
    report = read(folder / "report/summary.json")
    check(report.keys() == manifest["traits"].keys(), "性状不全")
    rows = []
    for t, result in report.items():
        spec = manifest["traits"][t]
        if result["heritability"]["decision"] == "skip":
            check("primary" not in result and not (folder / "associate" / t).exists(), "跳过的性状仍有扫描")
            continue
        if "reference" in spec:
            ref = path.parent / spec["reference"]["path"]
            check(digest(ref) == read(folder / "compare/summary.json")[t]["reference_sha256"], "参考表变化")
        models = ["primary"]
        if manifest.get("sensitivity") and "qcovar" in spec:
            models.append("sensitivity")
        for model in models:
            stats = result[model]
            scan = stats["scan"]
            raw = folder / "associate" / t / model / "scan.mlma"
            frame = pd.read_csv(raw, sep=r"\s+", dtype={"SNP": str})
            check(digest(raw) == scan["sha256"] and len(frame) == scan["tested"], "标记数或统计摘要不符")
            check(scan["lead"] == frame.loc[frame.p.idxmin(), "SNP"], "峰位不符")
            keys = ("n", "tested", "lead", "chrom", "bp", "p", "hits", "sha256")
            row = dict(
                trait=t,
                model=model,
                **{k: scan[k] for k in keys},
                h2_primary=result["heritability"]["h2"],
                lambda_gc=stats["lambda_gc"],
                ld_groups=stats["ld_groups"],
                supported=stats["supported"]
            )
            if stats["comparison"]:
                for k in ("matched", "same_peak", "full_r", "overlap", "reference_hits", "shared_hits"):
                    row[k] = stats["comparison"][k]
            if previous:
                base = previous / ("archive" if model == "primary" else "cov_only") / t
                old = base / "distributed/scan.mlma" if model == "primary" else base / "scan.mlma"
                history = pd.read_csv(old, sep=r"\s+", dtype={"SNP": str})
                cols = ["Chr", "SNP", "bp", "A1", "A2"]
                check(frame[cols].equals(history[cols]), "历史分型标识不匹配")
                row["identical_p"] = int((frame.p == history.p).sum())
                row["max_abs_delta_p"] = float((frame.p - history.p).abs().max())
            rows.append(row)
    return {"species": manifest["species"], "events": events,
            "heritability": {t: item["heritability"] for t, item in report.items()}, "scans": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--pig-history", type=Path, help="historical yang-seven/results directory")
    args = parser.parse_args()
    print(json.dumps(audit(args.manifest, args.pig_history), ensure_ascii=False, indent=2, allow_nan=False))
