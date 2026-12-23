# 用 TraitPilot 复算杜洛克猪七性状

该实例通过项目自己的 `Agent.answer`、已配置的模型、技能注册表和工具运行时执行。分析工具限于本实例的公开数据。模型可调用 `Skill` 和 `PigStudy`，自主选择动作、性状和重试范围。统计参数、允许的数据集和比较标准预先固定。模型不执行任意生成的 shell 命令。

## 数据和环境

- [Yang 等，2021](https://pmc.ncbi.nlm.nih.gov/articles/PMC8290195/) 的表 1、[补表 S7、S9、S10](https://pmc-oa-opendata.s3.amazonaws.com/PMC8290195.1/giab048_supplemental_figures_and_tables.zip)与 [GigaDB 100894](https://gigadb.org/dataset/100894) 是原始参照。[BOLE 复现示例](https://github.com/ChongxiaoLiang/BOLE/tree/main/case_reproduction) 提供流程和比较方法。
- 使用能运行本仓库及其已配置模型的 Python，并安装 numpy、scipy、pandas、httpx、openpyxl、matplotlib。命令行需要 curl、sum、PLINK 1.9、Rscript 和 R 包 fdrtool。将 Linux 版 [GCTA](https://yanglab.westlake.edu.cn/software/gcta/) 可执行文件放在实验目录的 `tools/gcta64`，将该目录置于 PATH 开头。工作簿和图用到了中文字体，测试环境有文泉驿微米黑。
- 实验根目录固定在项目的 `.skill-agent/benchmarks/yang-seven/`。请在新检出目录复算以保留已有结果。公开文件约数百 MB，分片、日志及全量对照表需要数 GB 临时空间。主机资源有限时可降低 `study.py` 的 workers 和 pieces。本实例在 Linux 多核主机上最多并发 42 个单线程 GCTA 分片。
- `public_data.py` 支持分段下载和复用已验证文件。它核验 23 个拟合输入和 7 个单独保存的公开 P 值表，校验论文补表压缩包，并核对 [Ensembl release 113 猪注释](https://ftp.ensembl.org/pub/release-113/gff3/sus_scrofa/) 各常染色体 CHECKSUMS。下载阶段仅对 P 值文件核对校验和，模型拟合工具不会读取其内容。
- 使用外部模型需配置项目原有的模型服务。注释会对公开的猪峰位和基因名调用 Ensembl、UniProt 和 Europe PMC。不会向这些生物学接口发送样本、协变量、表型或基因型矩阵。网络查询可能随时间变化，保留每次请求的响应和缺口。

## 项目根目录执行

```bash
work="$PWD/.skill-agent/benchmarks/yang-seven"
export PATH="$work/tools:$PATH"
export R_LIBS="$work/tools/Rlib${R_LIBS:+:$R_LIBS}"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
python benchmarks/yang_pig/public_data.py
python benchmarks/yang_pig/agent_run.py fit
python benchmarks/yang_pig/agent_run.py post
python benchmarks/yang_pig/agent_run.py sensitivity
python benchmarks/yang_pig/agent_run.py review
python benchmarks/yang_pig/publish.py
```

第一轮模型运行负责输入核对、面板建立、S1.5 遗传力与 GWAS。工具按表型文件中的 FID、IID 配对，不能把全为缺失值的共享 FAM 当表型。第二轮只开放状态、比较和注释。模型调用和回答保存在 `agent/`，日志名称含时间。运行中断后可用同一入口补充 `--note` 指定剩余范围。成功结果按输入、面板和输出指纹复用。可用 `python benchmarks/yang_pig/study.py status` 查看进度。最后一条命令只从计算结果制表、画图。

## 两个分析口径

1. `archive` 保留 258,662 个标签 SNP、原始 GRM、三列离散协变量。BF、LMD 和 LMP 额外使用随数据发布的两列连续协变量。S1.5 在这个面板按性状计算 SNP 遗传力，本次为完整复算设置继续阈值为 0。h² 不能单独决定 GWAS 是否有检出力。
2. `bole` 对共享面板执行 PLINK 的 `--maf 0.01 --geno 0.05 --mind 0.1 --hwe 1e-6`，再建 GRM，逐性状保留公开离散协变量。BOLE 的 README、结果文件名与 GigaDB 输入格式未能唯一确定逐性状命令，这里把选择写明供复核。

两者均使用 GCTA MLMA。每个分片仅限制要检验的标记，亲缘矩阵、样本和协变量不拆分。每个分片重复同一个标记，合并前核对全行统计量、样本数、SNP 顺序、完整性及唯一性。原始面板结果位于 `results/archive/<trait>/distributed/`，对照组位于 `results/bole/<trait>/`。各自的 `scan.mlma` 为完整合并表。

本次盲算结束后，发现 BF、LMD、LMP 在两个方案中的显著性强度有差异。第三轮 `sensitivity` 只针对这三项，在原始面板、样本和 GRM 上移除 qcov，用 14 个分片重新估计。该事后检验单独存放于 `cov_only`、`contrast` 和 `contrast_annotation`。第四轮 `review` 使用主分析的在线快照重新核验峰顶，按质控后的实际样本独立计算 BOLE 对照组 LD 和注释，最后由模型对照各组结果。不同模型的注释分目录保存。

## 比较与解释

- `results/comparison/<trait>/` 按 1-based 染色体坐标配对，保留每套方案的全表、缺失标记、原文前 100 名和过线标记并集。相关统计使用 −log10(P)。前 100 名重叠量另行统计。原始 P 值表没有效应等位基因或回归系数，无法对照效应方向。
- 表 1 给出的 −log10(P) 只保留两位小数。按其近似界值和按 fdrtool 重估 q < 0.05 的结果独立列出。后者依赖软件版本与 P 值精度。
- `results/interpretation/<trait>/` 在主分析两种判据的并集上执行 S6，若均为空仅展示探索性峰。每个信号从相同个体的 BED 剂量计算配对完整样本的 r²，按 P 从小到大与同染色体 1 Mb 内 r² ≥ 0.2 的首个已有峰归组。分组不等于条件独立信号。S6 使用 ±100 kb 窗口，并独立重放校验。S7 中的多段区间分别匹配，两个区间之间的空隙不计入。S10 候选必须同时满足性状与位置。峰顶先查参考碱基，再在组装、位置和等位基因一致时接受 VEP 预测。每个性状最多查询两个候选基因，空结果保留为空。
- `report/` 的工作簿汇集标记、区域、功能与出处，PNG 给出镜像曼哈顿图和原文前 100 名散点图。论文的精细定位、蛋白稳定性预测与功能实验不在本次标签面板复算范围内。
