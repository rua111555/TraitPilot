---
name: gwas-mvp
description: >
  Run the R package rMVP for multi-method GWAS (GLM / MLM / FarmCPU) in one call:
  MVP.Data builds binary genotype/kin/pc maps, MVP() runs the three models on each
  trait with optional kinship (K) and principal-component (nPC) corrections,
  threshold-based P cutoff, and emits per-method per-trait CSV results. Stage 3 of
  the GWAS pipeline. Called by the orchestration skill (gwas-pipeline).
  当用户提到 rMVP、MVP、GLM、MLM、FarmCPU、多方法关联、关联分析 R 包 — match this skill.
disable-model-invocation: false
allowed-tools:
  - Read
  - Write
  - Bash
  - Grep
---

# rMVP GLM / MLM / FarmCPU — Stage S3

用 `rMVP` 一次跑通用线性模型（GLM）、混合线性模型（MLM）与 FarmCPU 三种关联方法，
输出按方法×表型的 CSV，供 S4 可视化与候选位点提取。

**由编排 skill 调用**（`gwas-pipeline` 的 S3），也可独立使用。

编排模式下，由 `gwas_verify.py --association-input` 提供表型文件。指定一个性状时只跑该性状，
省略性状时遍历文件内全部获准列。性状名含空格时，R 读取表型使用 `check.names=FALSE`。

## 输入

| 来源 | 说明 |
|------|------|
| `{prefix}.snp.{bed,bim,fam}` | S0.5 过滤后 bfile |
| `phe.txt` | 表型：col1=个体ID，后续=各性状 |
| `c.txt` | 协变量：col1=个体ID，后续=性别等 |
| R | `rMVP` 及其依赖 `bigmemory`、`CMplot` |

> rMVP 的 `MVP.Data` 会自算亲缘（`fileKin=TRUE`）与 PCA（`filePC=TRUE`），
> 无需外带 GCTA 结果；也可用 `fileKin` / `filePC` 指向已有矩阵文件。

## 输出

| 文件 | 说明 |
|------|------|
| `mvp.fm.*.desc` / `.mvp.fm.*.desc` | bigmemory 映射：`geno` / `kin` / `pc` + `.geno.map` |
| `{phe}.{method}.csv`（如 `Last.FarmCPU.csv` / `IMF.GLM.csv`） | 每表型×方法关联结果（含 `P.value`） |

> 每性状会产出 `{trait}.GLM.csv`、`.MLM.csv`、`.FarmCPU.csv`。
> CSV 列（实测 9 列）：`SNP CHROM POS A1 A2 MAF Effect SE <trait>.<method>`。
> ⚠️ **P 值列按列名取**（`<trait>.<method>`，实测在第 9 列）；老文档写「第 8 列是 P」—— 第 8 列是 **SE**，按位置取会把标准误当成 P 画图。

## 核心流程

### 1. 构建数据（MVP.Data）

```r
library(rMVP)
MVP.Data(fileBed = "cohort.3.snp",
         filePhe = "phe.txt",
         fileKin = TRUE,       # 计算亲缘矩阵
         out     = "mvp.fm")
```

### 2. 挂载数据 + 读入表型/协变量

```r
genotype <- attach.big.matrix("mvp.fm.geno.desc")
phenotype <- read.delim("phe.txt", check.names = FALSE, colClasses = c(Taxa = "character"))
map <- read.table("mvp.fm.geno.map", head = TRUE)      # SNP CHROM POS
Kinship <- attach.big.matrix("mvp.fm.kin.desc")
covar <- read.delim("out/analysis/03_mvp.tsv", check.names = FALSE, colClasses = c(Taxa = "character"))
stopifnot(identical(phenotype$Taxa, covar$Taxa))
Covariates <- if (ncol(covar) > 1) as.matrix(covar[, -1, drop = FALSE]) else NULL
```

> 编排时直接用 `scripts/association.R`。分类变量先按已确认的编码转换；设计矩阵已按 `.fam` 顺序纳入固定效应及方案规定的 S1 主成分，不再传 `nPC.*`。`heritability.pcs` 仅用于遗传力。

### 3. 单性状多方法关联（MVP）

```r
imMVP <- MVP(
  phe = phenotype,
  geno = genotype,
  map = map,
  K = Kinship,
  CV.GLM    = Covariates,     # GLM 协变量
  CV.MLM    = Covariates,     # MLM 协变量
  CV.FarmCPU = Covariates,    # FarmCPU 协变量
  ncpus = 4,                  # 线程数（⚠ 当前 rMVP 版本无 priority 参数，用 ncpus）
  vc.method = "BRENT",        # 方差分量估计
  method.bin = "static",
  threshold = 0.05,           # 显著性（默认 0.05 / nSNP 未知时按 0.05）
  method = c("MLM", "GLM", "FarmCPU")
)
```

