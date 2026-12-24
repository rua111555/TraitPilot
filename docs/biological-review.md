# 从关联信号到生物学解释

TraitPilot 在 S6 位点注释后自动写出两份复核结果。`review.md` 供阅读，`review.json` 保存逐条陈述、来源、统计回查和查询快照。[实测记录](validation/biological-review.md)包含公开基因集、历史 GWAS 和模型盲测。

## 跑已有的 GWAS

使用原来的 [GWAS 清单入口](../skills/gwas-pipeline/batch.md)，在 CLI 或 Web 输入 `/gwas-run study.json`。新任务无需改配置就会回查显著信号及现有功能证据。没有显著信号时不作功能归因。已经完成的任务仍使用原有阶段记录，换一个清单文件名可保留原结果并重新运行。

在 `study.run/annotate/<性状>/<模型>/` 查看报告，汇总见 `study.run/report/report.md`。每个模型分开检验，不能把敏感性模型当作独立重复。个体 ID、图像索引、表型值和低质量分型细节保存在本地，分享报告前应脱敏。项目的模型服务仍接收常规 GWAS 阶段摘要。

下列片段可并入清单。只保留已有文件的键。物种、组装、染色体数、表型和基因型沿用研究设计。

```json
{
  "annotation": {
    "gff": "annotation/genes.gff3.gz",
    "vcf": "genotype/calls.vcf.gz",
    "flank_bp": 50000,
    "online": false
  },
  "review": {
    "gmt": "annotation/pathways.gmt",
    "background": "annotation/tested.txt",
    "facts": "annotation/gene_facts.tsv",
    "claims": "questions.tsv",
    "trace": "phenotype/source.tsv",
    "online": false,
    "gene_online": false,
    "max_queries": 12
  }
}
```

清单中的路径相对清单目录。所有新输入都受 permission_roots 和指纹检查约束。普通分阶段 GWAS 将 `review` 放在 run.params.json 顶层，独立位点任务放在注释配置中，两个场景的资源均使用绝对路径。交互式 S6 从质控后的 bfile 与遗传力阶段对齐表型读取个体，未提供时只核对已有的位点证据。S4 并集缺少实际 LD 分组时跳过富集，不会用固定窗口伪造 LD。独立 signals.tsv 可以增加 `ld_lead` 列，每个 SNP 都必须列出同一性状内真实的先导 SNP，先导行指向自身。

## 自主检索与权限

| 配置 | 启用后发送的字段与检索逻辑 |
|---|---|
| `annotation.online` | 沿用 S6。Ensembl 检查组装、位置和等位后果，UniProt 查同物种蛋白，有公开关键词时检索 Europe PMC |
| `review.gene_online` | 仅在缺功能摘要时查 NCBI Gene，要求同一物种、唯一 Gene ID 和同名符号。缺文献线索时用显式关键词与物种查 PubMed。按证据优先级在每个性状和模型内去重，最多 `max_queries` 种请求，默认 12 |
| `review.online` | 允许将物种、基因列表以及完整背景基因标识交给 g:Profiler。已有 GMT 时优先离线。一个物种对应多个品系时需要匹配组装版本，无法唯一选择则停止在线富集 |

三个开关互相独立，均默认关闭。清单中的公开文献关键词写在各性状的 `literature_term`，单独复核写入复核配置。未经授权的项目使用本地 GMT、GFF3、QTL / eQTL 和人工核实的事实表。未知物种可使用同物种离线库。不会自动替换为人类同源基因。返回标题、PMID 和 DOI 仅用于寻找原始论文。已缓存的响应可离线重建，不说明服务数据正确或完整。

## 回查个体与稳健性

1. 按 FID 和 IID 精确连接样本，按本次表型的有效个体解码 BED。保存三组分型人数、均值和缺失数。只支持已编码为二倍体剂量的双等位标记。原生多倍体、性染色体和复杂重复测量需要另设模型。
2. 提供 VCF 后按原组装坐标、SNP 名称、等位集合和唯一 IID 比较 GT，检查 DP 和 GQ。只有唯一坐标的无名 VCF 变异可按位置匹配。重新定位到其他组装的注释不会用于原始分型回查。DP < 5 或 GQ < 20、基因型组只有一两个个体、表型绝对 z 分数 ≥ 3 均为复核提示，不能直接据此删除样本。
3. 重点个体优先看稀少分型和分型不符，再看表型偏离程度。每个位点保留最多五个本地索引，提供排除首个重点个体前后的未调整剂量斜率。清单模式下，若主峰首个重点个体为极值或有多项警示，再用相同的 GCTA MLMA、GRM 和协变量排除该个体复算原峰，核对样本量与坐标。固定阈值和 Bonferroni 沿用主分析标准，BH 只报告复算 P。该事后诊断不替代主分析，也不等于全基因组重扫。
4. 可选 `trace` 是制表符分隔的来源索引。必填 `FID IID`，可附 `image mask reference`。按 ID 回链到文件名或记录，不打开路径，不重新分割图像，也不会凭文件名推断身份。

