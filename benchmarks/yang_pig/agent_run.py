"""Run the repository's actual Agent against a capability-limited, public-data-only ToolSet."""
import argparse
import json
import os
from pathlib import Path
import shlex
import sys
from datetime import datetime,timezone

from study import ROOT, WORK, TRAITS, MODELS, SENSITIVITY, QUANT
sys.path.insert(0, str(ROOT))
from skill_agent.agent import Agent
from skill_agent.config import Config
from skill_agent.skills import SkillRegistry
from skill_agent.tools import Tool, ToolSet, ToolResult

ACTIONS = ["status", "audit", "prepare", "heritability", "gwas", "compare", "annotate"]
INSTRUCTIONS = """这是用户授权的独立公开复现实验。你是负责分析的 TraitPilot。用 PigStudy 工具自主选择、执行并核实各步骤，
无需让用户在终端操作。所有动作仅调用预审过的固定程序，不可执行任意命令，不触碰私有数据。需要上游证据才能进入下游。
用户已批准本次 GigaDB 100894 的全部七性状和两套方案，包括不因低遗传力改动复现队列、公开坐标的注释和已知失败的安全续算。
先读状态，选择相关技能和工具，按返回结果决定后续操作。遇失败看实际错误，在其他性状仍可开展时继续。
不能把未完成写成成功。只依赖实际工具返回。返回中文逐性状总结。"""
FIT = """本轮只完成 GWAS 部分，复现 Yang 等 giab048 和 BOLE 公开示例。七性状是 TTN、LTN、RTN、BF、LMD、LMP、TPD。
audit 核对原始 MD5、基因型/表型/协变量身份及设计。prepare 按 model 建立并核验分析面板。
archive 采用作者原始 258662 标记、其公开 pig_grm、每性状完整 cov，BF/LMD/LMP 加 qcov。
bole 采用另一个独立面板，按 BOLE 公开 PLINK 阈值做 QC 并新建 GRM，用各性状的离散 cov，作为方法对照。
两个都需要。heritability 用原始 GRM 和完整设计，调用 TraitPilot 的 gwas-heritability 估计七性状（仅需一次），
统一先做估计再执行 gwas。gwas 分别调用两套方案的 GCTA MLMA。traits 省略表示全部七个，可一次批量运行。
你无需生成脚本或审批命令。不要在本轮执行 compare/annotate，保持原文 P 值盲态，最后报告哪些实际通过及其有效 N、峰位和问题。
盲算阶段只描述当前结果，禁止评价是否复现、吻合或与原文一致。rounded_table_hits 仅代表低于近似界值的本次标记数，
strict_hits 仅代表 P < 5e-8 的数量，后者不是本论文判据。模型间的复现结论只能依据后续逐坐标配对。"""
POST = """在主分析完成后，用 compare 对照每性状论文的公开 P 值和原文前100强位点，核对全体位点、阈值、峰位及两套模型。
再用 annotate 解读主分析的各独立候选峰。主动加载 gwas-functional-annotation，按性状给出有证据的功能解释和局限。
所有七性状都要检查，traits 省略代表全部，已通过的动作不必重跑。若有失败请根据状态缩小到失败性状。"""
EXTRA = """这是看过主分析结果后增加的敏感性检验。仅 BF、LMD、LMP。先 status，使用 gwas(model=cov_only)
在不改原始面板、亲缘矩阵和离散协变量的前提下，仅去掉体重定量协变量，然后用 contrast 对照公开 P 值。
两项动作缺省 traits 均为这三个性状。请按返回的 N、峰位、前100、过线标记和最大误差逐项评价。
不能由此推断作者真实操作或改写预先指定的主分析。"""
REVIEW = """先读 status，加载 gwas-functional-annotation 并调用一次 review，默认处理七个性状。它会离线重放主分析
的 Ensembl 等响应（保留基因间预测），在 BOLE 独立 QC 面板重新做位置注释，并对照事后敏感性检验。
你需要以最后的 review 数字为准整合中文结论。不要把主分析的区域候选当峰顶基因，不能把额外敏感性分析当作预先设定的验证。
总、左、右乳头数为 TTN、LTN、RTN。BF、LMD、LMP 是 100 kg 时背膘厚、腰肌深度、瘦肉率。TPD 是每日采食时长。
分别解释主分析、BOLE 公开参数重建和三项仅去掉 qcov 的事后对照。报告七个性状对应位点和功能假说，避免声称因果。
shared_hits 是按表 1 近似阈值的共同过线标记，regions_hit 是同一标准落入原文 S7 区间的条数。
证据线索的 DOI 未经全文核读，不要将它们用作新实验结论。"""


