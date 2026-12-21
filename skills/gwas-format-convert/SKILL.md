---
name: gwas-format-convert
description: >
  Convert a plain or compressed VCF to PLINK BED/BIM/FAM for GWAS Stage S0.
  Audit sample-level GT, DP and GQ and check the actual BED missing calls.
  当用户提到 VCF 转 PLINK、基因型质量、零深度或缺失分型时使用。
allowed-tools:
  - Read
  - Write
  - Bash
  - Grep
---

# VCF → PLINK 格式转换 — Stage S0

对来自 WGS 的新文件和旧文件使用同一条路径。保留原始 VCF 和索引，输出独立的
`{prefix}.bed/.bim/.fam`。后续表型对齐读取 FAM，S0.5 使用同一前缀的 bfile。

## 转换与核验

- GWAS 的参数见 `gwas-pipeline` 契约，包含原始 `vcf`、`verifier_path` 和可选的 `autosome_count`。猪只分析 1–18 号常染色体时填整数 18。未设置时保留全部染色体，非标准编号需先核实映射。
- 直接调用仓库内 `skills/_shared/mask_zero_depth.sh gwas`。脚本选取 PASS 双等位 SNP，再按样本将 `FORMAT/DP=0` 的 GT 设为缺失，保留同位点其他个体。禁止改用 INFO/DP、裸 PLINK、vcftools 或先删掉 FORMAT。依赖 bcftools 及其 +setGT 插件，失败必须停止。
- 新旧 WGS 都必须有可评估的 DP 和 GQ。只有已确认来自外部且只提供 GT 的数据才可在参数中显式写 `"genotype_only": true`，报告必须披露无法评价测序深度。不可为通过门禁临时剥除字段或改名。
- 低深度项目须汇报 `genotype_qc.vcf` 的原始非缺失数、零深度、处理后的缺失数、DP 1–2、GQ 为零、GQ 低于 20、DP 或 GQ 未知及各样本分布。GQ 为零已包含在 GQ 低于 20 中。未知值单列。低深度分箱只用于诊断，无项目依据不额外筛除或填充。
- 每个样本至少要有同一条非缺失 GT 同时具备正深度和可读的 GQ，报告分别列出可评估数和 DP 为零且已缺失的数量。
- 大文件可按染色体对同一脚本追加 `-r 1` 等参数，用原 VCF 的索引读取。合并清单每行一个 bfile 前缀，按原始坐标顺序合并。最终只对整套 PLINK 产物和原始 VCF 运行一次门禁。禁止分片覆盖总报告或只核最后一片。
- 若仅有外部 bfile，按 `gwas-pipeline` 的外部输入约定从 S0.2 起步。不得把已知来自旧版未核验转换的 bfile 当外部输入跳过 S0。

## 脚本模板（SESSION-SAFE）

