"""Blind paired trial. Only public gene symbols and Reactome pathway options reach the model."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

from geneagent import Library, decisions, sets, read_gmt

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from skill_agent.agent import Agent
from skill_agent.config import Config
from skill_agent.skills import SkillRegistry


class NoRetrieval:
    """No filesystem, reference labels, network tools, or benchmark hints in proposal generation."""

    def schemas_for(self, allowed):
        return []


def propose(inputs):
    cfg = Config.load(project=ROOT, stream=False, max_tokens=12288)
    with TemporaryDirectory() as tmp:
        cfg.project = cfg.cwd = Path(tmp)
        cfg.max_turns, cfg.max_seconds = 2, 300
        model = Agent(cfg, SkillRegistry(ROOT), NoRetrieval())
        answer = model.answer(
            "以下为公开人类基因集。针对每组，仅根据基因和通路名称，选择最多五个你认为在统计富集中可能得到支持的候选通路。"
            "可少选或选空。各题独立。只输出JSON对象，键是题号字符串，值是所选选项编号的整数数组，不要解释或用工具。"
            + json.dumps(inputs, ensure_ascii=False)
        )
        return cfg.model, answer


def trial(root, path, out):
    out.mkdir(parents=True, exist_ok=True)
    lib = Library(read_gmt(path))
    selected = {}
    queries = {}
    all_sets = list(sets(root, "MSigDB"))
    # Fixed, consecutive cases. Reference terms play no role in option selection.
    for i, genes in enumerate(all_sets[:10]):
        rows = [r for r in lib.test(genes) if r["overlap"] >= 2 and r["p"] <= 0.05]
        pool = [r for r in rows if r["q"] <= 0.05][:6] + [r for r in rows if r["q"] > 0.05][:6]
        selected[str(i)] = sorted(pool, key=lambda r: r["id"])
        queries[str(i)] = dict(
            genes=sorted(genes), options={j: r["name"] for j, r in enumerate(selected[str(i)])}
        )
    request = out / "request.json"
    if request.exists() and json.loads(request.read_text()) != json.loads(json.dumps(queries)):
        raise ValueError("候选发生变化，请新建独立目录")
    request.write_text(json.dumps(queries, indent=2))
    frozen = out / "proposals.json"
    if not frozen.exists():
        model, answer = propose(queries)
        frozen.write_text(json.dumps(dict(model=model, answer=answer), ensure_ascii=False, indent=2))
    result = json.loads(frozen.read_text())
    match = re.search(r"\{.*\}", result["answer"], re.S)
    replies = json.loads(match[0]) if match else {}
    if replies.keys() != queries.keys():
        raise ValueError("模型未完整返回全部题号")
    pairs = []
    for i, items in replies.items():
        rows = selected[i]
        if (
            not isinstance(items, list)
            or len(items) > 5
            or any(type(j) is not int or not 0 <= j < len(rows) for j in items)
        ):
            raise ValueError("选项越界")
        raw = {rows[j]["id"] for j in items}
        with (out / f"{i}.tsv").open("w") as f:
            writer = csv.writer(f, delimiter="\t")
            writer.writerow(["trait", "kind", "value"])
            for ident in sorted(raw):
                writer.writerow([i, "pathway", ident])
        decisions_for_set = decisions(
            "homo_sapiens",
            i,
            [],
            dict(status="tested", terms=[r for r in rows if r["q"] <= 0.05]),
            dict(claims=str(out / f"{i}.tsv")),
            [],
        )
        kept = {r["value"] for r in decisions_for_set if r["status"] == "supported"} & raw
        pairs.append(dict(case=int(i), raw=sorted(raw), kept=sorted(kept)))
    (out / "paired.json").write_text(json.dumps(pairs, indent=2))
    truth = json.loads((root / "GSEATerms/MsigDB.EnrichTerms.Allsignificant.json").read_text())
    for pair in pairs:
        gold = {r["native"] for r in truth[pair["case"]]}
        for key in ("raw", "kept"):
            pair[key + "_matched"] = len(gold.intersection(pair[key]))
    summary = dict(model=result["model"], cases=len(pairs))
    for key in ("raw", "kept"):
        summary[key] = dict(
            selected=sum(len(p[key]) for p in pairs), matched=sum(p[key + "_matched"] for p in pairs)
        )
    (out / "summary.json").write_text(json.dumps(summary, indent=2))
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("geneagent", "reactome_gmt", "out"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    print(trial(args.geneagent, args.reactome_gmt, args.out))
