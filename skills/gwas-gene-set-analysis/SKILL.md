---
name: gwas-gene-set-analysis
description: >
  跨物种候选基因集功能分析、GO、Reactome、KEGG、WikiPathways 富集和通路解释。可对独立基因列表使用本地 GMT 或授权的 g:Profiler，GWAS 需保留 LD 归组与可检验背景。
disable-model-invocation: false
allowed-tools: [Read, Write, Bash, Grep, TaskOutput]
---

# 候选基因集分析

先确认物种、标识类型和基因来源。独立基因列表每行一个基因，大小写和前导零保留，逗号或空白分隔亦可。配置示例 `{"species":"mus_musculus","assembly":"GRCm39","name":"example","gmt":"mouse.gmt","background":"measured.txt"}`。本地 GMT 和背景文件首行均须为 `#species=mus_musculus`。GMT 后续各行以制表符分隔通路 ID、名称和多个基因。背景之后每行一个基因。文件路径相对配置文件。优先本地库。明确授权基因列表与背景外发后可省略 GMT 并设 `online:true`，通过 g:Profiler 核对物种，多个品系需匹配 assembly。不得外发样本或文件路径。

```bash
python skills/gwas-gene-set-analysis/scripts/analyze.py --genes "$GENES" --config "$CONFIG" --out-dir "$OUT"
python skills/gwas-gene-set-analysis/scripts/analyze.py --genes "$GENES" --config "$CONFIG" --out-dir "$OUT" --verify-only
```

核对 enrichment.json 的 status、mapped、failed、背景、交集和 terms 后再总结 report.md。仅用有证据的条目解释共同功能。检验基于过度代表分析，本地为超几何右尾和全库 BH 校正，线上使用服务的 FDR。无法查询、可映射基因不足和通过检验但无保留条目需区分。可附带 claims 逐条核验候选通路，参见[证据格式](../../docs/biological-review.md)。

来自 GWAS 的基因不得转为独立列表绕过 LD 和背景要求。使用 S6 / 清单内置复核，至少三个不同基因及三个 LD 分组，条目至少两个交集基因、两个 LD 分组。先检查多重映射和基因密集区偏倚。结果仅为探索性富集，不能推断具体 SNP 导致通路变化。
