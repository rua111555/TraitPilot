---
name: gwas-biological-verification
description: >
  核验 GWAS 位点解释、先导变异个体分型、表型来源与稳健性。将机制假说拆成逐条可查的陈述，依据同物种注释和证据修正，复用已验证的 S6 快照。
disable-model-invocation: false
allowed-tools: [Read, Write, Bash, Grep, TaskOutput]
---

# 生物学解释与个体复核

清单模式由 annotate 自动运行，报告见 `annotate/<trait>/<model>/review.md`。交互式 S6 自动输出 `out/annotation/review.md`。先查看分型、表型极值、敏感性诊断和证据缺口。使用 `review.json` 的 selected 在本地核对重点个体的 ID、表型、掩膜和分型状态。不得向查询接口提交个体信息。缺 VCF、DP、GQ 或图像索引时明确标注无法核查的项目。高影响点仅用于事后敏感性分析，不能更改主结果。低深度、基因型稀少和 |z|≥3 均为复核提示。未调整的剂量斜率不能当作混合模型效应。

## 核验步骤

1. 先用 gwas-gene-set-analysis 核对整体通路。只有多个 LD 分组且背景明确时解读富集，不把同个区域内的候选基因当作独立重复。
2. 将准备写入报告的每条科学陈述拆成一个或多个结构化命题。每个变异、转录本、基因功能、组织、互作、性状和因果方向分别检查。用规定的 TSV 字段记录原话，禁止把推断塞入已支持的名称。无法结构化的内容留待人工核查。位置用 GFF3 / Ensembl，后果用等位匹配的 VEP 或本地快照，功能用同物种 UniProt 或 NCBI Gene，文献先用 Europe PMC，缺失时可授权补查 PubMed。文献命中只作线索。无同物种证据不得自动改用人类。
3. 需要核验新增假说时使用独立的新目录。原 S6 的配置、输入和检索快照保持不变。所有在线开关默认关闭。只有获准公开单基因及显式关键词时才用 `gene_online`。逐条核验后只保留 decision 中支持的限定陈述。结合结果修订解释，再以 `--verify-only` 离线重建，并检查报告每句话是否仍与该命题一致。冲突、缺失、反驳、查询失败与部分支持单列。不要把标识检查或重放成功写成自由文本全真。

```bash
python skills/gwas-biological-verification/scripts/verify.py --run-dir "$RUN_DIR" --review "$REVIEW_JSON" --out-dir "$NEW_DIR"
python skills/gwas-biological-verification/scripts/verify.py --signals "$TSV" --config "$S6_CONFIG" --snapshot "$S6_DIR" --review "$REVIEW_JSON" --out-dir "$NEW_DIR" --verify-only
```

两种模式均可生成和离线复核。第二条展示独立输入的离线模式。若复核失败，修复输入映射或来源后重新生成，保留先前记录。详见[配置与证据格式](../../docs/biological-review.md)。
