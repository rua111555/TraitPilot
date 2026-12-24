# TraitPilot 验证记录

## v0.11.0 生物学解释与个体复核

[完整验收报告](biological-review.md) · [逐模型指标和配对试验结果](biological-review.json) · [使用和复测方法](../biological-review.md)

本轮分别评估了 1,106 个公开基因集、10 组限定候选的模型盲测、三份自主运行清单和七性状历史快照。参考表一致性、统计稳健性与程序执行成功率分别报告。

## v0.10.0 历史验收

[汇报与结论](../traitpilot-briefing.md) · [自有数据清单](../../skills/gwas-pipeline/batch.md) · [试验启动器](../../benchmarks/autonomous.py) · [离线审计器](../../benchmarks/audit_autonomous.py)

| 记录 | 内容 |
|---|---|
| [猪七性状](pig.json) | 7 次调用、10 套扫描。identical_p 只比较与历史工具在同设计下的数值，overlap 和 shared_hits 比较原论文配套统计 |
| [小鼠初次验收](mouse.json)与[摘要更新后再跑](mouse-release.json) | 同一清单，独立运行。扫描表摘要一致。在线证据可能随查询时间和数据库变化 |
| [边界实验](boundary.json) | 明确设置极端阈值以触发 skip、uncertain 和零过线。只验证流程，不用作科学结论 |
| [历史七性状表](七性状.tsv)与[历史多模型表](方案比较.tsv) | 此前有人工编排的实验，含 BOLE 参数分支和事后敏感性分析。空缺单元格以 NA 表示。见[历史报告](../yang-pig-reproduction.md) |

每个 JSON 中 events 是工具各次调用的记录，utc 为该次开始时间，ok 和 next 在结束时填入。manifest 是清单文件字节的 SHA-256。heritability 为主模型估计。scans 每行代表一个性状的一种模型，sha256 是对应 scan.mlma 的摘要。记录不含个体名单、任何模型凭证或完整对话。

本轮边界试验的清单使用 Python 默认的单行 JSON 序列化，启动器之后统一改为两空格缩进。两者解析后逐字段一致。复核该次原始字节摘要时使用 `hashlib.sha256(json.dumps(boundary()).encode()).hexdigest()`。两份常规清单均使用两空格缩进。

## 怎样复跑

准备 Python、PLINK、GCTA 与模型服务，详见[环境要求](../../skills/gwas-pipeline/batch.md)。执行下方命令前进入项目根目录。真实模型调用可能产生费用。小鼠默认验收清单明确允许查询公开位点，猪和边界实验为离线注释。猪数据使用的 40 个并发进程是本机参数，换到资源有限的机器应先用 --prepare-only 生成清单并调低 threads。

1. 猪数据用 `python benchmarks/yang_pig/public_data.py` 下载校验，依赖见[数据准备说明](../../benchmarks/yang_pig/README.md)。只需要该准备步骤。新的分析不依赖 PigStudy 或旧版模型对话。
2. 小鼠数据取自 [GEMMA 示例目录](https://github.com/genetics-statistics/GEMMA/tree/master/example) 的 mouse_hs1940.bed、.bim、.fam，保留原始多表型 FAM。下方命令只取三个文件，以[已登记的 SHA-256](../../benchmarks/autonomous.py)核验。已有相同文件则复用。

```bash
source environment/gwas-batch.sh
python - <<'PY'
import hashlib
import sys
from pathlib import Path
from urllib.request import urlopen
sys.path.insert(0, "benchmarks")
from autonomous import mouse
dest = Path(".skill-agent/benchmarks/boletest")
dest.mkdir(parents=True, exist_ok=True)
url = "https://raw.githubusercontent.com/genetics-statistics/GEMMA/master/example/mouse_hs1940"
for name, expected in mouse()["sha256"].items():
    path = dest / Path(name).name
    if path.exists():
        data = path.read_bytes()
    else:
        with urlopen(url + path.suffix, timeout=90) as stream:
            data = stream.read()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("数据版本或内容不符 " + path.name)
    if not path.exists():
        with path.open("xb") as f:
            f.write(data)
PY
```

3. 分别提交一次请求。启动器只创建新文件，重跑需换一个名字。输入已准备好时，可选择任意一项独立执行。

```bash
python benchmarks/autonomous.py mouse mouseTrial01
python benchmarks/autonomous.py boundary boundaryTrial01
python benchmarks/autonomous.py pig pigTrial01
```

以上各命令会在 `.skill-agent/benchmarks/general/` 存放清单、终端记录和运行目录。核心入口相当于执行下方命令，标准输入关闭。不要对同一试验再重复提交来统计首次通过率。

```bash
python run.py --no-stream --max-turns 24 --max-seconds 10000 chat \
  -p '/gwas-run .skill-agent/benchmarks/general/mouseTrial01.json' </dev/null
```

4. 运行结束后独立审计。审计器要求单次按顺序完成，重复提交、失败和修复后续跑会被排除在首次无干预验收之外。对猪的原论文比较不需要历史工具。若本地另有旧实验结果，可在猪审计命令加 `--pig-history .skill-agent/benchmarks/yang-seven/results` 检查新旧 P 值。

```bash
d=.skill-agent/benchmarks/general
python benchmarks/audit_autonomous.py "$d/mouseTrial01.json"
python benchmarks/audit_autonomous.py "$d/boundaryTrial01.json"
python benchmarks/audit_autonomous.py "$d/pigTrial01.json"
```

## 软件测试

本轮在完整 Git 索引导出的临时目录运行，使用项目与科学计算依赖，工具路径含 PLINK、GCTA、GEMMA、Rscript 等。日志记录 1,416 项通过，耗时 98.14 秒。稀疏检出时应先导出全部已跟踪文件，确保 tests 中被隐藏的用例也参与。离线测试与上面调用真实模型的运行分开计数。

```bash
python -m pytest tests benchmarks/yang_pig/test_benchmark.py -q --disable-warnings --tb=short
```
