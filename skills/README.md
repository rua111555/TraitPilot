# skills/ — TraitPilot 自带技能

本目录是 Agent **自带**的技能库（不再依赖 Claude Code 的 `.claude/skills`）。
每个子目录即一个技能：

```
skills/<name>/SKILL.md          # 必需：frontmatter(name/description/allowed-tools/disable-model-invocation)
skills/<name>/usage-guide.md    # 可选：错误预防清单，随 SKILL.md 一并注入
skills/<name>/references/…      # 可选：参考资料，模型可继续 Read
skills/<name>/scripts/…         # 可选：脚本
```

发现来源只有两处：显式 `--skills-dir` → `<project>/skills`。
**不再回退 `.claude/skills`**（项目级或用户级）——只读本仓库自带的技能，避免混入外部技能。

## 本目录内容

24 个技能，覆盖 WGS、GWAS、表型提取和育种分析。GWAS 子技能包括表型对齐 `gwas-pheno-align`、关联前 SNP 遗传力筛查 `gwas-heritability` 和功能解读 `gwas-functional-annotation`。独立的 `genomic-breeding` 支持种质评价、祖源结构和预测。

[多物种功能分析与逐条核验](../docs/biological-review.md) 由 `gwas-gene-set-analysis` 和 `gwas-biological-verification` 提供。

## 模型权重（未随仓库分发）

`phenotype-extract/model/best_model.pth` 体积约 263MB，**已被 `.gitignore` 排除**，克隆后不存在。
需要跑 `phenotype-extract` 时，请把权重放到：

```
skills/phenotype-extract/model/best_model.pth
```

（与 `SKILL.md` / `usage-guide.md` 中引用的路径一致；来源见该技能的说明。）
