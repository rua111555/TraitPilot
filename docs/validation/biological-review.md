# TraitPilot 生物学解释与个体回查验收

[配置与运行方法](../biological-review.md) · [逐模型指标及配对试验记录](biological-review.json) · [GeneAgent 论文](https://pmc.ncbi.nlm.nih.gov/articles/PMC12328209/) · [作者公开数据与代码](https://github.com/ncbi-nlp/GeneAgent/tree/88fd1adb40dce9545bde5b904ef3a628c09d747c)

## 这次验证了什么

三份清单从准备好的基因型及表型开始，均由 TraitPilot 通过 `/gwas-run` 自主调用固定阶段。七份主关联表与各自历史结果的 SHA-256 全部相同。新增检查发现猪图像 IMF 主峰对一个低质量分型个体敏感，同时保留了小鼠主峰在单个体排除后仍然显著的结果。小麦没有显著信号，报告未强行指定候选基因。

公开基因集对照中，统计校正降低了与作者参考表不一致的条目比例，同时丢失了一些原本匹配的条目。这项试验度量特定参考表中的通路一致性。它无法证明某一性状的因果基因，也不能替代专家对整份生物学解释的盲审。

## 1. 公开基因集与独立注释库

使用 GeneAgent 固定提交中的三套完整输入保留原始行序，只将基因符号送入分析。检索库为 [Enrichr 的 Reactome 2022 人类基因集](https://maayanlab.cloud/Enrichr/geneSetLibrary?mode=text&libraryName=Reactome_2022)。背景由 10,489 个库内基因构成，共 1,818 条通路。未将 GeneAgent 的标签或原库术语用于检索或排序，预测写盘后才载入参考表。

| 数据集 | 总组数 | 至少 3 个基因映射成功 | 原始 P ≤ 0.05 有候选的组数 | BH 后有保留条目的组数 |
|---|---:|---:|---:|---:|
| GO | 1,000 | 925 | 915 | 740 |
| NeST | 50 | 50 | 50 | 48 |
| MSigDB | 56 | 56 | 56 | 55 |
| 合计 | 1,106 | 1,031 | 1,021 | 843 |

两种方法都要求至少两个交集基因。校正后另要求至少三个映射基因。75 组映射不足的 GO 输入计入总数，未从分母里删除。843 组有保留通路，不能解读为 843 组回答正确。GO 和 NeST 仅统计可分析性与条目覆盖，未复现论文的 MedCPT 命名相似度。

### MSigDB 参考表一致性

在作者的 `GSEATerms/MsigDB.EnrichTerms.Allsignificant.json` 中，仅使用本地 Reactome 库也收录的 ID。按组分别取交集后累加，参考共 2,233 个「组与通路」组合。

| 方法 | 输出条目 | 匹配条目 | 输出中匹配比例 | 参考条目覆盖率 |
|---|---:|---:|---:|---:|
| 原始 P 筛选 | 6,381 | 2,195 | 34.40% | 98.30% |
| 全库 BH 校正及覆盖检查 | 3,547 | 2,155 | 60.76% | 96.51% |

输出中匹配比例提高 26.36 个百分点，同时少保留了 40 个原本匹配的条目。双方使用不同版本和背景的 Reactome 注释，参考本身也是富集程序产生的结果。不能把未匹配条目一律记为幻觉，亦不能与原论文的全部数据库术语匹配率直接横比。

### 使用当前模型的配对盲测

使用项目配置的 DSv4-flash，对 MSigDB 原序前 10 组做小样本试验。每组从原始 P 通过的条目中分别取最多 6 个通过 BH 和 6 个未通过 BH 的选项，按 ID 排序。模型只看到公开基因及候选名称，每组可选 0–5 条。没有给出检验值、分组、参考标签或检索工具。保存同一份模型初答后，用生产核验逻辑检查其结构化 pathway 命题，仅保留达到标准的原选项。最后载入作者参考表。

| 环节 | 选择数 | 与参考匹配 | 未匹配 | 匹配比例 |
|---|---:|---:|---:|---:|
| 模型初答 | 43 | 28 | 15 | 65.1% |
| 逐条核验后 | 29 | 27 | 2 | 93.1% |

撤下的 14 条中有 13 条未匹配、1 条已匹配。另有 2 条通过核验但未匹配。这个实验只评价限定候选范围内的筛选取舍。选项的构造、样本很小、每组最多 5 项和模型随机性均限制外推。不能据此声称整份报告有 93.1% 的正确率。

## 2. 真实清单自主运行

每份清单均有一次顺序完成的 status、prepare、heritability、associate、annotate、report 事件记录。额外使用 `benchmarks/audit_autonomous.py` 复核授权清单、输入和阶段摘要，并重新读取统计表。这里从既有的 PLINK 和表型文件开始，图像分割及原始测序分型沿用先前结果。

| 物种与表型 | 有效 N | 标记数 | 显著标记 | 原峰 P | 排除一个重点个体后原峰 P |
|---|---:|---:|---:|---:|---:|
| 猪，图像 IMF | 162 | 308,000 | 1 | 6.14159×10⁻⁸ | 0.001722 |
| 猪，配对图像 IMF | 161 | 308,000 | 1 | 6.63411×10⁻⁸ | 0.00174881 |
| 猪，近红外 IMF | 161 | 308,000 | 2 | 4.84103×10⁻⁸ | 0.000097188 |
| 小鼠，CD8 | 1,410 | 9,113 | 20 | 2.47166×10⁻¹⁵ | 2.67911×10⁻¹⁵ |
| 小鼠，MCH | 1,580 | 9,113 | 3 | 7.83613×10⁻⁹ | 2.18464×10⁻⁹ |
| 小麦，CC | 156 | 547 | 0 | 0.00271548 | 未触发 |
| 小麦，source_CC | 156 | 547 | 0 | 0.00523369 | 未触发 |

**猪的原始分型回查。** 图像主峰处，162 个样本的原始 VCF 与 PLINK 分型状态逐一匹配。系统检查了高影响个体，发现低测序深度、低分型质量和极端表型同时出现。事后排除该个体后，原峰未达到约 1.62×10⁻⁷ 的原阈值。该诊断没有修改主分析，也没有证明该个体分型必然错误。建议继续核对原始读段及表型。此处只发布统计摘要，个体明细、图像及本地群体的候选标识留在研究环境。

**小鼠和小麦。** 小鼠 CD8、MCH 分别回查 7 和 3 个 LD 先导位点，原峰在局部复算后仍过线。没有原始 VCF，不能判断测序质量。部分旧坐标不能唯一映射，另有在线检索预算不足的情况，保留缺口。小麦验证的是本次 547 个标记的二倍体编码面板，不表示已支持所有多倍体剂量模型。

## 3. 历史七性状与阳性对照

先核对既有猪七性状清单和所有阶段摘要，再从原先的关联、LD、GFF3 和分型结果离线重建背景及解释。使用 [g:Profiler 提供的猪注释库](https://biit.cs.ut.ee/gprofiler/static/gprofiler_full_sscrofa.name.gmt) 中的 GO、Reactome 和 WikiPathways。未将该研究的候选和背景基因提交给公开富集服务。

按照原来 100 kb 窗口映射全体被检验标记，得到 19,962 个背景基因。与背景有交集的条目共 21,104 个。7 个主模型和 3 个敏感性模型共回查 88 个模型内先导位点。9 个模型完成检验，均无满足 FDR 和跨 LD 分组要求的条目。lmp 主模型只有两个 LD 分组，跳过富集。这一步使用历史统计结果，没有重新估计七性状的 GWAS。

额外复核公开的猪 MC4R 位点 rs81219178。旧快照的输入指纹已变化，系统拒绝沿用。重新查询并重放 S6 后确认 VEP 错义预测、转录本 ENSSSCT00000091644 和 UniProt O97504。加入的因果和效应方向假说均未获支持。标题命中用于追踪文献，未将其当作独立验证。

## 4. 运行中发现的问题与处理

- MSigDB 有一行在引号前带额外空格，修正 CSV 解析后完整保留 56 组。
- 同一物种可能对应多个品系，查询前先匹配学名，若不唯一再核对组装。仍不唯一则转为未解析。
- 模型首次回答因 2,048 令牌上限被截断。基准拒绝不完整结果，增加预算后完整返回 10 题。
- 项目级自动审批拒绝把历史候选基因及背景发送到公共服务。改为下载预先计算好的物种注释，在本地计算。
- 当前主机未将 GEMMA 加入默认 PATH，且系统未安装默认区域设置，导致 Bash 警告混入工具输出。补齐命令路径，使用 C 区域设置与 Python UTF-8 后，对 v0.11.0 发布文件执行 `python -m pytest -q tests benchmarks/yang_pig/test_benchmark.py`，共 1,474 项通过，其中包括新增的 8 项回归测试。为避免本机稀疏检出遗漏测试，使用独立目录展开待发布的完整 Git 文件树。

还直接验证了人类 NeST 示例基因集的 g:Profiler 实时查询及离线重建，以及人类 ERBB2 的 NCBI Gene 匹配和 PubMed 文献线索回放。未进行所有物种和每个网络接口组合的穷举测试。

## 5. 复测

使用项目科学计算环境。其中 geneagent_live.py 运行模型基准，需已配置的模型服务。模型输出冻结在试验目录，使用新目录可重新请求模型。

```bash
git clone https://github.com/ncbi-nlp/GeneAgent.git /tmp/GeneAgent
git -C /tmp/GeneAgent checkout 88fd1adb40dce9545bde5b904ef3a628c09d747c
curl -fLsS 'https://maayanlab.cloud/Enrichr/geneSetLibrary?mode=text&libraryName=Reactome_2022' -o /tmp/reactome.gmt
python benchmarks/geneagent.py /tmp/GeneAgent /tmp/reactome.gmt /tmp/gene-benchmark
python benchmarks/geneagent_live.py /tmp/GeneAgent /tmp/reactome.gmt /tmp/gene-model
python -m pytest -q tests/test_biological_review.py
```

人类 GMT 的 SHA-256 见指标 JSON。历史猪库下载文件 SHA-256 为 `bb8449f0d2ffe8ef43d9605f08cda954d6d8756fcdcf9bd8f64fa39dd6eaf9f3`。下载版本变化时需重新记录，不应强求指标完全相同。

```bash
source environment/gwas-batch.sh
curl -fLsS 'https://biit.cs.ut.ee/gprofiler/static/gprofiler_full_sscrofa.name.gmt' -o /tmp/public_pig.gmt
( echo '#species=sus_scrofa' && grep -E '^(GO|REAC|WP):' /tmp/public_pig.gmt ) > /tmp/pig.gmt
python benchmarks/review_manifest.py .skill-agent/benchmarks/general/pigSeven.json /tmp/pig.gmt /tmp/seven-review
```

历史面板和个体数据按本地权限保存。公开复测所需的基因集、基准脚本与汇总指标不依赖这些私有文件。
