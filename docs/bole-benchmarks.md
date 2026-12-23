# 从 BOLE 到 TraitPilot 的育种分析与位点解释

## 架构决定

保留一个负责对话、选择技能和推进任务的 Agent。把计算交给版本化脚本，把放行条件交给模型之外的校验器，把失败和复核记录交给项目级 RIS。这样可以直接沿用现有的审批、取消、后台任务、样本清单、阶段报告和恢复逻辑。每次结论都能追到一套输入文件。本次没有做单智能体与多智能体的随机对照，不能声称单智能体在所有任务上更准确。

[Wang 等的 BOLE 论文](https://doi.org/10.1016/j.jia.2026.07.011) 将对话理解、计划、管线组装和代码生成分给四个角色。关键设计是给已验证的脚本登记输入输出、参数、依赖和约束，组装时检查兼容性、补必要转换，执行时保存任务目录、日志和中间结果。只有已有模块不能覆盖时才生成定制代码。以这些职责为单位对照 TraitPilot，比按角色数量照搬更容易找出缺口。

| 分析或职责 | BOLE 论文中的做法 | TraitPilot 当前实现 |
|---|---|---|
| 意图与规划 | 解析意图、拆解依赖、选择流程 | 一个 Agent 选择 WGS、GWAS、育种或位点技能，已有结果可独立解释 |
| 格式、质控与组装 | 注册脚本、检查参数和前后格式 | 现有分型核查、表型按 ID 对齐、QC、PCA、亲缘与阶段校验，增加两项技能的输入检查 |
| 遗传力与关联 | GRM 混合模型，PLINK 线性回归和 GCTA MLMA | S1.5 估计 SNP 遗传力和区间，S2/S3 沿用 GEMMA 与 rMVP。不同实现和模型不能直接视为复现 |
| 种质评价 | ADMIXTURE 交叉验证选 K，输出祖源图 | PLINK 临时排序、LD 剪枝，比较指定 K 的误差，核验样本与祖源比例并输出 SVG |
| 基因组选择 | GBLUP、BayesA、BayesB、BayesC、BRR、BL | 同折比较六模型，报告折外相关、RMSE 和折间波动，支持分组留出及无表型预测 |
| 位点解释 | 论文验证重点是分析流程和关联信号复现 | S6 单独保存变异、基因、组织、蛋白、文献和未解析项，使用冻结响应离线复核 |

论文中的跨任务示例把 GWAS 结果送入基因组选择。若要评估预测泛化能力，在全队列先选显著 SNP 会让留出样本的表型参与选特征。这里默认从质控后标记开始，每折只在训练集做中心化、填补、去除不变标记和拟合。需要 GWAS 辅助选点时应把选点放在每个训练折内，目前没有自动做这一项。

单独一列表型无法区分加性遗传和残差。没有基因型时还需系谱、亲属设计或其他可识别的方差结构。低遗传力也不等于没有任何关联信号。项目保留原有可配置策略，默认只有 95% 区间上限低于 0.10 才自动跳过，点估计低但区间宽时保留待复核。设阈值 0 可关闭自动跳过。

### 为什么暂不拆成多个智能体

本次实测的主要问题是坐标不一致、文件不兼容、数值警告和检索混入其他物种。这些都能由程序明确检查。增加独立模型会引入交接、状态同步和重复调用成本，且两次语言模型判断可能犯相同错误。今后若文献复核需要独立上下文，可先拆出**只读证据复核**，只读冻结的记录，用同一批题比较错误放行率、漏报率、耗时和成本。WGS、GWAS、解释各自保留可独立调用的工具边界。

### RIS 能修正什么

- 开启默认的 `error_learning` 后，在首次写入或编辑不超过 1 MiB 的 Python、Bash 草稿时就预检语法。未通过时不覆盖文件，并跳过同批后续 Bash、Write、Edit。下一轮立即带上诊断和历史经验。相同操作连续三次出现同类可纠正错误会停止自动纠错。
- 阶段失败和复核由校验器发事件。项目内 SQLite 只将同目录、同阶段、同类检查且成功退出的复核记为恢复。语法修正、命令退出成功和科学结果通过分别记录。用 `/lessons` 查看。学习机制不训练模型权重，不会修改权限、降低阈值或偷偷删除样本。
- 在线查询对短暂的网络错误、限流和部分服务端错误至多尝试三次。参考组装、REF/ALT 或文件身份冲突时停止，其他等位基因的本地分子记录会被排除并标注。后台结束后的只读汇报仍不自动发起下一项计算。

## S6 如何解释一个位点

完整流程从已经通过 S4 的 `significant_snps.tsv` 开始，按性状保留各模型显著 P 值。可选 S5 提供实际 LD 上下文。S6 可以直接从 S4 运行，也可独立传入 TSV。S6 不会把固定距离窗口写成实测 LD，不会把最近基因直接指定为致因基因。完整字段和命令见 [S6 技能](../skills/gwas-functional-annotation/SKILL.md)。

| 输入条件 | 数据源和动作 | 能支持的结论 |
|---|---|---|
| 只有染色体和坐标 | 同组装 GFF3，或获准后查 [Ensembl overlap](https://rest.ensembl.org/documentation/info/overlap_region) | 基因内或与基因区间的距离，不能推断氨基酸改变 |
| 有正链双等位 SNV | 核对 [组装](https://rest.ensembl.org/documentation/info/assembly_info) 和 [VEP](https://rest.ensembl.org/documentation/info/vep_region_get) 返回的版本、位置和等位基因 | 逐转录本后果、氨基酸、影响等级。不同转录本可不同 |
| 有基因符号 | [UniProt](https://www.uniprot.org/help/api_queries) 限 taxon ID、主基因名和 reviewed | 蛋白功能和 GO，不能据此推断这个等位基因的效应方向 |
| 有公开性状词 | [Europe PMC](https://europepmc.org/RestfulWebService) 限物种词、基因和性状，优先加 rs 编号 | 区分变异关键词命中和基因关键词命中，最多列三条。检索线索仍需复读原文 |
| 有组织或本地物种资源 | 版本化 TSV 接收 QTL 区间、精确变异后果和 eQTL，检查组装、组织和等位 | 区间交叠或同变异分子关联。支持从 [FarmGTEx](https://www.farmgtex.org/open-access-data) 和 [Animal QTLdb](https://www.animalgenome.org/QTLdb/) 整理快照，未自动下载或统一这些数据库 |

默认离线。只有在允许外发查询的场景启用 online。可能发送物种、候选坐标及 ALT、标准 rs 编号、基因名和明确给出的性状词。原始样本和整张表型表不送给注释接口。对多性状运行，按性状分别提供关键词。未知物种或不支持的组装优先选离线资料。当前在线后果预测仅支持正链双等位 SNV。复杂变异应先标准化再导入本地证据。

输出包括 `evidence.json`、`candidates.tsv`、`report.md` 和 `responses.json`。优先复核匹配的分子记录或中高影响预测，其次是其他转录本后果或基因内位置，然后是邻近基因。这个顺序只是复核提示。不能把窗口交叠、同一 SNP、文献标题或单个显著 P 值解释为因果证明。正式共定位还需要区域汇总统计、变异对齐及模型假设，见 [coloc 说明](https://chr1swallace.github.io/coloc/FAQ.html)。当前未自动精细定位、共定位或判定论文结论真伪。

## 公开测试集与本次结果

### BOLE 到底公开了什么

[作者仓库](https://github.com/ChongxiaoLiang/BOLE) 检查版本为 `bdc6c57f61f8ca344c39eb94098778780207280d`。可复用材料包括 [100 道意图题和预期流程](https://github.com/ChongxiaoLiang/BOLE/tree/main/benchmark/intent_parsing)、[5 组错误处理记录](https://github.com/ChongxiaoLiang/BOLE/tree/main/benchmark/error_handling)、计时结果及[猪 GWAS 复现脚本](https://github.com/ChongxiaoLiang/BOLE/tree/main/case_reproduction)。这个快照没有完整的四智能体后端，也没有附带全部猪基因型。没有直接执行第三方评测脚本或复制未确认许可的代码。

论文在自己的 100 道意图题上报告 100/100。计时实验使用 2,238 个体。另一个复现实验对应 [Yang 等的猪研究](https://doi.org/10.1093/gigascience/giab048) 和 [GigaDB 100894](https://gigadb.org/dataset/100894)。该队列最多 2,797 个体，BOLE 比较每个性状前 100 个位点。原论文全序列变异、标签面板与计时队列应分别记录。后续完成了[猪七性状复现](yang-pig-reproduction.md)和[通用清单验证](traitpilot-briefing.md)。交互流程使用 GEMMA 或 rMVP，清单模式使用 GCTA MLMA。

### 分开考察模型、工具和生物学证据

| 真实运行项目 | 观察结果 | 解释边界 |
|---|---|---|
| BOLE 公开意图题 | 98/100。IP-036 把 QC 判断成需澄清，IP-092 把模糊请求判断为 GWAS | 打乱后每批 10 条，当前配置的模型做八类映射。未执行工具，也未区分同类不同软件，不能和 BOLE 的精确流程命中率直接排名 |
| [12 道项目题](../benchmarks/questions.json) | 真实 Agent 首次选技能 11/12，TP03 直接回答，未调技能 | 测试只开放 Skill 并在首次调用处停止。未对答案内容或全流程给分 |
| 模型纠错 | 注入一次非法 Python 草稿，第一次被拦，第二次提交的 AST 与目标一致 | 只验证一个合成案例。没有执行模型生成的代码 |
| [GEMMA 小鼠示例](https://github.com/genetics-statistics/GEMMA/tree/master/example) | 1,940 只，CD8 有效 1,410，缺表型 530。S1.5 的 SNP h² 为 0.771，95% 区间 0.718–0.815，判定 continue | PLINK 标准化 GRM，仅截距，未做原论文全模型复现。原始 12,226 条标记中 1,926 条为负坐标，按 PLINK 行为跳过，保留 10,300 条 |
| 同一小鼠数据的预测 | 按 FID 分组五折 GBLUP 折外 r=0.586，RMSE=0.812。530 只无表型个体仅预测 | FID 是分组代理，无法排除组间亲缘。预测模型按训练折中心化，与 S1.5 的 GRM 定义不同 |
| 小鼠群体结构 | 每个 FID 取首只，共 85 只，仅在演示副本清理未纳入的亲本记录，LD 剪枝后 761 个标记。K=1/2 三折误差 0.56113/0.55281 | 只比较两种 K，不能推断真实群体恰好有两个祖源 |
| [BGLR 小麦](https://cran.r-project.org/web/packages/BGLR/refman/BGLR.html) | 599 个品系、1,279 个 0/1 DArT 标记、第一环境产量，五折。GBLUP 0.4958，BayesA 0.4957，BayesB 0.4953，BayesC 0.4943，BRR 0.4958，BL 0.4926 | 均为折外 r。种子 42，各贝叶斯模型 5,000 次迭代、预热 1,000 次，未评价多链收敛。差异远小于约 0.04 的折间标准差，不能宣布赢家 |
| [猪 MC4R 对照](https://pmc.ncbi.nlm.nih.gov/articles/PMC8404348/) | Sscrofa11.1 的 rs81219178，1:160773437 G>A，实际检回 ENSSSCT00000091644 的 D298N、UniProt O97504 | [原始关联研究](https://pubmed.ncbi.nlm.nih.gov/10656927/)可核对采食量和生长性状。本次自动检索回退到同物种基因文献，不等于每篇都研究该变异 |
| [人 HBB 对照](https://www.ncbi.nlm.nih.gov/clinvar/variation/15333/) | GRCh38 的 rs334，11:5227002 T>A，实际检回 HBB、E7V 和 P68871。去掉等位基因后只报告位置 | 在线查询完成后可离线复核，不能把一条阳性对照外推为所有物种的准确率 |

运行中发现的三个问题已经纳入防护。原始小鼠 BIM 未排序且含负坐标，现按有效标记计算，剪枝前只对副本排序。BGLR 曾输出数值警告却正常退出，目前警告阻止放行并按模型设置独立种子。猪 MC4R 初次仅按基因和性状检索命中鸡的文章，现加入物种词和 rs 编号，并区分变异级、基因级线索。

真实模型初次生成 MC4R 摘要时漏写蛋白编号，还把论文标题中的并列品种误读为杂交组合。单个位点的命令现可加 `--check-summary 文件名`，从快照核对 SNP、优先候选基因、相关转录本和蛋白编号。它只检查标识是否出现。品种、效应方向、实验支持程度等自然语言判断仍须对照原始研究。另有只读评测 `python benchmarks/live_annotation.py`，使用配置的模型读取本机 `.skill-agent/benchmarks/boletest/pig_result` 中的公开对照，检查标识并允许一次补正。

## 如何重跑

从项目根目录运行。基础环境需要 Python、NumPy、SciPy、Rscript，在线查询需 httpx。S1.5 需要 PLINK 1.9。六模型和祖源是可选扩展，分别需要 [BGLR](https://cran.r-project.org/web/packages/BGLR/index.html) 和 [ADMIXTURE](https://dalexander.github.io/admixture/download.html)。本机项目隔离目录 `.skill-agent/breeding` 已放置测试用 BGLR 1.1.4、truncnorm 和 ADMIXTURE 1.4.0。它们不随 Git 分发。其他机器可将 R 包装进 r-gwas，把 ADMIXTURE 放进 PATH。

```bash
source environment/breeding.sh
python benchmarks/public_data.py --work .skill-agent/benchmarks/replay --fetch \
  --heritability --six-models --structure --online
python skills/gwas-functional-annotation/scripts/annotate.py \
  --signals benchmarks/rs81219178.tsv --config benchmarks/pig_mc4r.json \
  --out-dir .skill-agent/benchmarks/pig
```

下载使用 SHA-256 核验，来源版本改变会停止。已有原始文件时可省略 `--fetch`，去掉 `--online` 禁止访问注释接口，猪的独立示例配置明确打开了在线检索。对已生成的注释加 `--verify-only` 即可离线复核。已有本机运行结果在 `.skill-agent/benchmarks/boletest`。建议每次另建目录，保留原始快照以便比较。

以下前一条命令为离线回归，需 pytest、NumPy、SciPy 和项目依赖。后三条会调用配置中的模型，可能产生费用。只发送公开测试内容，首次路由测试带当前技能目录说明，模型产生的命令均不执行。

```bash
python -m pytest -q tests
python benchmarks/bole_intents.py .skill-agent/benchmarks/boletest/bole.zip --model-output /tmp/bole-results.json
python benchmarks/agent_routes.py /tmp/traitpilot-routes.json
python benchmarks/live_repair.py
```