### 4. 多性状循环（每性状一遍，避免一次全量内存）

```r
for (trait_col in 2:ncol(phenotype)) {
  imMVP <- MVP(
    phe  = phenotype[, c(1, trait_col)],
    geno = genotype,
    map  = map,
    K    = Kinship,
    CV.GLM = Covariates, CV.MLM = Covariates, CV.FarmCPU = Covariates,
    ncpus = 4,
    vc.method = "BRENT",
    maxLoop = 10,
    method.bin = "static",
    threshold = 0.05,
    method = c("GLM", "MLM", "FarmCPU")
  )
  gc()
}
```

> `mvp.fm` 名字出现 `attach.big.matrix` 时需 `.desc` 文件与 `.raw`/`.map` 同目录。

## 脚本模板（SESSION-SAFE）

```bash
#!/bin/bash
set -euo pipefail
RUN_DIR="..."
LOG_FILE="${RUN_DIR}/logs/03_mvp.log"
DONE_FILE="${RUN_DIR}/.done/03_mvp.done"
FAILED_FILE="${RUN_DIR}/.failed/03_mvp.failed"
PID_FILE="${RUN_DIR}/.pid/03_mvp.pid"
mkdir -p "$(dirname "${LOG_FILE}")" "$(dirname "${DONE_FILE}")" "$(dirname "${PID_FILE}")"
# ⚠️ 开工先清掉本阶段自己的陈旧 .done：重跑一个曾成功过的阶段时，上一轮的 .done
#    与本轮存活的 pid 并存，状态判定只看到 .done 就报「已完成」，用户据此推进下一
#    阶段，而本阶段还在写同一个产物。（只清本阶段自己的，别抹掉其它阶段。）
rm -f "${DONE_FILE}"
echo $$ > "${PID_FILE}"; trap 'rm -f "${PID_FILE}"' EXIT

# 输入/输出占位（由 gwas-pipeline 生成脚本时替换为实际值）
# 使用本轮 S0.5 的完整前缀，禁止拼接或猜测历史后缀。
PREFIX="$(python -c 'import json,sys; print(json.load(open(sys.argv[1]))["bfile"])' "${RUN_DIR}/run.params.json")"
TRAIT=""                      # 可指定一个获准性状。编排运行留空时分析所有获准性状
MAP_TXT="${PREFIX}.bim"
PHE_TXT="..."                 # 表型文件（tab 分隔 + 表头；第一列样本 ID）
C_TXT="${RUN_DIR}/out/analysis/03_mvp.tsv"

VERIFIER="$(python -c 'import json,sys; print(json.load(open(sys.argv[1]))["verifier_path"])' "${RUN_DIR}/run.params.json")"
PHE_TXT="$(python "${VERIFIER}" --stage 03_mvp --run-dir "${RUN_DIR}" \
    --association-input --bfile "${PREFIX}" --trait "${TRAIT}" --pheno "${PHE_TXT}" \
    --design-file "${C_TXT}")"
METHODS="$(python -c 'import json,sys; print(",".join(json.load(open(sys.argv[1]))["models"]))' "${RUN_DIR}/out/analysis/03_mvp.json")"

THREADS="$(python -c 'import json,sys; print(json.load(open(sys.argv[1])).get("threads") or 1)' "${RUN_DIR}/run.params.json")"
"${RMVP_RSCRIPT:-Rscript}" "$(dirname "${VERIFIER}")/../../gwas-mvp/scripts/association.R" \
    "${PREFIX}" "${PHE_TXT}" "${C_TXT}" "${METHODS}" "${RUN_DIR}/out" "${THREADS}"

# ─── 阶段收尾：先校验，再决定写哪个标记 ───
# 定位校验器：由 gwas-pipeline 生成脚本时写进 run.params.json 的 verifier_path
#（**绝对路径** —— 本脚本位于 {RUN_DIR}/scripts/，与仓库无固定相对关系）。
# ⚠️ 末尾 `|| true` 不可省：赋值语句在 `set -e` 下会因命令替换失败当场退出，
#    下面的兜底就永远到不了（磁盘上既无 .done 也无 .failed）。
VERIFIER="$(python -c 'import json,sys; print(json.load(open(sys.argv[1])).get("verifier_path",""))' "${RUN_DIR}/run.params.json" 2>/dev/null || true)"
if [ -z "${VERIFIER}" ] || [ ! -f "${VERIFIER}" ]; then
    mkdir -p "$(dirname "${FAILED_FILE}")"
    { echo "stage=03_mvp"; echo "time=$(date '+%F %T')"
      echo "reason=校验器未指定或不可读：'${VERIFIER}'（环境问题，非数据问题）"
      echo "  查 ${RUN_DIR}/run.params.json 的 verifier_path：必须是非空**绝对**路径，且文件还在"
    } > "${FAILED_FILE}"
    echo "[FATAL] 定位不到校验器: '${VERIFIER}'" >&2
    exit 1
fi

# 删掉旧报告：跑完后它只要存在，就必然是本轮的产物（否则会把上一轮的报告当成本轮结论）
rm -f "${RUN_DIR}/.verify/03_mvp.json"
if ! python "${VERIFIER}" \
        --stage 03_mvp \
        --run-dir "${RUN_DIR}" \
        --trait "${TRAIT}" \
        --bfile "${PREFIX}" --pheno "${PHE_TXT:-}" \
        --methods "${METHODS}" \
        --design-file "${C_TXT:-}" \
        --csv-dir "${RUN_DIR}/out" \
        --map "${MAP_TXT:-}"; then
    mkdir -p "$(dirname "${FAILED_FILE}")"
    {
        echo "stage=03_mvp"; echo "time=$(date '+%F %T')"
        rep="${RUN_DIR}/.verify/03_mvp.json"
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
rm -f "${RUN_DIR}/.failed/03_mvp.failed"   # 清掉上一轮的陈旧失败标记
echo "[DONE] 03_mvp 校验通过"
```

