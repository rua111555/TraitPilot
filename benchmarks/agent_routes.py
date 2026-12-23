"""Live first-Skill probe. Only public prompts. Model-generated commands cannot execute."""
import json
from pathlib import Path
import sys
from threading import Event

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from skill_agent.agent import Agent
from skill_agent.config import Config
from skill_agent.skills import SkillRegistry
from skill_agent.tools import ToolResult, ToolSet


class Probe:
    def __init__(self, registry, stop):
        self.catalog = ToolSet(registry, ROOT)
        self.stop = stop
        self.first = None

    def schemas_for(self, allowed):
        return [s for s in self.catalog.schemas_for(allowed) if s["name"] == "Skill"]

    def execute(self, name, args):
        self.first = args.get("skill") if name == "Skill" else name
        self.stop.set()
        return ToolResult("停止于首次路由，未执行。")


def evaluate(output):
    cfg = Config.load(project=ROOT, stream=False, max_tokens=1024)
    cfg.cwd = Path("/benchmark")
    registry = SkillRegistry(ROOT)
    items = json.loads(Path(__file__).with_name("questions.json").read_text())
    rows = []
    for item in items:
        stop = Event()
        probe = Probe(registry, stop)
        agent = Agent(cfg, registry, probe)
        agent.cancel_event = stop
        agent.answer(item["question"])
        rows.append(dict(id=item["id"], expected=item["skill"], predicted=probe.first,
                         correct=item["skill"] == probe.first))
        output.write_text(json.dumps(rows, ensure_ascii=False, indent=2))
        print(rows[-1], flush=True)


if __name__ == "__main__":
    try:
        evaluate(Path(sys.argv[1]))
    except Exception as exc:
        sys.exit("评测中断，保留已完成的路由：" + type(exc).__name__)
