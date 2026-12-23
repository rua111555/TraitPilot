---
name: genomic-breeding
description: >
  基因组选择、育种值预测、留出验证、种质多样性及群体祖源分析。Genomic selection, GBLUP, BGLR, ADMIXTURE, ancestry, marker diversity. 用基因型与定量性状预测，或只做种质评价。
disable-model-invocation: false
allowed-tools: [Read, Write, Bash, Grep, TaskOutput]
---

# 种质评价和基因组预测

先区分目的。找显著位点交给 `gwas-pipeline`，关联前遗传力交给 `gwas-heritability`。仅要种质评价不需要表型。不要用同一全队列 GWAS 挑出的位点交叉验证预测。分析与审批遵循项目约定，按任务新建输出目录，核对命令退出码、本次输入、JSON 和表格。

在项目根目录的同一个 Bash 脚本里先执行 `source environment/breeding.sh`，解析 Agent、r-gwas 和可选的项目本地 R 包及 ADMIXTURE。按 PLINK 约定，BIM 负坐标位点跳过，原文件不变，结果中的 excluded_negative_bp 记录跳过数量。

## 选择输入

- 用已质控的二倍体常染色体 PLINK 前缀 `--bfile`，或 `--markers` 制表符表，头两列 FID IID，其他列是唯一的标记名，剂量为 0/1/2。显性 0/1 标记矩阵须加 `--binary`，此时不报告杂合度。标记缺失用 NA、点或空值。多倍体剂量不能套用。
- 预测时显式指定 `--trait` 和 `--pheno`，表头 FID IID 或唯一 Taxa，表型按 ID 对齐。无表型样本列作 new，先核对数量，不能把错配当候选个体。缺失用 NA、点或空值，-9 仅在指定 `--missing=-9` 时视为缺失。亲缘、场次或年份可能泄漏时优先 `--group 列名` 整组留出。默认随机分折不能代表跨家系表现。
- 运行环境需 NumPy 和 SciPy。仅评估多样性时去掉关联表型的参数。报告数目、多态标记、检出率和可用的杂合度。

```bash
python skills/genomic-breeding/scripts/breeding.py --bfile "$BFILE" --pheno "$PHENO" \
  --trait "$TRAIT" --folds 5 --seed 42 --group family --out-dir "$OUT"
```

默认用训练折独立中心化、均值填补、标记筛除和 REML 方差比的 GBLUP，固定效应仅截距。`breeding.json` 中 oof 是留出相关和 RMSE，full_training_reml 是全部已知表型上的拟合。`predictions.tsv` 中 prediction 是含均值的预测表型。不要把相关当遗传力，不能当作环境校正后的绝对育种值。拟合需要稠密样本矩阵，超大队列先估算内存。

需要 BOLE 六模型对比时加 `--six-models`。PATH 需包含 Rscript，R 需安装 BGLR。固定相同分折另跑 BayesA、BayesB、BayesC、BRR、BL，默认 `--iterations 5000 --burn-in 1000`。需要密集标记矩阵。汇报 comparison 中留出相关、折间标准差和 RMSE，相关不可计算时保留 null。不同随机种子复核稳定性。选模后需新队列或嵌套验证，禁止把同一轮择优成绩当成独立验证。

## 群体结构

仅 LD 剪枝/PCA 可用 `gwas-kinship-pca`。要祖源比例时，需 PLINK 1.9、ADMIXTURE、NumPy。确认核型、常染色体数、近亲和群体抽样，显式选 K 范围。默认以 50 标记窗口、步长 5、r² 阈值 0.2 剪枝。

```bash
python skills/genomic-breeding/scripts/structure.py --bfile "$BFILE" --autosomes "$N_AUTO" \
  --k 1 2 3 4 --folds 5 --seed 42 --out-dir "$OUT"
```

核对 structure.json 中全部 CV 误差、ancestry.tsv 的 FID/IID 与每行和、ancestry.svg。最低误差只说明在候选 K 中拟合较好。不可据此断言真实祖先数。失败先核对工具、样本交集、分组、编码和染色体集，修正后同方案重验，勿通过删样或改变分折追求高分。
