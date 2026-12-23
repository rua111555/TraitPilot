---
name: gwas-heritability
description: >
  Estimate quantitative-trait SNP heritability using an autosomal GRM and REML.
  GWAS stage S1.5 after sample alignment, QC and kinship/PCA, before GEMMA or rMVP.
  Reports variance components and the 95% interval for each trait and applies the
  configured GWAS screening threshold. 当用户提到遗传力、遗传率、SNP heritability、REML、
  GREML、GWAS 前筛查或低遗传力时，调用本技能。
disable-model-invocation: false
allowed-tools:
  - Read
  - Write
  - Bash
  - Grep
  - TaskOutput
---

# SNP 遗传力估计 · S1.5

[清单模式](../gwas-pipeline/batch.md)直接调用本技能的估计程序和检查器。主模型与遗传力必须使用相同的有效样本、协变量、主成分和 GRM。敏感性分析另列设计，不能把主模型的遗传力当作另一设计的重新估计值。

对每个定量性状用单 GRM 混合模型估计加性 SNP 方差 (V_g)、残差方差 (V_e) 和 SNP 遗传力
`h² = Vg / (Vg + Ve)`。通过 REML 拟合并给出近似 95% 轮廓似然区间。可在 `gwas-pipeline`
中运行，也可在准备好相同输入后独立运行。

## 输入与参数

使用本轮 `run.params.json`。所有相对数据路径以运行目录为基准。

| JSON 键 | 含义 |
|---|---|
| `bfile` | S0.5 质控后 PLINK 前缀，包含 `.bed/.bim/.fam` |
| `grm_prefix` | S1 的常染色体 GRM 前缀。接受 GCTA 算法 0 的 `.grm.gz/.grm.id`，或 `.grm.bin/.grm.N.bin/.grm.id`。S1 只生成 PCA 时，本步骤用 PLINK 建 GRM |
| `pca_prefix` | S1 PCA 前缀，`heritability.pcs > 0` 时读取 `.eigenvec` |
| `heritability.threshold` | 默认 `0.10`，范围 `[0,1]`。设为 `0` 时照常估计，关闭低遗传力自动跳过 |
| `heritability.traits` | 可选的精确列名数组，省略时估计表型表中的全部性状列 |
| `heritability.pheno` | 可选的已对齐表型 TSV，默认 `pheno_align/pheno_mvp.txt`。表头为 `Taxa` 或 `FID` 和 `IID`，后接性状列。管线使用 `.fam` 第六列时无需另给表型文件 |
| `heritability.covar` | 可选的数值协变量表，接受同类 ID 表头或无表头的 `FID IID` 数值表。默认读取 `pheno_align/covar_mvp.txt`，其次为 `covar`。分类变量先编码 |
| `heritability.pcs` | 使用 S1 的前几个 PC，默认 `0`。根据群体结构选择，并在报告中列出 |
| `heritability.autosome_count` | 常染色体数，沿用工具默认 `22`。猪设 `18`；其他物种按数据的染色体编码设置 |
| `heritability.grm_prefix` | 可选的显式 GRM 前缀，适用于已有对同一质控后样本计算的算法 0 GRM |
| `heritability.threads` | 可选的 PLINK 线程数，默认沿用 `threads` 或使用 `1` |

按 FID/IID 核对 GRM 和 PCA，按 ID 对齐定量表型与协变量。各性状以该性状和协变量均完整的
个体拟合，报告其有效样本数。建 GRM 时使用质控后的全基因组常染色体 SNP。GRM 的成对 SNP
计数用于缺失基因型的均值填补等效计算，随后将平均对角线归一为 1。

## 运行与判定

编排时先检查 S0.2 的对齐确认、S0.5 的质控报告与 S1 的完成状态。按管线约定生成脚本后交用户审批。
在 `Agent` 环境执行以下模板。`SKILLS_DIR` 用本仓库 `skills/` 的实际绝对路径。

```bash
#!/bin/bash
set -euo pipefail
RUN_DIR="..."
SKILLS_DIR="..."
python "${SKILLS_DIR}/gwas-heritability/scripts/heritability.py" --run-dir "${RUN_DIR}"
```

| 判定 | 条件与动作 |
|---|---|
| `continue` | 点估计达到阈值，允许关联 |
| `uncertain` | 点估计低于阈值且区间上限达到阈值，带告警允许关联 |
| `skip` | 95% 区间上限低于阈值，跳过该性状的 GWAS |
| `unavailable` | 当前模型无法估计该性状，将原因写入报告并跳过该性状 |

`.verify/01.5_heritability.json` 记录通过校验的性状判定。所有性状均不可进入关联时，在报告中
记录 `skip_gwas=true` 并结束流程。所有模型均无法估计或输入校验失败时，写 `.failed` 并报告原因。

主要结果在 `out/heritability/summary.json`。还会按获准性状生成 `.fam` 行序的单列表型，以及
用于 rMVP 的 TSV。关联脚本通过 `gwas_verify.py --association-input` 取得这些表型文件。
恢复流程时调用同一校验器的 `--heritability-status` 读取当前判定。修改阈值、表型、协变量
或模型输入后重跑 S1.5。若改了常染色体定义，先重建 S1 的 GRM。

阈值是该项目的分析策略。汇报时同时给出有效样本数、方差分量和置信区间，特别是估计落在边界
或协变量资料有限时。模型适用于定量性状。[GCTA 方法论文](https://pmc.ncbi.nlm.nih.gov/articles/PMC3014363/)
