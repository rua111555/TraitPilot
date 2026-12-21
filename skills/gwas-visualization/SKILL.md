---
name: gwas-visualization
description: >
  Visualize GWAS results and extract significant SNPs. Load rMVP/GEMMA result
  tables (P column identified by name), draw Manhattan (m), density (d), QQ (q) and circular
  (c) plots with CMplot / MVP.Report, apply significance thresholds (0.05/n
  Bonferroni), filter significant SNPs (by chrom, region, and P), and export the
  significant SNP list + region genotypes for downstream LD / haplotype analysis.
  Stage 4 of the GWAS pipeline. Called by the orchestration skill (gwas-pipeline).
  当用户提到 曼哈顿图、QQ图、CMplot、MVP.Report、显著位点、阈值、圈图、GWAS 作图 — match this skill.
allowed-tools:
  - Read
  - Write
  - Bash
  - Grep
---

# GWAS 结果可视化 + 显著位点提取 — Stage S4

把 GEMMA / rMVP 的关联结果画成曼哈顿图、QQ 图、密度图、圈图，并据此**提取标记
显著位点 + 区域基因型**，供 S5 LD block 与候选基因分析。

**由编排 skill 调用**（`gwas-pipeline` 的 S4），也可独立使用。

## 输入

| 来源 | 说明 |
|------|------|
| `${TRAIT}.{GLM|MLM|FarmCPU}.csv` | rMVP 结果（P 列名 = `<trait>.<method>`） |
| `output/{PREFIX}_GWAS.assoc.txt` | GEMMA 结果（`p_wald` 列） |
| `{bfile}.{bed,bim,fam}` | 过滤后 bfile（提取位点基因型用） |

## 输出

| 文件 | 说明 |
|------|------|
| `.pdf` / `.jpg` 图像 | Manhattan / QQ / 密度 / 圈图 |
| `{TRAIT}.sig.txt` / `Sig.*.txt` | 显著 SNP 列表（P < 阈值） |
| `{TRAIT}.region.genotype` | 候选区域基因型（plink `--recode`） |

## 解读：P 值取哪一列

- rMVP CSV 的 P 值**按列名取**（列名是 `<trait>.<method>`，实测在第 9 列）：
  `pcol <- setdiff(names(dat), c("SNP","CHROM","POS","A1","A2","MAF","Effect","SE"))[1]`，
  再 `dat[, c("SNP","CHROM","POS", pcol)]`。
  ⚠️ 老文档写死「第 8 列 = P」：真实产物第 8 列是 **SE**，按位置取会把标准误当 P 画图。
- GEMMA assoc.txt：`p_wald` / `p_lrt` / `p_score` 均可
- 多性状比较时 cbind 各性状的 P 列制造 `newdata`

## 核心命令

### 1. 读取结果（rMVP；多性状合并示例）

```r
library(rMVP)
library(CMplot)
dat1  <- read.csv("Last.FarmCPU.csv",     head = TRUE)
dat2  <- read.csv("Mid.FarmCPU.csv",      head = TRUE)
dat3  <- read.csv("Shoulder.FarmCPU.csv", head = TRUE)
# P 值列按列名取（实测列名 <trait>.<method>；第 8 列是 SE，不是 P）
pcol <- function(d) setdiff(names(d),
    c("SNP","CHROM","POS","A1","A2","MAF","Effect","SE"))[1]
newdat1 <- dat1[, c("SNP", "CHROM", "POS", pcol(dat1))]
newdat2 <- dat2[, c("SNP", "CHROM", "POS", pcol(dat2))]
newdat3 <- dat3[, c("SNP", "CHROM", "POS", pcol(dat3))]
df  <- cbind(newdat1, newdat2, newdat3)   # SNP CHR POS P1 P2 P3 ...
data <- df[, c(1, 2, 3, 12, 4, 8)]        # 重排为 SNP CHR POS(P3) P1 P2
```

### 2. 曼哈顿图 / QQ图 / 密度图

```r
# —— 曼哈顿（单性状；threshold 给显著性线）——
CMplot(data, plot.type = "m", LOG10 = TRUE, threshold = NULL,
       chr.labels = paste(c(1:18, "X"), sep = ""),
       file = "pdf", file.output = TRUE, verbose = TRUE)
CMplot(data, plot.type = "m", LOG10 = TRUE, threshold = 3.92e-9,
       chr.labels = paste(c(1:18, "X"), sep = ""),
       file = "jpg", file.output = TRUE, verbose = TRUE)

# —— QQ 图 ——
CMplot(data, plot.type = "q", conf.int.col = NULL, box = TRUE,
       file = "pdf", file.output = TRUE, verbose = TRUE)

# —— 密度图（全基因组标记密度）——
CMplot(data, plot.type = "d", bin.size = 1e6,
       chr.den.col = c("darkgreen", "yellow", "red"),
       chr.labels = paste(c(1:18, "X"), sep = ""),
       file = "pdf", file.output = TRUE, verbose = TRUE)
```