```bash
#!/bin/bash
set -euo pipefail

RUN_DIR="..."
IN_VCF_GZ="..."
PREFIX="..."
LOG_FILE="${RUN_DIR}/logs/00_format_convert.log"
DONE_FILE="${RUN_DIR}/.done/00_format_convert.done"
FAILED_FILE="${RUN_DIR}/.failed/00_format_convert.failed"
PID_FILE="${RUN_DIR}/.pid/00_format_convert.pid"
mkdir -p "$(dirname "${LOG_FILE}")" "$(dirname "${DONE_FILE}")" "$(dirname "${PID_FILE}")" "$(dirname "${FAILED_FILE}")" "$(dirname "${PREFIX}")"
rm -f "${DONE_FILE}" "${RUN_DIR}/.verify/00_format_convert.json"
echo $$ > "${PID_FILE}"
trap 'rm -f "${PID_FILE}"' EXIT
trap 'echo "stage=00_format_convert reason=转换失败，查看本轮日志" > "${FAILED_FILE}"' ERR

params="${RUN_DIR}/run.params.json"
verifier_path="$(python -c 'import json, sys; print(json.load(open(sys.argv[1]))["verifier_path"])' "$params")"
mask="$(dirname "$verifier_path")/../../_shared/mask_zero_depth.sh"
PLINK="$(command -v plink)"
count="$(python -c 'import json, sys; print(json.load(open(sys.argv[1])).get("autosome_count", ""))' "$params")"
TRAITPILOT_GT_ONLY="$(python -c 'import json, sys; print(int(json.load(open(sys.argv[1])).get("genotype_only") is True))' "$params")"
export TRAITPILOT_GT_ONLY
chrom_args=(--allow-extra-chr)
if [ -n "$count" ]; then
    chrom_args=(--chr-set "$count" --autosome)
fi

bash "$mask" gwas "${IN_VCF_GZ}" |
    "${PLINK}" --vcf /dev/stdin --vcf-half-call missing --double-id \
        "${chrom_args[@]}" --snps-only just-acgt --keep-allele-order \
        --set-missing-var-ids @:# --make-bed --out "${PREFIX}"
wc -l "${PREFIX}.bim" "${PREFIX}.fam"
trap - ERR

# ─── 阶段收尾：先校验，再决定写哪个标记 ───
# 定位校验器：由 gwas-pipeline 生成脚本时写进 run.params.json 的 verifier_path
#（**绝对路径** —— 本脚本位于 {RUN_DIR}/scripts/，与仓库无固定相对关系）。
# ⚠️ 末尾 `|| true` 不可省：赋值语句在 `set -e` 下会因命令替换失败当场退出，
#    下面的兜底就永远到不了（磁盘上既无 .done 也无 .failed）。
VERIFIER="$(python -c 'import json,sys; print(json.load(open(sys.argv[1])).get("verifier_path",""))' "${RUN_DIR}/run.params.json" 2>/dev/null || true)"
if [ -z "${VERIFIER}" ] || [ ! -f "${VERIFIER}" ]; then
    mkdir -p "$(dirname "${FAILED_FILE}")"
    { echo "stage=00_format_convert"; echo "time=$(date '+%F %T')"
      echo "reason=校验器未指定或不可读：'${VERIFIER}'（环境问题，非数据问题）"
      echo "  查 ${RUN_DIR}/run.params.json 的 verifier_path：必须是非空**绝对**路径，且文件还在"
    } > "${FAILED_FILE}"
    echo "[FATAL] 定位不到校验器: '${VERIFIER}'" >&2
    exit 1
fi

# 删掉旧报告：跑完后它只要存在，就必然是本轮的产物（否则会把上一轮的报告当成本轮结论）
rm -f "${RUN_DIR}/.verify/00_format_convert.json"
if ! python "${VERIFIER}" \
        --stage 00_format_convert \
        --run-dir "${RUN_DIR}" \
        --prefix "${PREFIX}" \
        --vcf "${IN_VCF_GZ}"; then
    mkdir -p "$(dirname "${FAILED_FILE}")"
    {
        echo "stage=00_format_convert"; echo "time=$(date '+%F %T')"
        rep="${RUN_DIR}/.verify/00_format_convert.json"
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
rm -f "${RUN_DIR}/.failed/00_format_convert.failed"   # 清掉上一轮的陈旧失败标记
echo "[DONE] 00_format_convert 校验通过"
```


## 阶段结果校验与汇报

`gwas_verify.py --stage 00_format_convert` 检查 BED 魔数与长度、BIM/FAM 结构、样本集、目标位点数、坐标顺序和等位基因。
校验器按样本 ID 对齐，逐条对比原始 VCF 中 GT 缺失或 DP 为零的分型与 BED 的缺失位。差异数必须为零。
样本无有效分型、无法评估所需质量字段、工具异常、超时或原始文件变化都不得推进。
报告中的 `genotype_qc_version`、`source_files` 和 `genotype_qc.vcf` 供恢复流程及下游复核。
详细报告位于 `.verify/00_format_convert.json`，汇报时注明原始记录数、目标 SNP 数、样本数、质量分布和任何限制。

## 相关 Skill

- `gwas-pheno-align` 核对表型与 FAM。
- `gwas-qc-filter` 在处理好缺失值后按实际分析集重新计算 QC。
- `gwas-pipeline` 负责阶段调度和断点恢复。
