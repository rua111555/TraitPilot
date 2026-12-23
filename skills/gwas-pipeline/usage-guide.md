---
name: gwas-pipeline
usage: |
  全基因组关联分析（GWAS）编排 skill 的使用指南。包含一次典型跑法的端到端示例、
  每个阶段的输入前置条件、常见配置调整，以及运行前后的检查清单。
---

# GWAS Pipeline — Usage Guide

## 典型调用

```bash
/gwas-pipeline --vcf COHORT.new.snp.filter.vcf.gz \
               --prefix cohort \
               --pheno imf_phenotype_gwas_plink.txt \
               --covar c.txt --autosome-count 18 --heritability-threshold 0.10
```

LLM 接到该请求后逐阶段执行，每阶段：
1. 调用对应子 skill（读其 SKILL.md）
2. 依据 `run.params.json` 生成该阶段脚本
3. 展示给用户 → 审批 → 后台执行 → 查 `.done` **与 `.verify/<stage>.json`**。
   S1.5 完成后按性状判定推进。全部性状跳过时，流程在这里结束。

## 分析方案

把以下任一示例作为 `run.params.json` 的 `analysis_plan` 值。先与用户核对目的和实际可用输入，不根据结果挑方案。所有前缀、文件和工作目录使用绝对路径。

独立研究示例，所有符合条件的样本，先验选择两种方法和三个 PC：

```json
{"mode":"independent","role":"primary","models":["GEMMA","MLM"],"pcs":3,"covariates":[],"threshold":"bonferroni"}
```

论文对照示例，论文要求两个额外固定效应，但当前只有 PC。若样本名单仅来自历史记录，不填写 `paper.sample_file`：

```json
{"mode":"replication","role":"sensitivity","reason":"仅有历史名单和主成分，缺逐个体的固定效应记录",
 "models":["MLM"],"pcs":5,"covariates":[],"threshold":"bonferroni",
 "paper":{"source":"论文题名或 DOI，替换为真实来源","n_samples":161,"models":["MLM"],"pcs":5,"covariates":["sex","live_weight"]}}
```

- 数值均为示例。论文有可靠名单时用 `paper.sample_file` 指定无表头的 FID IID 两列表；论文阈值明确才写 `paper.threshold`。缺名单或阈值、样本/模型/协变量/PC 不符均记 `partial`。`reason` 用于记录缺失或筛选依据，不替代批准名单。`input_bfile` 指向筛选前全队列；只拿到外部 bfile 时只能核对所提供的队列。
- `models` 可选 `GEMMA`、`GLM`、`MLM`、`FarmCPU`，只启动所选阶段。`pcs` 是关联用的 S1 前几个 PC，独立于 `heritability.pcs`。实际 `covariates` 只填写有数值记录的列，默认读取 `pheno_align/covar_mvp.txt`，或指定方案内的 `covar_file`。分类编码需事先确认；缺样、缺值、常量、重复 ID 先处理再跑。
- S2/S3 的 `--association-input` 同时生成 `out/analysis/<stage>.tsv` 和同名 JSON，记录实际输入、每个性状有效 N、方案差异。收尾继续传同一 `--design-file`。GEMMA 每个性状独立运行目录，避免同阶段报告覆盖。S4 的 `significance_sources` 要含每个性状的全部预定模型；`bonferroni` 时各项省略 `threshold`，固定数值时每项填相同的预设阈值。旧任务可用原脚本复核，不能以新身份复用旧关联结果。

S1.5 通过后、提交关联脚本审批前，只读预览本轮实际样本数、固定效应、PC 和差异。`--stage` 用拟运行的 `03_mvp` 或 `02_gemma`，`--trait` 用获准性状名。预览不生成矩阵，不使旧结果失效。

```bash
python "$VERIFIER" --run-dir "$RUN_DIR" --stage 03_mvp --trait IMF --analysis-plan-status
```

## 输入前置条件

| 输入 | 说明 | 缺省行为 |
|------|------|---------|
| 过滤后 VCF | `*.snp.filter.vcf.gz`（来自 WGS 过滤管线） | 从 VCF 起步时必填。独立外部 bfile 不具备原始 DP/GQ 证据 |
| 表型 | `FID IID trait`（可来自 `phenotype-extract` 的 GWAS 格式） | 用 `.fam` 第 6 列 |
| 协变量 | `Taxa` 或 `FID IID` 加有列名的固定效应数值列，按 ID 对齐 | 无固定效应时 `covariates: []` |

## 数据流（阶段依赖链）

