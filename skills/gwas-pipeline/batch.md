# 用一份清单运行多性状 GWAS

新清单的 annotate 自动回查各 LD 先导位点及个体表型，并输出可离线复核的生物学陈述。使用 [review 配置](../../docs/biological-review.md) 指定同物种 GMT、背景、表型来源和待验证假说。原始分型回查沿用 `annotation.vcf`。新增联网开关默认关闭。已有已完成清单保留原报告，需新清单文件名才能重新执行新步骤。

适用于已经具备 PLINK 1 二进制面板、明确物种与数量性状定义的研究。清单负责表达研究设计。模型读取本轮状态并逐次选择下一阶段，固定程序核验统计结果。只有用户直接发出 `/gwas-run 清单路径` 才启用，完成或中止即失效。普通对话可辅助整理清单，保持原审批规则。只有 VCF 时先按 S0 转换。样本别名和模糊对应先按 S0.2 查清。二分类、生存结局、多等位基因、性染色体、复杂重复测量设计需另定模型。

## 开始前

在项目根目录使用已经配置好模型的 Linux 环境。除项目依赖外，启动 Agent 的 Python 还要能导入下面的科学计算包。PLINK 1.9 和 GCTA 需在 PATH，实测 GCTA 1.95.4。工具接收的参数和日志格式须兼容。按[环境说明](../../environment/README.md)安装，或把已核验的可执行文件放在本机 `.skill-agent/bin/`。脚本只给当前会话补充搜索路径，不安装软件。启动 Web 前也可先 source。

```bash
python -m pip install -r requirements.txt
python -m pip install numpy pandas scipy 'matplotlib>=3.6'
source environment/gwas-batch.sh
python run.py --no-stream --max-turns 24 --max-seconds 10000 chat -p '/gwas-run study.json'
```

所有相对输入路径以清单目录为基准。项目外的数据目录在启动前加入 `config.json` 顶层的 `permission_roots`，仅授权所需目录。路径、命令策略、超时和模型预算仍有效。单次阶段执行上限 3600 秒，可用原请求续跑已验证分片。模型服务会收到各阶段摘要，公开注释接口另行授权。敏感分析应选择获准的模型服务。

## 换数据要改什么

下例假定同一张有表头的表型表包含两个数量性状。第一、二列均为 FID 和 IID，分类协变量和连续协变量可以来自同一张表。字段值是演示，须按本研究确认。

```json
{
  "species": "mus_musculus",
  "assembly": "GRCm39",
  "autosomes": 19,
  "bfile": "data/cohort",
  "traits": {
    "weight": {
      "pheno": "data/phenotypes.tsv",
      "covar": {"path": "data/design.tsv", "columns": ["sex", "batch"]},
      "qcovar": {"path": "data/design.tsv", "columns": ["age"]}
    },
    "length": {"pheno": "data/phenotypes.tsv", "column": "body_length"}
  },
  "allow_missing": true,
  "missing": ["-9"],
  "qc": {"maf": 0.01, "geno": 0.1},
  "pcs": 0,
  "h2_threshold": 0.1,
  "significance": {"bonferroni": 0.05},
  "threads": 4,
  "shards": 4,
  "annotation": {"gff": "data/genes.gff3.gz", "flank_bp": 50000}
}
```

