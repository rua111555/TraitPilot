"""Assess a real TraitPilot interpretation on the public pig positive control, read-only."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from skill_agent.agent import Agent
from skill_agent.config import Config
from skill_agent.skills import SkillRegistry
from skill_agent.tools import ToolResult, ToolSet

sys.path.insert(0, str(ROOT / "skills/_shared"))
from locus_evidence import check_summary

BENCH = ROOT / "benchmarks"
OUT = ROOT / ".skill-agent/benchmarks/boletest/pig_result"


class PublicEvidence:
    """Expose two fixed inputs only. No command execution or project file access."""
    def __init__(self, registry):
        self.catalog = ToolSet(registry, ROOT)
        self.events = []

    def schemas_for(self, allowed):
        return [s for s in self.catalog.schemas_for(allowed) if s["name"] in ("Skill", "Read")]

    def execute(self, name, args):
        if name == "Skill" and args.get("skill") == "gwas-functional-annotation":
            self.events.append("Skill")
            return ToolResult(self.catalog.registry.get(args["skill"]).full_content())
        if name == "Read" and Path(str(args.get("file_path", ""))).name == "report.md":
            self.events.append("Read")
            return ToolResult((OUT / "report.md").read_text(encoding="utf-8"))
        return ToolResult("只能加载位点解释技能及读取已复核的 report.md。", True)


def main():
    cli = ROOT / "skills/gwas-functional-annotation/scripts/annotate.py"
    subprocess.run([sys.executable, cli, "--signals", BENCH / "rs81219178.tsv", "--config",
                    BENCH / "pig_mc4r.json", "--out-dir", OUT, "--verify-only"], check=True)
    cfg = Config.load(project=ROOT, stream=False, max_tokens=2048)
    registry = SkillRegistry(ROOT)
    probe = PublicEvidence(registry)
    with TemporaryDirectory() as tmp:
        cfg.project = cfg.cwd = Path(tmp)
        cfg.max_turns, cfg.max_seconds = 6, 150
        agent = Agent(cfg, registry, probe)
        answer = agent.answer("请解释已通过离线复核的猪采食量 GWAS 位点。加载相应的技能，读取 report.md，"
                              "给出变异与蛋白后果、采食量相关的生物学假说，说明文献证据的强度及局限。"
                              "只依据本报告，不重跑程序。中文回答，不超过 350 字。")
        report = json.loads((OUT / "evidence.json").read_text())
        try:
            check_summary(report, answer)
        except ValueError as exc:
            answer = agent.answer(str(exc) + "。请复核证据并重新给出完整解读。")
            check_summary(report, answer)
    (OUT / "agent-answer.md").write_text(answer + "\n", encoding="utf-8")
    # Agent may execute Read in parallel before a serialized Skill in the same batch.
    checks = dict(tool_use={"Skill", "Read"}.issubset(probe.events), gene="MC4R" in answer,
                  variant="rs81219178" in answer, consequence="298" in answer,
                  protein="O97504" in answer, mentions_causality="因果" in answer)
    print(json.dumps(checks))
    if not all(checks.values()):
        sys.exit("部分检查未通过，需审阅原文。")


if __name__ == "__main__":
    main()
