from pathlib import Path
import shlex
import sys
import threading

from skill_agent.agent import Agent
from skill_agent.config import Config
from skill_agent.skills import SkillRegistry
from skill_agent.tools import ToolSet

ROOT = Path(__file__).resolve().parents[1]


def setup(tmp_path, learn=True):
    registry = SkillRegistry(ROOT)
    tools = ToolSet(registry, tmp_path)
    cfg = Config("https://unused.invalid", "not-a-key", "test", cwd=tmp_path, project=tmp_path,
                 stream=False, error_learning=learn)
    return Agent(cfg, registry, tools), tools


def call(index, name, **kwargs):
    return {"type": "tool_use", "name": name, "input": kwargs, "id": str(index)}


def test_first_failure_blocks_batch_and_learns_verified_draft(tmp_path):
    agent, tools = setup(tmp_path)
    turns = iter([
        [call(1, "Write", file_path="draft.py", content="print(\n"),
         call(2, "Write", file_path="should_not_run", content="old")],
        [call(3, "Write", file_path="draft.py", content="print('ok')\n")],
        [{"type": "text", "text": "ok"}],
    ])
    systems = []
    def scripted(**kwargs):
        systems.append(kwargs["system"])
        blocks = next(turns)
        return blocks, "tool_use" if blocks[0]["type"] == "tool_use" else "end_turn", 8
    agent.client.create = scripted
    assert agent.answer("test") == "ok"
    assert "RIS 本轮纠错" in systems[1] and "草稿未通过" in systems[1]
    assert "RIS 本轮纠错" not in systems[2]
    assert not (tmp_path / "should_not_run").exists()
    assert (tmp_path / "draft.py").read_text() == "print('ok')\n"
    assert tools.learning.rows()[0]["recoveries"] == 1
    tools.execute("Write", dict(file_path="draft.py", content="print(2)"))
    assert tools.learning.rows()[0]["recoveries"] == 1


def test_three_same_draft_failures_stop_and_next_turn_resets(tmp_path):
    agent, _ = setup(tmp_path)
    attempts = []
    def scripted(**kwargs):
        attempts.append(1)
        return [call(len(attempts), "Write", file_path="a.py", content="x=(")], "tool_use", 5
    agent.client.create = scripted
    for _ in range(2):
        assert "停止自动纠错" in agent.answer("test")
    assert len(attempts) == 6
    assert not (tmp_path / "a.py").exists()


def test_cancel_no_execution_and_learning_off(tmp_path):
    agent, tools = setup(tmp_path, False)
    agent.cancel_event = threading.Event()
    agent.cancel_event.set()
    agent.client.create = lambda **kw: (_ for _ in ()).throw(AssertionError("cancel was ignored"))
    agent.answer("do not run")
    assert tools.learning is None
    assert not (tmp_path / ".skill-agent/learning.sqlite3").exists()


def test_real_stage_events_require_same_scope_and_success(tmp_path):
    _, tools = setup(tmp_path)
    script = ROOT / "skills/gwas-functional-annotation/scripts/annotate.py"
    config = tmp_path / "species.json"
    signals = tmp_path / "signals.tsv"
    signals.write_text("trait\tsnp\tchrom\tpos\nfat\tv1\t1\t42\n")
    config.write_text('{"species":"sus_scrofa"}')
    cmd = shlex.join([sys.executable, str(script), "--signals", str(signals), "--config", str(config), "--out-dir"])
    assert tools.execute("Bash", {"command": cmd + " run1"}).is_error
    assert "正链" in tools.execute("Skill", {"skill": "gwas-functional-annotation"}).content
    config.write_text('{"species":"sus_scrofa","assembly":"Sscrofa11.1"}')
    assert not tools.execute("Bash", {"command": cmd + " run2"}).is_error
    assert tools.learning.rows()[0]["recoveries"] == 0
    assert not tools.execute("Bash", {"command": cmd + " run1"}).is_error
    row = tools.learning.rows()[0]
    assert row["kind"] == "check-locus" and row["recoveries"] == 1


def test_registry_and_live_stages_are_discoverable(tmp_path):
    agent, _ = setup(tmp_path)
    for name in ["gwas-functional-annotation", "genomic-breeding"]:
        skill = agent.registry.get(name)
        assert skill.model_invocable and "Bash" in skill.allowed_tools
    assert "06_functional_annotation" in agent.registry.get("gwas-pipeline").instructions()