| 项目 | 约定与检查 |
|---|---|
| 分型、表型 | bfile 不带扩展名。BED 为 SNP-major，BIM 的标记 ID 和常染色体坐标应唯一。表格用空白分隔，ID 以文本保留前导零。pheno 默认选择与性状同名的列。无表头用 `"pheno":{"path":"t.phe","header":false},"column":3`。表型直接在 FAM 时改用 `"fam_column":6`，可指向扩展 FAM。列号从 1 开始，含 FID、IID。 |
| 缺失与协变量 | 默认拒绝样本不齐。明确设置 allow_missing 后按每个性状表型及所用协变量的完整记录拟合，写出排除名单。空白分隔文件中缺失要写占位符，默认识别 NA、NaN、nan 和点。FAM 表型自动识别 -9，其他表须声明自定义码。covar 为分类，qcovar 为连续，省略 columns 时用 ID 外的所有列。无表头用整数列号。设计不满秩、重复 ID、无变异会阻止分析。 |
| GRM 与结构 | 可用 maf、geno、mind、hwe 过滤，按 PLINK 标准化方法建 GRM。pcs 指加入的主成分数。使用 `"grm":"data/kinship"` 时需已有 .grm.id、.grm.bin、.grm.N.bin，不能同时再做 QC，须确认原矩阵与面板来源一致。 |
| 遗传力 | 与原 S1.5 共用 REML 和检查器。只有 95% 区间上限低于阈值才跳过，区间跨阈值保留并标为不确定。阈值 0 表示保留所有可估计性状。估计失败须先核查原因。 |
| 模型与阈值 | 主模型使用 GCTA MLMA。可选择全局 `{"p":0.00001}` 或 `{"bh":0.05}` 替代默认 Bonferroni，单性状 p 优先。BH 与 fdrtool 的 q 值算法不同。设置 `"sensitivity":"omit_quantitative"` 仅对含 qcovar 的性状加跑去除全部连续协变量的模型，保持样本、分类项和 PC。不要看完结果再把敏感性模型当成主分析。 |
| 并行与 LD | threads 限制跨性状并发，shards 为每个扫描的标记分片数。核对样本数、标记顺序、坐标、重复哨兵统计值。LD 在性状的有效样本中按 P 从小到大贪心分组，1 Mb 内成对有效剂量相关平方 ≥ 0.2。它与条件独立信号、精细定位及交互 S5 的区块划分不同。 |
| 结果对照 | 在某一性状下加 `"reference":{"path":"published.tsv","species":"mus_musculus","assembly":"GRCm39","chrom":"CHR","pos":"BP","p":"P"}`。无表头需加 header=false 并填整数列号。仅在关联和注释完成后读取参考结果，按同一组装下的染色体和位置比较 P 值、全表 −log10(P) 相关、前 100 交集和共同过线数。没有等位对齐就不比较效应方向。 |

## 位点解释与资料获取

默认离线。按[位点技能](../gwas-functional-annotation/SKILL.md)准备同版本 gff、assembly_report、vcf、evidence、tissue。已知组装且只有位置时可给出区域候选。确认面板为正链才可设 `forward_strand` 为 true，联网核验参考碱基后再查 VEP。只有位置或无法核实等位时不得声称蛋白后果。

未知组装填 `"assembly":"unknown"` 并省略 annotation，保留统计结论。若允许公开查询，可显式设置 `"annotation":{"online":true,"remap_by_rsid":true,"assembly":"GRCm39","max_leads":4,"max_queries":26}`。先按 rsID 核对同染色体、唯一正链坐标和等位集合，再在目标组装注释。该步骤不改写原始扫描坐标，不推断效应方向。不能成功映射的峰单列。max_leads 和 max_queries 分别限定每个性状每个模型优先解释的 LD 代表数与在线查询数，默认 5 和 40。可在性状内指定公开 literature_term。联网会向 Ensembl、UniProt、Europe PMC 提交必要的公开变异、基因、物种和性状检索词。

数据准备在提交清单之前完成。HTTPS 公开大文件可用 `python skills/gwas-pipeline/scripts/fetch_public.py --url URL --size 字节数 --checksum 发布方校验和 --dest 输出文件` 分段下载并校验。可在清单顶层用 `sha256` 对象把参与拟合与注释的文件路径映射到预先核实的 SHA-256。禁止用未核实的下载地址或在脚本中写入凭证。

## 验收、恢复与失败

- `study.run/identity.json` 绑定清单和输入，`.events.jsonl` 记录调用，`.stages/` 保存阶段输出摘要。重发相同请求会重新校验再恢复，不能跳过失败阶段。设计、输入或结果改变时换清单文件名，保留旧证据。
- 第一站查 `prepare/summary.json` 和各性状的 `excluded.tsv`。最终查 `report/report.md`、`metrics.tsv`、`summary.json` 和图表。分型统计在 `associate/`，LD 与 S6 快照在 `annotate/`，参考配对表在 `compare/`。没有显著位点也要检查图表及模型校准。
- 只有收到 complete=true 且有最终凭据才算完成。缺少工具、组装冲突、样本不一致等须修正后再运行，不能靠调低门槛解决。不要将含样本 ID 的运行目录上传到公共仓库。
- [真实模型测试入口](../../benchmarks/autonomous.py)只负责创建两份公开示例清单和提交单条请求。生产运行不依赖该文件。完整对照见[汇报材料](../../docs/traitpilot-briefing.md)。