## ⚠️ 错误预防清单

| # | 检查项 | 违反后果 |
|---|--------|---------|
| 1 | **`attach.big.matrix` 需 `.desc` 且与地图文件同目录** | 找不到 big matrix 描述符 |
| 2 | **`phe.txt` / `c.txt` 第一列是样品 ID，与 `.fam` 个体一一对应** | 表型/协变量错配 |
| 3 | **`filePhe = NULL` 会交互式弹窗** — 脚本化必须给 `filePhe="phe.txt"` | nohup/后台跑挂死等待输入 |
| 3.5 | **`filePhe` 表型文件需 tab 分隔 + 表头**（第一列 ID，第二列起性状）— 默认 `sep.phe="\t"`、`header=TRUE`，空格分隔/无表头报 `ERROR: At least 2 columns in the phenotype file should be specified` | MVP.Data 卡在表型读入 |
| 3.6 | **MVP.Data 输出表型文件名是 `{out}.phe`（不是 `.pheno`）** — 挂载时 `read.table("{out}.phe", header=TRUE)` | `cannot open file '{out}.pheno'` |
| 4 | **分类协变量要用 `model.matrix(~as.factor(...))`** — 直接放数值会当连续变量 | 协变量系数错误 |
| 5 | **`vc.method="BRENT"` 于大数据慢** — 数据量大换 `"EMMA"` 或 `"fastGWA"` | 单性状数十分钟~小时 |
| 6 | **`priority` 参数在当前 rMVP 版本不存在** — `MVP()` 报 `unused argument (priority = "speed")`；并发用 `ncpus=`（如 `ncpus=4`） | 脚本一步跑不了 |
| 6.5 | **`ncpus` 默认取全部逻辑核** — 大规模全基因组会 OOM/抢满；显式给 `ncpus=4~16` | 机器被拖垮 / 内存峰值过高 |
| 7 | **多性状一次全算内存翻倍** — 循环跑+`gc()` 更稳 | 内存峰值过高 |
| 8 | **`method.bin="static"` 时阈值默认 0.05** — 显著性应由 `threshold = 0.05/n` 换算或事后用 BH 校正 | 假阳性显著位点 |
| 9 | **R 版本/依赖** — rMVP 依赖强编译包（RcppArmadillo/bigmemory/dplyr），**R ≥ 4.0 才稳**；系统 R 3.6 编译新版 C++ 依赖会失败（`GLIBCXX` / `C++14 required`）— 用 conda R 4.3 环境 `r-gwas`（`conda run -n r-gwas Rscript`，需先补装 conda gxx 工具链） | `library(rMVP)` 失败或安装崩溃 |
| 10 | **结果 CSV 的 P 值按列名取**（`<trait>.<method>`，实测第 9 列；第 8 列是 SE）— 不要按位置取 | 把标准误当 P 画图 |

## 输出汇报

```
✅ rMVP 关联完成
表型 × 方法:  {TRAITS} × (GLM / MLM / FarmCPU) = {N} 个结果 CSV
显著位点(0.05/n):  {N_SIG}
结果:  {TRAIT}.{GLM|MLM|FarmCPU}.csv
```

## 相关 Skill

- `gwas-kinship-pca` — rMVP 的 `K=`/`nPC=` 亦可用其 PCA 结果校验
- `gwas-visualization` — 下一阶段：`MVP.Report`/`CMplot` 直接消费结果 CSV
- `gwas-gemma` — 同为 LMM，注意 `pvce` 的 GM 位点差异