def event(kind, **data):
    row = dict(time=datetime.now(timezone.utc).isoformat(), kind=kind, **data)
    with trace.open("a", encoding="utf-8") as f:
        print(json.dumps(row,ensure_ascii=False),file=f,flush=True)
    print(kind, str(data)[:440], flush=True)


class StudyTools(ToolSet):
    def __init__(self, registry, phase):
        super().__init__(registry,WORK,permission="auto")
        self.actions = ACTIONS[:5] if phase=="fit" else ["status","compare","annotate"]
        self.extra=phase=="sensitivity"
        if self.extra:
            self.actions=["status","gwas","contrast"]
        if phase=="review":
            self.actions=["status","review"]
        self.models=[SENSITIVITY] if self.extra else list(MODELS)
        self.traits=[t for t in TRAITS if not self.extra or t in QUANT]
        self.register_tool(Tool("PigStudy",
            "已批准的 GigaDB 100894 专用分析操作。同步返回真实结果。status 显示完成项，traits 默认全七个。"
            "prepare、gwas 和 annotate 每次处理一个 model。compare 一次同时比较两种方案，只调用一次。"
            "review 一次核验所有已完成模型。可持续调用直至当前目标完成。",
            {"type":"object","properties":{
                "action":{"type":"string","enum":self.actions},
                "model":{"type":"string","enum":self.models},
                "traits":{"type":"array","items":{"type":"string","enum":self.traits}}},
                "required":["action"],"additionalProperties":False},self.perform,always=True))

    def schemas_for(self, allowed):
        return [s for s in super().schemas_for(allowed) if s["name"] in ("PigStudy","Skill")]

    def execute(self, name, args):
        if name not in ("PigStudy","Skill"):
            return ToolResult("本次仅授权 PigStudy 与 Skill。", True)
        if name == "Skill":
            if args.get("skill") not in {"gwas-pipeline","gwas-heritability","gwas-functional-annotation",
                                          "gwas-kinship-pca","gwas-qc-filter","gwas-pheno-align"}:
                return ToolResult("请选择本次相关的 GWAS 技能。", True)
            event("skill",skill=args["skill"])
        return super().execute(name,args)

    def perform(self, args):
        action = args["action"]
        model = args.get("model",self.models[0])
        traits = args.get("traits") or self.traits
        if action not in self.actions or model not in self.models or not set(traits).issubset(self.traits):
            return ToolResult("此操作不在已授权的公开数据范围内。",True)
        argv = [sys.executable,str(Path(__file__).with_name("study.py").resolve()), action,
                "--model",model,"--traits",*traits]
        event("call",action=action,model=model,traits=traits)
        result = super().execute("Bash",{"command":shlex.join(argv),"timeout":3500})
        event("result",action=action,model=model,traits=traits,error=result.is_error,output=result.content)
        return result


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("phase",choices=["fit","post","sensitivity","review"])
    parser.add_argument("--note",default="")
    args=parser.parse_args()
    cfg=Config.load(project=ROOT,stream=False,max_tokens=5500)
    cfg.project=cfg.cwd=WORK
    cfg.max_turns=26
    cfg.error_learning=True
    cfg.parallel_tools=False
    cfg.max_seconds=10800
    registry=SkillRegistry(ROOT)
    (WORK/"agent").mkdir(exist_ok=True,parents=True)
    tag=args.phase+"-"+datetime.now().strftime("%Y%m%dT%H%M%S")
    trace=WORK/"agent"/(tag+".jsonl")
    prompt=INSTRUCTIONS+"\n"+{"fit":FIT,"post":POST,"sensitivity":EXTRA,"review":REVIEW}[args.phase]+"\n"+args.note
    event("request",text=prompt)
    agent=Agent(cfg,registry,StudyTools(registry,args.phase))
    try:
        answer=agent.answer(prompt)
        event("answer",text=answer)
        preface=("> 盲算记录。此时尚未读取原文 P 值，过线数不能解释为复现数。"
                 "复现结论以 post 阶段按坐标配对的统计为准。\n\n" if args.phase=="fit" else "")
        trace.with_suffix(".md").write_text(preface+answer,encoding="utf-8")
    except Exception as exc:
        event("interrupted",error=type(exc).__name__,status=getattr(exc,"status",None))
        raise SystemExit(1)