## 基因集与背景

本地 GMT 及背景第一行分别声明物种。示例采用小鼠，实际字段以制表符分隔，基因标识大小写严格匹配。

```text
#species=mus_musculus
TERM_01	示例过程	Abc1	Def2	Ghi3
```

背景文件在物种行之后每行一个基因。GWAS 背景须包含在本次面板、组装、筛选和映射规则下有机会入选的基因，包括所有候选。不能仅用显著基因作为背景。历史清单可用下文脚本依据全体被检验标记、同一 GFF3 和相同窗口生成背景。

本地算法使用单侧超几何检验，按每组内与背景有交集的全库条目进行 BH 校正，包含与候选零重叠的条目。线上采用服务端 FDR。至少 3 个不同且可映射基因才报告结果，每个保留条目要求 q ≤ 0.05 和至少 2 个交集基因。GWAS 另需至少 3 个有候选基因的 LD 分组，保留条目至少涉及 2 个分组。这些是项目的探索性筛选条件，无法充分校正基因长度、标记密度、区域基因密集程度及多性状检验。报告中 `skipped`、`unavailable` 和 `tested` 下零条目有不同含义。

独立基因集可用一列基因名和配置 `{"species":"mus_musculus","assembly":"GRCm39","gmt":"sets.gmt","name":"example"}`。省略背景时使用本地库基因并集或在线注释域。独立基因集脚本的相对路径按配置目录解析。

```bash
python skills/gwas-gene-set-analysis/scripts/analyze.py --genes genes.txt --config set.json --out-dir set-output
python skills/gwas-gene-set-analysis/scripts/analyze.py --genes genes.txt --config set.json --out-dir set-output --verify-only
```

## 提出假说并复核

新 Skill 将科学解释拆为结构化命题。程序先筛选全组通路，再检查位点、转录本、基因、组织和性状的证据边界，按受支持的字段重写报告。原话仅归档，不会把未经核验的修饰语带入结论。没有给出额外假说时也会生成注释事实和候选基因与性状的待验证关系。

`claims` 是 TSV，每行一个命题，`trait` 与输入性状或独立基因集的 `name` 一致。下面为格式演示。

```text
trait	snp	gene	kind	value	text
height	v1	GENE1	within		该标记位于基因内
height	v1	GENE1	consequence	missense_variant	该变异被预测为错义
height	v1	GENE1	direction	up	该变异提高性状
height			pathway	TERM_01	候选集富集于这一过程
```

| kind | 核对内容 |
|---|---|
| within、near | 同一组装的基因区间或距区间的 bp 数，within 的 value 留空 |
| consequence、eqtl | 精确的后果术语或同等位同组织 eQTL，后者不能证明共定位 |
| go、function、interaction | GO 编号、匹配到的功能摘要或经核实的互作对象 |
| trait | 同物种基因与性状的证据，value 用性状名 |
| causal、direction | 不能由位置、关联、富集或基因级记录直接推出，保留为待验证假说 |
| pathway | 组级条目 ID，留空 snp 与 gene。独立基因集只接受此类命题 |

`facts` 为人工核实的同物种基因级记录，TSV 表头为 `species gene kind value decision source release record`。kind 接受 go、function、interaction、trait。decision 接受 supported、partial、refuted。冲突证据均保留，不能用一条支持覆盖反驳。该表不能作为变异因果的直接证据。机器判定仅对结构化字段负责，自由文本仍需核对语境、组织、方向和实验设计。

单独检查新假说时，用新目录保留原 S6 产物。`review.json` 配置例如 `{"claims":"/data/questions.tsv"}`。

```bash
python skills/gwas-biological-verification/scripts/verify.py --signals signals.tsv --config annotation.json --snapshot s6-output --review review.json --out-dir second-review
python skills/gwas-biological-verification/scripts/verify.py --signals signals.tsv --config annotation.json --snapshot s6-output --review review.json --out-dir second-review --verify-only
```

分阶段任务把 `--signals ... --config ... --snapshot ...` 换为 `--run-dir "$RUN_DIR"`。已完成的本地清单可独立复核，要求原清单、阶段指纹、全体过线标记的同组装 GFF3 注释完整。命令只读原分析，在新目录重建背景、回查、富集与命题报告，不重跑混合模型。

```bash
source environment/gwas-batch.sh
python benchmarks/review_manifest.py study.json same_species.gmt new-review
```