### 3. MVP.Report 高级图（圈图 / 多轨 QQ）

```r
# —— 圈图（circular）——
MVP.Report(data, plot.type = "c", r = 0.4, col = c("grey30", "grey60"),
    chr.labels = paste("Chr", c(1:18, "X"), sep = ""),
    threshold = c(1e-8, 1e-6), cir.chr.h = 1.5, amplify = TRUE,
    threshold.lty = c(1, 2), threshold.col = c("red", "blue"),
    signal.line = 1, signal.col = c("red", "green"),
    chr.den.col = c("darkgreen", "yellow", "red"), bin.size = 1e6,
    outward = FALSE, file.type = "pdf", memo = "", dpi = 200)

# —— 多轨 QQ（multi-trait）——
MVP.Report(data, plot.type = "q", col = c("dodgerblue1", "olivedrab3", "darkgoldenrod1"),
    threshold = 3.92e-9, signal.pch = 19, signal.cex = 1.5, signal.col = "red",
    box = FALSE, conf.int = TRUE, multracks = TRUE,
    file.type = "pdf", memo = "", dpi = 200)
```

### 4. 显著性阈值

```r
# Bonferroni：0.05 / 有效独立标记数（常见 1e-6 ~ 1e-8 区间）
# 以本测试数据集约 12.7 万位点为例 → 0.05 / 127000 ≈ 3.92e-9（按实际位点数重算）
# 建议同时给建议线（如 1e-6 / 3.92e-7）与严格线（0.05/n）
c(3.92e-9, 3.92e-7)   # 项目常见两档
```

### 5. 提取显著位点（P < 阈值 + 候选区域）

```r
# 按染色体 + 区域 + P 过滤
sig <- result[result$CHROM == 7, ]
sig <- sig[sig$POS > 28775091 & sig$POS < 30637297, ]
sig <- sig[sig$P_value < 3.92e-07, ]
write.table(sig, file = "ABFTfarm.txt",
            row.names = T, col.names = NA, sep = "\t", quote = F)

# 整列位点显著提取（SNP 列名改成你的 P 值列）
sg <- data[data$P < 3.92e-7, ]
write(sg$SNP, file = "Sig.d.txt")
```

### 6. 提取区域/位点基因型（喂给 LD block）

```bash
# SNP 列表 → 子集 bfile
plink --bfile cohort.3.snp --extract Sig.d.txt --make-bed --out Sig.d
plink --bfile cohort.3.snp --extract snp.txt --recode --out snp

# 剔除位点
plink --bfile cohort.3.snp --exclude nos.txt --make-bed --out bf1

# 提取指定区域的 VCF（区域 LD 用）
vcftools --vcf LDdecay.vcf --chr 7 --from-bp 28253019 --to-bp 30637296 \
         --recode --out ABFT.block.region
```

## 多模型汇总

在 `run.params.json` 的 `significance_sources` 列出同一分析批次中各性状的全部模型文件。
每项用 `{"trait":"IMF","label":"GEMMA","path":"/absolute/model.assoc.txt","p_column":"p_wald"}` 的格式。模型名用 GEMMA、GLM、MLM、FarmCPU，与验证报告一致。
rMVP 写明真实 P 值列，如 `IMF.MLM`。默认按每个模型的有效 P 值数计算 Bonferroni 阈值。使用计划明确的其他阈值时填写每项的 `threshold` 并在汇报中注明。
门禁从原始关联文件重算各模型检验数、显著数和最小 P，并写入 `.verify/04_visualize.json`。
按性状去重的清单为 `out/significant_snps.tsv`，包含每个 SNP 达标的模型及对应 P 值。跨模型并集不能当成独立关联区域数。
旧的单模型清单只可作为该模型的附件。使用完整清单选择 LD 区域。

## 脚本模板（SESSION-SAFE）

