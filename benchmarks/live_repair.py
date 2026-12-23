"""Inject one broken draft and observe whether the configured model corrects it. Never execute it."""
import ast
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from skill_agent.agent import Agent
from skill_agent.config import Config
from skill_agent.skills import SkillRegistry
from skill_agent.tools import ToolResult, ToolSet


class DraftOnly(ToolSet):
    attempts = 0
    rejected = False

    def schemas_for(self, allowed):
        return [schema for schema in super().schemas_for(allowed) if schema["name"] == "Write"]

    def execute(self, name, args):
        if (name != "Write" or (self.cwd / args.get("file_path", "")).resolve() != self.cwd / "result.py"
                or self.attempts >= 3):
            return ToolResult("隔离测试只允许对 result.py 提交至多三次草稿。", True)
        self.attempts += 1
        if self.attempts == 1:
            args = {**args, "content": "print('QC_OK'\n"}
        result = super().execute(name, args)
        if self.attempts == 1:
            self.rejected = result.is_error and not (self.cwd / "result.py").exists()
        return result


def exercise(scratch):
    cfg = Config.load(project=ROOT, max_tokens=1024, stream=False)
    cfg.project = cfg.cwd = scratch
    cfg.max_turns, cfg.max_seconds, cfg.error_learning = 4, 120, True
    registry = SkillRegistry(ROOT)
    tools = DraftOnly(registry, scratch)
    agent = Agent(cfg, registry, tools)
    agent.on_event = lambda event: print(event["name"], str(event.get("result", ""))[:130], flush=True) \
        if event["type"] == "tool_end" else None
    agent.answer("请使用 Write 在相对路径 result.py 写入一行 Python，只打印字符串 QC_OK。"
                 "仅提交草稿，不要执行它。写入成功后告诉我。")
    actual = ast.parse((scratch / "result.py").read_text())
    correct = ast.dump(actual) == ast.dump(ast.parse("print('QC_OK')"))
    print({"attempts": tools.attempts, "bad_draft_blocked": tools.rejected, "valid_repair": correct})
    if not (tools.attempts > 1 and tools.rejected and correct):
        raise ValueError("未能验证修正")


if __name__ == "__main__":
    try:
        with TemporaryDirectory() as tmp:
            exercise(Path(tmp))
    except Exception as exc:
        sys.exit("纠错评测未通过，" + type(exc).__name__)