```
VCF → S0 格式转换 → S0.2 表型对齐 → S0.5 质控 → S1 亲缘/PCA → S1.5 SNP 遗传力
                                                                  ├─ 无获准性状 → 结束
                                                                  └─ 获准性状 → S2 GEMMA / S3 rMVP
                                                                                      ↓
                                                                       S4 可视化 → S5 区域与候选基因
```

## 每阶段脚本要点速查

| 阶段 | 脚本 | 关键命令 | 输出 |
|------|------|---------|------|
| S0 | `00_format_convert.sh` | `mask_zero_depth.sh gwas` → PLINK → 与原始 VCF 核对缺失分型 | `.bed/.bim/.fam` 和分型质量报告 |
| S0.5 | `00.5_qc_filter.sh` | `plink --missing/--freq` + `-geno 0.2 -maf 0.01 -hwe 1e-6 --make-bed` | `.bed` |
| S1 | `01_kinship_pca.sh` | `gcta64 --make-grm-gz` → R 补对称+热图 → `--pca 10` → R 散点 | `.grm.gz` + `.kinship.txt` + `.eigenvec` |
| S1.5 | `01.5_heritability.sh` | `heritability.py --run-dir …`，以 GRM 拟合 REML 并按性状筛查 | `out/heritability/summary.json` + 获准表型文件 |
| S2 | `02_gemma.sh` | `gemma -gk 2` → 重命名 `.sXX.txt` → `-k -c -lmm 4` | `output/{p}_GWAS.assoc.txt` |
| S3 | `03_mvp.sh` | `MVP.Data` → `attach.big.matrix` → `MVP(method=c(GLM,MLM,FarmCPU))` | `{trait}.{method}.csv` |
| S4 | `04_visualize.sh` | `CMplot/MVP.Report` + P 阈值过滤 + `plink --extract` | `.pdf/.jpg` + `Sig.*.txt` |
| S5 | `05_ld_block.sh` | `LDBlockShow -InGWAS -InGFF` + `ShowLDSVG` + `Haploview` | `.svg/.png` + Block |
| S6 | `06_functional_annotation.sh` | `gwas-functional-annotation/scripts/annotate.py --run-dir "$RUN_DIR"` 再走统一门禁 | `out/annotation/` 下的证据、快照、表格与报告 |

> 8 个数据阶段在写 `.done` 前由 `skills/gwas-pipeline/scripts/gwas_verify.py` 校验。
> 门禁失败时脚本写 `.failed` 而不写 `.done`，编排层据此停止推进；报告落在
> `{RUN_DIR}/.verify/<stage>.json`。回退路径（例如没有 gcta64、只跑 `plink --pca`）
> 未产出 GRM 时，S1.5 可用 PLINK 从质控后 SNP 生成 GRM。

## 常见配置调整

- **过滤条件**：`--filter "geno=0.1 maf=0.05 hwe=1e-6"`（更严格）；小样本 `maf=0.05`
- **遗传力筛查**：默认 `--heritability-threshold 0.10`，95% 区间上限低于阈值才跳过。点估计较低但区间仍跨阈值时带告警继续。设 `0` 可关闭自动跳过。`--heritability-pcs` 选择纳入的主成分数。
- **显著性阈值**：以方案为准，默认各模型分别按 `0.05 / 有效 P 值数`，作图线与汇总保持一致。
- **候选区域**：`--chr 7 --region 28253019:30637296` 触发 S4 区域提取 + S5 LD block
- **只跑一部分阶段**：如 `--skip-gemma` 只跑 rMVP；或直接调用子 skill（`/gwas-gemma`）

## ⚠️ 运行前/后检查清单

```bash
# 运行前
command -v plink bcftools tabix Rscript gcta64 gemma   # 工具齐备（缺失则提示安装/路径）
Rscript -e 'library(rMVP); library(CMplot)'            # R 包可用

# 每阶段后
cat {RUN_DIR}/.verify/{stage}.json                       # 门禁报告：pass / hard_failures / warnings
ls -l {stage 输出}                                       # 输出存在非空
wc -l < bfile.bim                                       # 位点数符合预期
head -1 output/{PREFIX}_GWAS.assoc.txt                  # GEMMA 结果表头正确
```

## 与 wgs-expressive-pipeline 配合

- 输入 VCF 通常来自 WGS 管线的 S5 过滤产物（`{prefix}.snp.filter.vcf.gz`）
- 表型可由 `phenotype-extract` 预提取（IMF 等），输出格式直接可读
- 两者可串联：`WGS 管线` → `GWAS 管线`（同项目前缀对齐即可）