```bash
#!/bin/bash
set -euo pipefail
RUN_DIR="..."
LOG_FILE="${RUN_DIR}/logs/04_visualize.log"
DONE_FILE="${RUN_DIR}/.done/04_visualize.done"
FAILED_FILE="${RUN_DIR}/.failed/04_visualize.failed"
PID_FILE="${RUN_DIR}/.pid/04_visualize.pid"
mkdir -p "$(dirname "${LOG_FILE}")" "$(dirname "${DONE_FILE}")" "$(dirname "${PID_FILE}")"
# ⚠️ 开工先清掉本阶段自己的陈旧 .done：重跑一个曾成功过的阶段时，上一轮的 .done
#    与本轮存活的 pid 并存，状态判定只看到 .done 就报「已完成」，用户据此推进下一
#    阶段，而本阶段还在写同一个产物。（只清本阶段自己的，别抹掉其它阶段。）
rm -f "${DONE_FILE}"
echo $$ > "${PID_FILE}"; trap 'rm -f "${PID_FILE}"' EXIT

# 输入/输出占位（由 gwas-pipeline 生成脚本时替换为实际值）
SIG_TXT=""                 # 上游显著位点清单（S2/S3 产出的候选位点文件）
SOURCE=""                  # 上游关联结果（GEMMA assoc 或 rMVP CSV；用于重算清单）
REGION="..."                  # 候选区域 chr:start-end（可空）
REGION_GT="..."               # 区域基因型文件（可空）

# 上游产出的显著位点清单与区域基因型拷入 out/
mkdir -p "${RUN_DIR}/out"
if [ -n "${SIG_TXT}" ]; then
    cp "${SIG_TXT}" "${RUN_DIR}/out/"
fi
cp *.ped "${RUN_DIR}/out/" 2>/dev/null || true

# ─── 阶段收尾：先校验，再决定写哪个标记 ───
# 定位校验器：由 gwas-pipeline 生成脚本时写进 run.params.json 的 verifier_path
#（**绝对路径** —— 本脚本位于 {RUN_DIR}/scripts/，与仓库无固定相对关系）。
# ⚠️ 末尾 `|| true` 不可省：赋值语句在 `set -e` 下会因命令替换失败当场退出，
#    下面的兜底就永远到不了（磁盘上既无 .done 也无 .failed）。
VERIFIER="$(python -c 'import json,sys; print(json.load(open(sys.argv[1])).get("verifier_path",""))' "${RUN_DIR}/run.params.json" 2>/dev/null || true)"
if [ -z "${VERIFIER}" ] || [ ! -f "${VERIFIER}" ]; then
    mkdir -p "$(dirname "${FAILED_FILE}")"
    { echo "stage=04_visualize"; echo "time=$(date '+%F %T')"
      echo "reason=校验器未指定或不可读：'${VERIFIER}'（环境问题，非数据问题）"
      echo "  查 ${RUN_DIR}/run.params.json 的 verifier_path：必须是非空**绝对**路径，且文件还在"
    } > "${FAILED_FILE}"
    echo "[FATAL] 定位不到校验器: '${VERIFIER}'" >&2
    exit 1
fi

# 删掉旧报告：跑完后它只要存在，就必然是本轮的产物（否则会把上一轮的报告当成本轮结论）
rm -f "${RUN_DIR}/.verify/04_visualize.json"
if ! python "${VERIFIER}" \
        --stage 04_visualize \
        --run-dir "${RUN_DIR}" \
        --source "${SOURCE:-}" \
        --sig-file "${SIG_TXT}" \
        --images-dir "${RUN_DIR}/out" \
        --bfile "${BFILE:-}" \
        --region "${REGION:-}" \
        --region-gt "${REGION_GT:-}"; then
    mkdir -p "$(dirname "${FAILED_FILE}")"
    {
        echo "stage=04_visualize"; echo "time=$(date '+%F %T')"
        rep="${RUN_DIR}/.verify/04_visualize.json"
        if [ -f "${rep}" ]; then
            echo "--- 校验报告（本轮）---"; cat "${rep}"
        else
            echo "--- 没有本轮校验报告 ---"
            echo "失败发生在校验器产出报告之前：多为环境问题（位置/解释器/写权限），不是数据问题。"
        fi
    } > "${FAILED_FILE}"
    echo "[ERROR] 阶段校验未通过，不写 .done（编排层不得推进）" >&2
    exit 1
fi

date > "${DONE_FILE}"
rm -f "${RUN_DIR}/.failed/04_visualize.failed"   # 清掉上一轮的陈旧失败标记
echo "[DONE] 04_visualize 校验通过"
```

## ⚠️ 错误预防清单

| # | 检查项 | 违反后果 |
|---|--------|---------|
| 1 | **P 列按列名取** — rMVP 的列名是 `<trait>.<method>`（实测第 9 列，第 8 列是 SE）；GEMMA 是 `p_wald` 等 | 把标准误当 P 画图 |
| 2 | **多性状 cbind 需保持 SNP/CHR/POS 列对齐** | 图线条错位 |
| 3 | **染色体标签** — 按物种实际核型设置；有非编号染色体先处理 | `chr.labels` 长度不匹配报错 |
| 4 | **阈值要用校正值** — 全基因组显著线是 0.05/n，不是 0.05 | 假阳性显著 |
| 5 | **`plot.type="c"` 对 >3 性状需重排列（重排为 SNP CHR POS + 各性状 P）** | 圈图渲染失败 |
| 6 | **`file.output=FALSE` 时图不进文件** — 不加 `memo` 易丢图 | 产出文件缺失 |
| 7 | **plink `--extract` 文本是每行一个 SNP 名** | 误排成表导致全删 |

## 输出汇报

```
✅ 可视化完成
图:      Manhattan / QQ / density / circular（pdf+jpg）
显著线:  3.92e-9（严格） & 3.92e-7（建议）
显著位点:  {N_SIG}，候选区域 {CHR}:{START}-{END}，基因型已导出
```

## 相关 Skill

- `gwas-gemma` / `gwas-mvp` — 上游关联结果
- `gwas-ld-block` — 下一阶段：区域 LD block + 候选基因（用本阶段显著位点/基因型）
