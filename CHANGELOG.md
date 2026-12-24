# 更新日志

版本号的**唯一载体**是仓库根的 [`VERSION`](VERSION) 文件；`skill_agent.__version__`
由它读取，`run.py --version` / `python -m skill_agent --version` 打印它。
本文件记录**每个版本为什么值得单独发布**，格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)。

> ⚠️ **0.1.0 的诚实说明**：0.1.0 于 2026-10-15 写入 `skill_agent/__init__.py`，
> 但它**从未被任何代码读取** —— 没有 `--version`、没有消费者、没有 tag。
> 2026-10-26 有一次提交信息就叫 `version change`，版本号却一字未动。
> 因此下表中的 0.1.0 条目是**追溯整理**（按当时的代码与文档归纳），
> 不是当时的发布记录；0.2.0 才是**第一个真正可读的版本号**。

---

## [0.11.0] — 2026-12-24

### 新增

- 增加 `gwas-gene-set-analysis` 和 `gwas-biological-verification`，共 24 个内置技能。S6 生成逐条核验记录和可读报告，区分证据支持、冲突、查询失败和未获支持的推断。
- 支持同物种 GMT 和经授权的 g:Profiler 富集。GWAS 需要提供可检验背景和实际 LD 分组。基因功能缺失时可授权补查 NCBI Gene，有明确检索词时可补查 PubMed。
- 清单自动回查先导位点分型和表型。提供原组装 VCF 时核对 GT、DP、GQ。主峰出现高影响个体时可自动进行事后单个体排除复算，保留原始关联表。
- 增加 [GeneAgent 基准、配对盲测与历史数据验收](docs/validation/biological-review.md)，更新[项目汇报](docs/traitpilot-briefing.md)及跨物种分析示例。

### 升级说明

原有 `/gwas-run` 入口不变。新增的公开基因集查询与单基因检索分别由 `review.online` 和 `review.gene_online` 控制，默认均关闭。旧清单继续沿用已验证结果。需要复核历史结果时参阅[配置与离线复查](docs/biological-review.md)。

## [0.10.0] — 2026-12-23

- 新增明确授权的 `/gwas-run` 清单模式。按样本键对齐数量性状，复用 SNP 遗传力筛查，执行 GCTA MLMA、分片核对、LD 分组、位点解释、敏感性分析和可选公开统计对照。保留原来的交互式 GWAS 路径。
- 增加 S6 功能注释和证据回放，记录组装、等位基因、文献层级及未解析项。新增种质评价与六模型基因组选择技能。
- RIS 在写入前拦截语法错误，并将命令恢复与阶段复核分开记录。固定清单任务支持取消、阶段校验和断点恢复。
- 提供[使用说明](skills/gwas-pipeline/batch.md)、[跨数据集实测与汇报](docs/traitpilot-briefing.md)和[猪七性状历史复现记录](docs/yang-pig-reproduction.md)。

## [0.9.0] — 2026-12-21

### 新增

- **GWAS 分析方案**。独立分析与论文复现可分别设置样本范围、固定效应、主成分、模型和显著性阈值。关联前可只读预览实际设计，运行与汇总均会核对方案。论文样本或协变量无法核实时，报告列明差异并标记为部分对照。
- **流程经验**。WGS、GWAS 和表型对齐的校验反馈会进入项目经验库。失败与待复核告警分别记录，同一后台任务的重复通知只计一次。同一阶段重新核验通过后，库中会记录复核结果。用 `/lessons` 查看。
- **GWAS 诊断**。保存过滤前后的 HWE、缺失率与杂合度报告，标记表型极值和近亲样本。按性状汇总所有已完成模型的显著位点，并用相同组装版本的 GFF3 注释与候选窗口相交的基因。

### 修复

- WGS 联合分型与过滤核对队列、分型质量和索引。WGS 过滤与 GWAS 转换会屏蔽零深度分型。校验超时、部分样本结果和过期产物须复核才可继续，恢复时检查产物与报告是否对应。
- 协变量表纳入样本对齐审批校验，填补情况写入报告。GEMMA 和 rMVP 按当前方案生成的矩阵拟合，主成分数与遗传力筛查分开配置。
- Web 停止按钮可取消当前轮仍在等待的模型请求。审批可等待用户明确答复，服务启动通过本地 `/healthz` 探活。

### 升级

- 模型客户端改用 HTTPX。升级 Web 或 CLI 前，在对应的 Python 环境中重新安装 `requirements.txt`。运行 WGS 或从 VCF 开始 GWAS 时，检查 BCFtools 能加载 `setGT` 和 `fill-tags`。

## [0.8.1] — 2026-12-02

### 新增

- GWAS 的 S1.5 阶段用 REML 估计定量性状的 SNP 遗传力和 95% 置信区间。默认跳过区间上限低于 0.10 的性状，阈值可配置。GEMMA 与 rMVP 启动前会核对筛查结果。

## [0.8.0] — 2026-11-19

### 新增

- **后台任务回传（Web）**：后台任务在独立进程运行，用户可以继续对话。会话空闲后会收到任务结果、日志位置和下一步建议；模型汇报失败时，仍会收到基于任务状态的完成提示。
- **项目错误学习**：记录脚本运行、超时、后台进程失败以及文件编辑错误。下次处理相关脚本时参考历史经验，对已积累的同类语法错误做预检；验证修复后将结果写回项目经验。CLI 和 Web 均可用 `/lessons` 查看。

### 变更

- Web 与 CLI 默认开启检索、任务清单、项目记忆、摘要压缩、会话持久化、只读工具并行、循环保护、重复执行防护、工具追踪、长输出落盘和提示缓存。模型端点明确拒绝提示缓存字段时，会移除该字段重试。
- 文件工具默认限制访问范围，并要求确认写入与编辑；仓库外的数据目录可加入 `permission_roots`。现有 `config.json` 中显式设置的开关继续生效，Docker 隔离、外部插件和备用模型按机器和服务单独配置。
- README 分别给出 WGS、GWAS、表型提取的安装分组、输入与检查命令，并说明如何启动或重启 Web 服务。

## [0.7.1] — 2026-11-17

**主题一：修掉「后台长命令一律跑不起来」的根因 —— `json.dumps` 拼 shell 脚本。**
**主题二：并发池不再教 `wait -n` —— 本机 bash 是 4.2.46，那段处方照抄即失效。**

> 为什么是 0.7.1：两个主题都是修缺陷，不改变任何对外契约（工具参数、技能产物、
> CLI 语义均不变），属 `PATCH`。

### 现象

后台挂长任务（Stage 0.5 之类的 `while … do … done` 编排脚本）秒退，日志首行即：

```
bash: -c: line 0: syntax error near unexpected token `do'
bash: -c: line 0: `RUN_DIR=/…\nwhile true; do sleep 1; done'
```

且日志里凡是 `"${RUN_DIR}/.done"` 都变成 `"/.done"`（变量被掏空）。

### 根因（`skill_agent/sandbox.py` 两处 `bg()`）

`bg()` 用 `exec bash -c {json.dumps(command)}` 把命令包进脚本。`json.dumps` 是 **JSON 转义**，
不是 **shell 引用**，两个隐患并发：

1. **换行被字面化**：命令里的真实换行 `\n` 被转义成**两个字符** `\` `n`，多行脚本被压成
   一行 → `while/for/函数` 一律 `syntax error`；这正是「后台脚本永远秒退」。
2. **双引号引发提前展开**：`json.dumps` 产出双引号包裹，命令内的 `$VAR` 在**外层** shell
   （`exec bash -c "…"`）就被展开（多为空），跑到内层已失真。

即：**任何想用 `$变量` 或跨行的后台命令都跑不起来**，只有一行、无变量的命令侥幸可用。

### 修复

- `sandbox.py` 两处 `bg()`（`HostBackend` / `RlimitBackend`）：`json.dumps(command)`
  → `shlex.quote(command)`。`shlex.quote` 产出**单引号**包裹、**保留真实换行**，
  两个隐患同时消除（`$VAR` 不再被外层展开，多行照常）。
- 移除因此不再使用的 `import json`。
- **缺陷类回归防线**：`tests/test_sandbox.py` 新增
  `test_background_multiline_command_runs`（多行 for + 变量，真跑一遍断言输出）与
  `test_background_script_keeps_real_newlines`（生成脚本不得含字面量 `\n`）。
  断言基于**行为**而非字符串比对，避免"纸面具备"。
- 系统提示补一句同族判据（`skill_agent/agent.py`）：后台命令秒退先怀疑"被包进 shell
  却没被正确引用"，且多行/含变量的后台命令必须**端到端真跑一遍**再看结论。

### 影响

- 后台长任务（WGS/GWAS 编排脚本、监测循环）恢复可用；
- 之前只在「多行 或 含 `$变量`」时才触发，故一行命令的既有用例始终是绿的 —— 这也是它长期潜伏的原因。

### 主题二：并发池用 `kill -0` 轮询，不再教 `wait -n`

- **现象**：样本伪并行池用 `wait -n` 控并发时，样本被**一次性全部启动**（实测 162 个
  fastp 全在同 1 秒内启动，load average 冲到 663）。
- **根因**：本机 `/bin/bash` 是 **4.2.46**，而 `wait -n` 是 bash **4.3** 才有的选项。
  实测 `bash -c 'true & wait -n'` → `wait: -n: invalid option`（rc=2）。在 `set -e`
  下该行**当场退出**，并发池整体失效。
- **关键事实（推翻一条已登记的兜底）**：**本机并不存在可用的 conda bash** ——
  `envs/Agent/bin/bash` 与 `<conda>/bin/bash` 都没有，各 `conda-meta/` 里也没有 bash 包；
  把 `envs/Agent/bin` 前插 `PATH` 后 `which bash` 仍是 `/bin/bash`。
  故 `environment/` 里"靠 conda 的 bash"的说法是一条**跑不通的兜底**，已就地订正。
- **修复**（8 处命中，全部改为 `kill -0` 轮询 pid 池 + `sleep`，在 4.2 上可移植）：
  - `skills/wgs-express-align-sort/SKILL.md`：并发池段改写并注明为何不能用 `wait -n`；
  - `skills/wgs-express-server-detect/SKILL.md`：核心原则 "使用 `wait -n`" → **禁止使用**；
  - `skills/wgs-express-fastp-qc/SKILL.md`：错误预防清单新增第 7 条；
  - `environment/README.md`：依赖表去掉 `bash >= 4.3`；故障排查表改指 `kill -0`；
  - `environment/check_env.sh`：bash 版本检查不再告警（只报信息）；
  - `environment/install.sh`：从 `LOCAL_TOOLS` 移除 `bash>=4.3`，删掉"conda 装了 bash"的提示。
- **缺陷类回归防线**（`tests/test_defect_class_guards.py`）：新增两条按**写法**扫全仓的
  判据 —— `test_no_doc_prescribes_wait_n_for_concurrency`（扫全部 skill 文档 +
  三份 `environment/`）与 `test_deploy_docs_do_not_claim_a_conda_bash_exists`。
  两条都拆出 `_pred_*` 谓词并由自检证明"会红且不误伤"。**坏样本逐字取自修复前的真实语料**。

### 探针订正：`stage_verify_probe` 的 G10a-5 因 v0.5.0 共享骨架重构而过期

- `G10a-5` 原本断言 `'"read_totals": dict(self.read_totals)'` 出现在 `stage_verify.py`
  里。v0.5.0 把 `Report` 骨架抽到 `skills/_shared/verify_core.py` 后，**写入侧那句搬走了**，
  于是该判据在**未变异的代码上恒为红**（判据的对象已不在它扫的文件里 —— 与"同一个断点
  的两端各说各话"同形：写入侧在 A 文件、判据只在 B 文件里找）。
- 现按**职责**拆成三条：`G10a-5a` 从**真实导入的** `Report.as_dict` 回溯其所在文件
  （不写死文件名，骨架日后再搬判据跟着走）、`G10a-5b` 填充侧、`G10a-5c` 读取侧。
  探针由 **63/64 → 64/64**（`FAILED: 0`）。

### 测试与验证

- **全量回归 1157 passed, 1 skipped**（`tests/`；GWAS E2E 因本机无 gemma 按显式开关跳过）。
- **变异验证**（每条都实跑过，确认指名的那条会红）：
  - `sandbox.py` 还原 `json.dumps` → `test_background_multiline_command_runs` 与
    `test_background_script_keeps_real_newlines` **双红**，报错逐字复现现象段
    （`syntax error near unexpected token 'do'`、字面量 `\n`、`$X` 被掏空）；
  - `check_env.sh` / `server-detect SKILL.md` 还原 `wait -n` 处方 → 两条新防线**分别指名变红**；
  - `verify_core.py` 写入侧改空字典 → `G10a-5a` 红；`stage_verify.py` 读取侧键名改坏 → `G10a-5c` 红。
- **探针**：`stage_verify_probe` 64/64（`FAILED 0`）；`verify_fix_probe` 64/64。
- ⚠️ 诚实说明：本条订正了 `environment/` 里一条**已登记的边界**（"本机靠 conda 的 bash
  绕开 4.2"）——它是**空的**。按本仓约定，推翻已登记边界属一级事件，故此处与
  `environment/README.md` 均就地作废并注明日期，而非静默改写。

---

## [0.7.0] — 2026-11-10

**主题：后台任务不再锁死对话、删除只给命令不动手；顺带修掉两个前端崩溃点。**

> 为什么是 0.7.0：新增「后台任务看门狗（主动汇报）」与「删除红线」两条能力，
> 并改变前端运行中交互（排队而非丢弃），属 `MINOR`。

### 后台任务看门狗：跑完自动汇报，不用用户再发消息

- `Bash background=true` 启动后，把 `task_id / 日志 / pid` 登记到当前 Web 会话；
- 看门狗每 **5 秒**检查一次：pid 对应进程是否还活着（`/proc` starttime 防 pid 复用，
  僵尸进程算退出）；进程结束且会话空闲 → 自动起一轮 `[系统] 后台任务已结束…`，
  让 agent 读日志、核 `.done`/`.verify` 并汇报；
- 会话正在跑时等待，不打断；已通知任务落盘 `~/.skill-agent/bg/<sid>.json`，重启不重复；
- 前端把 `[系统]` 消息渲染成蓝色通知条，并轮询新 Run 自动附着（切到别的会话也能看到左栏更新）。

### 运行中不再锁死对话框

- 系统提示 + Bash 工具说明：**后台启动后立即结束本轮**，不要 `sleep`/`TaskOutput` 轮询等待；
- 硬门：同一轮里已启动后台任务后，再执行前台 `sleep` 会被直接拒绝，并提示「直接结束本轮」；
- 前端：运行中按 Enter **排队**（不再丢弃、也不再误触停止），当前轮结束后自动发送；
  停止按钮仍可单独中断本轮。
  （实测事故：模型启动后台后自己跑 `sleep 23`，整轮卡 23 秒、用户无法输入。）

### 删除红线：只给命令，不动手

- 直接执行 `rm` / `rmdir` / `unlink` / `shred` / `find -delete` / `git clean` / `git rm`、
  `bash -c "rm..."`、Python `os.remove` / `shutil.rmtree` 一律**拒绝**；
- 拒绝时把命令原样返回给用户，由用户本人复制到终端执行；
- 系统提示写死这条红线，模型不会反复重试。
- 边界：技能脚本**内部**的清理（如管线模板 `rm -f .failed`）不在拦截范围，避免破坏现有管线；
  拦截针对 agent 直接执行的删除命令。

### 前端稳定性

- **流式半截表格 OOM**：`md()` 对「表头已到、分隔行未到」的 `|` 行没有分支消费，
  `while` 不推进且每轮 `push("<p></p>")` → 渲染进程 OOM（Chrome dump 异常码 `0xE0000008`，
  dump 含 `127.0.0.1:8787`）。修复：`|` 行退化为段落 + 全局 `guard` 兜底；
  回归用例 `tests/test_ui_markdown_stream.py`（删掉兜底 → 用例红）。
- **跨会话权限漏弹窗**：共享 `cfg.permission` 被 A 会话改成 ask 后，B 会话的
  `set_params` 会跳过同步自己的 `tools.permission`，导致 B 里删除命令不弹确认。
  修复：每个会话按请求同步自己的 `tools.permission`；回归用例
  `tests/test_web_session_permission.py`（还原旧逻辑 → 用例红）。
- 危险命令覆盖扩展到 `rm -r/-fr/-R/--recursive/--force`、`find -delete`、`shred`
  （实测模型用 `rm -r` 绕过了只匹配 `rm -rf` 的旧规则）。

### 测试

- 全量 **1158 passed**（0.6.1 为 1144）；新增 6 个测试文件：看门狗、后台登记、删除红线、
  阻塞守卫、流式表格、跨会话权限。
- 变异验证：删掉 `|` 兜底 → 流式表格用例红；还原旧 `set_params` → 跨会话权限用例红。

---

## [0.6.1] — 2026-11-03

**主题：上游 5xx 的报错要说人话；同一 IID 多 FID 的提示要指向 FID/映射表。**

> 为什么是 0.6.1：只改错误文案与提示，不改任何判据、格式或行为，属 `PATCH`。

### 上游 502/503/504 的文案（实测事故）

中转站（New API）的 `/v1/*` 上游挂掉时，nginx 返回整页 502 HTML。旧文案有两个问题：

- 重试已经耗尽，界面还在说「将自动重试」—— 这是在撒谎；
- 把整页 `<html>…</html>` 原样倒给用户，看不出到底哪里坏了；
- 5xx 一律标成「过载/限流」，而 502 实际是**上游服务端不可用**。

现在的行为：

- 重试耗尽 → `HTTP 502(上游服务端错误，已重试 4 次仍失败)：502 Bad Gateway（上游网关返回 HTML 错误页，不是本机 Agent 的报错）。502 表示上游网关/模型服务不可用…检查中转服务，或更换 base_url/模型`；
- HTML 错误页只保留 `<title>`，不再输出标签；
- 5xx 与 429/529 分开标注（前者是服务端错误，后者才是限流/过载）；
- 重试耗尽后的异常标为 `retryable=False`，避免上层再重试一轮。

### `gwas-pheno-align` 的重复 IID 文案

同一 IID 出现在多个 FID 下时，旧文案说「归一化碰撞，请收紧 --normalize」—— 方向是错的。
现在区分两种成因：

- `collision.dup_iid` → 「同一 IID 出现在多个 FID 下…请改用 FID_IID 或映射表；这不是归一化的问题」；
- `collision.norm_iid` → 才提示收紧 `--normalize`（如 `A12`/`B12` 被 digits-only 撞成 `12`）。

### 测试

- 新增 4 条：HTML 错误页摘要化、502 重试耗尽文案、重复 IID 文案指向 FID、对齐 skill 的 dup_iid 判据。
- 全量回归 **1144 passed**。

---

## [0.6.0] — 2026-11-02

**主题：给 GWAS 补上「第 0 步」—— 表型与基因型先对齐、差异全部落盘、用户确认后才继续。**

> 为什么是 0.6.0：新增一个技能 + 一个新的管线阶段（S0.2），且 S0.5 的行为有可观察
> 变化（支持 `--keep` 与 `--keep-file` 门禁）。按「版本号约定」属 `MINOR`。

### 新增技能：`gwas-pheno-align`（GWAS Stage S0.2）

实际项目里，表型文件和基因型数据的样本名**经常对不上**（前缀、大小写、补零、全角、
空格、`FID_IID`、Excel 把 `001` 读成 `1`……），而"谁对应谁"往往只存在于口述或一份
手工维护的对应表里。本 skill 把它做成可复核、可复现的一步：

- **分档匹配**（逐行记录规则）：显式映射表 → 精确（IID/FID/`FID_IID`）→ 声明式规范化
  （trim/全角/大小写/前后缀/补零/dedup-suffix）；**模糊候选只建议，不自动采用**。
- **两边多出来的样本都接受**（取交集），但**对应关系不能乱**：一对多、重复、
  归一化碰撞（`A12`/`B12` → `12`）一律 hard，写入 `ambiguous.tsv`。
- **重复个体默认拦下**；显式 `--dup-policy mean|first|last` 才聚合。
- **匹配率过低**只标记 `needs_confirmation`（不阻断），报告里醒目提示。
- **对齐之后强制用户确认**：`approve` 记录参数与产物哈希；下游 `check` 校验，
  产物改动后旧审批**自动失效**；被 hard 拦下的对齐不允许审批。
- 产物：`keep.txt`（交集）、`pheno_gemma_<trait>.txt`（**单列、按基因型顺序** ——
  修复历史"三列表型喂 GEMMA 导致全 nan"的同源问题）、`pheno_mvp.txt`、
  `covar_mvp.txt`、`mapping_used.tsv`、`unmatched_{pheno,geno}.tsv`、`ambiguous.tsv`、
  `pheno_aligned.csv`、`align.params.json`、`align.report.json` / `align_report.md`。

### 接线：S0.2 进管线，S0.5 用 keep 固定分析集

- `gwas-pipeline` 新增 S0.2 阶段（S0 之后、S0.5 之前），并写明"对齐后必须用户确认"；
- `gwas-qc-filter` 模板新增 `PHENO_KEEP`：有 `keep.txt` 就用 `plink --keep` 固定分析集，
  没有则保持原行为；
- `gwas_verify.py` 新增 `--keep-file`：S0.5 的输出样本集必须**正好等于** keep（多/少都 hard），
  并校验输出 ⊆ 输入 —— 防止"keep 传了却没生效"。

### 可移植性（给其他人用）

- **去掉 pandas 依赖**：csv/tsv/txt 用纯标准库读，xlsx 仅需 `openpyxl`（Agent 环境已含，
  缺失时给出明确安装/转存提示）。测试耗时从 12.8s 降到 3s。
- **中文 CSV 编码兼容**：UTF-8（含 BOM）→ GB18030 → replace 兜底，避免 GBK 文件被按
  UTF-8 硬读后 ID 静默损坏。
- **无本机路径硬编码**：脚本内不出现 `/home/`、`/data1`、`anaconda` 等；新增用例直接扫描
  源码，未来加回去会当场红。任意工作目录可运行（路径全靠参数传入）。
- **表格列数校验**：某行列数与表头不一致直接报错（列错位会静默把性状对到错误的人）。
- 统一技能数量漂移：`requirements.txt`(21)、`environment/check_env.sh` 与
  `environment/README.md`(18) 全部改为实际值 **19**。

### 测试与证据

- 全量回归 **1141 passed**（0.5.0 为 1073）。新增 `tests/test_pheno_align.py` **28 条**
  （Excel / CSV / TSV / 空格分隔 / GBK / VCF / fam；归一化、映射表、重复/一对多/碰撞、
  常量性状、协变量缺值、审批链路、任意 cwd、无 pandas/无硬编码），以及 S0.5 的
  keep 交接 **2 条**。
- **真实数据回归**：`IMF表型.xlsx`(161) + `gwas_sub.fam`(162) → 匹配 161、基因型独有
  `et231`；`mvp_pheno.tab`(162) → 值域告警 `et231 = 11.5881`（同列真实范围 0.68~6.06）。
- **变异验证 3 条全部指名红**：重复不拦、碰撞不报、不校验产物哈希。
- `docs/test-matrix.md` 补 `VERIFY-45`，条目 **170**。

---

## [0.5.0] — 2026-11-02

**主题：把「完成」与「通过」从**承诺**变成**可验证的结论** —— 并把 GWAS 的七个阶段全部接上结果校验。**

> 为什么是 0.5.0：本版新增两类**对外可观察的能力**（编排层硬门禁、GWAS 七阶段校验器），
> 且有一处**行为收紧** —— 以前"有 `.done` 就算完成"的状态，现在会因缺报告被判
> 「未校验、不推进」。按本文件「版本号约定」属 `MINOR`。

### 新增：编排层硬门禁 —— `.done` 必须配一份可采信的报告

在此之前，「阶段脚本先校验再写 `.done`」只是**模板的承诺**：漏抄收尾段的脚本、旧版本脚本、
手工 `touch` 的 `.done`，编排层都认。承诺在模板里，运行时没有任何证据。

现在编排层自己再核一遍 `.verify/<stage>.json`：**存在、可解析、`stage` 匹配、`pass=true`、
`checks` 非空**。四类一律不采信并给出原因码：

| 原因码 | 含义 |
|---|---|
| `missing` | 报告不存在或不是合法 JSON |
| `stage_mismatch` | 报告里的 `stage` 与本阶段不符（拿到了别的阶段的报告） |
| `blocked` | `pass=false` 却写了 `.done`（标记与报告互相矛盾） |
| `empty` | `checks` 为空 —— 一条判据都没跑，等于没校验 |

规则落在**三个站点**且逐字同源：WGS §2.5 自动推进、WGS 场景 B 恢复检查、GWAS 场景 B。
只改一处等于没改 —— 用户从不同入口查状态会看到不同结论，这一条由词汇一致性 + 执行级用例钉住。

- **安全阀**：尚未接入校验器的阶段报「🟡 已完成但未接入校验」，既不卡死也不假装已校验；
  GWAS 的 `GATED_STAGES` 与校验器注册表由测试**双向同步**（加了阶段忘了接线 → 指名红）。
- **存量 run**：0.4.0 之前跑完的阶段会显示「未校验」。校验器只读、可就地重核
  （`stage_verify.py --stage ... --run-dir ...`），不需要重跑管线。

### 新增：GWAS 七个阶段的结果校验

新增 `skills/gwas-pipeline/scripts/gwas_verify.py`（S0 起逐步扩到 S1–S5），
与 WGS 门禁**共用** `skills/_shared/verify_core.py` 的 hard/warn 语义与报告格式：

| 阶段 | 核心硬判据 |
|---|---|
| S0 `00_format_convert` | `.bed` 字节数 == `3 + n_var×⌈n_ind/4⌉`（格式等式，抓截断）；魔数；样本集 == 输入 VCF（认 5 种命名约定） |
| S0.5 `00.5_qc_filter` | 输出 bfile 结构；`0 < out ≤ in`；样本守恒；**过滤后实测值**证明 `-maf/-geno/-hwe` 生效；QC 报告行数 == 位点数 |
| S1 `01_kinship_pca` | eigenvec 行数/ID 集合 == 样本集；eigenval 降序且 PC1 > 0；GRM/对称矩阵形状；回退路径（无 gcta64）如实标「未核对」 |
| S2 `02_gemma` | `p_wald` 可解析 ≥ 90%；**beta 不得整列 0**；结果位点数 ≤ 输入；`##` 元信息与实际行数对账 |
| S3 `03_mvp` | 每 trait×method CSV；P 列按名定位；P 可解析 ≥ 90%；**三种方法位点集合一致**；P 不得全等 |
| S4 `04_visualize` | 图按**文件头**验真；**显著位点清单可由上游结果按阈值重算**；区域基因型行数 == 区域位点数 |
| S5 `05_ld_block` | 区域位点 ≥ 10（工具会除零）；SVG 含 `<svg`；`.site.gz` 非空；`.blocks.gz` 可解压；峰顶位点在上游结果中 |

七份阶段模板全部加上收尾门禁（统一守卫形态）；`run.params.json` 契约补齐
`bfile / grm_prefix / pca_prefix / assoc / trait / methods / csv_dir / map / source /
sig_file / images_dir / region / out_prefix` 等键。

### 重构：`verify_core.py` 共享骨架（纯搬移）

把 `Report` / `Check` / `need_tool` / `run` / `have` / `parse_samples` / 阶段注册从
`stage_verify.py` 抽到 `skills/_shared/verify_core.py`，WGS 与 GWAS 共用一套语义 ——
两套实现必然漂移，而本仓库已把「同一个断点的两端各说各话」列为根因 D。

**纯搬移的证明**：111 条 WGS 用例改前改后全绿；且在「缺 BAM」与「缺 samtools」两种场景下，
旧/新校验器的 stdout 与 `.verify/*.json` **逐字节一致**（连缺工具文案都一致）。
搬移时有 3 条防线因为"推导源变了"被更新（`have()` 定义处、`tool()` 探测位置、门禁范围注释），
都已就地改写而不是删除。

### 修复：真实产物暴露的三处「假成功」

1. **GEMMA 结果是废的，却一路被当成正常结果**：历史 `gwas_sub_GWAS.assoc.txt`
   12563 行、`p_wald` **全 nan**、`beta`/`se` **全 0**，当时没有任何环节发现。
   根因实测：GEMMA 的 `-p` 是**单列值**文件；给成 `FID IID value` 三列时 GEMMA
   **rc=0、不报错**，但 `vg=ve=0`、结果是全 nan。原模板甚至没写 `-p`，错误预防表还写着
   "三列即可" —— 已修模板（`-p` 单列，`-gk 2` 也要 `-p`）与文档，并补**真 GEMMA 端到端**
   （单列 → 通过；三列 → 被门禁拦下）。
2. **显著位点清单是陈旧的**：历史 `sig_MLM.txt` 167 条，按当前 `IMF.MLM.csv` 重算只有
   82 条（多出 85 条达不到阈值）。S4 的「清单 == 按阈值重算」判据会直接拦下。
3. **rMVP 的 P 值不在第 8 列**：真实 CSV 是 9 列，第 8 列是 **SE**，P 列名是
   `IMF.MLM`（第 9 列）。文档有 5 处写死「第 8 列 = P」，按位置取会把标准误当 P 画图。
   已把文档与作图示例改成**按列名取**（`<trait>.<method>`），S3 判据也按名定位。

### 修复：模板与文档（同一根因的其余站点）

- **S1 模板硬依赖 gcta64**（本机没有）：改为文档规定的回退路径 `plink --pca 10`，
  并如实登记「未核对 GRM/亲缘矩阵/图」；PCA 数值产物仍按 hard 判。
- **S2 模板缺 `-p`**、`-gk 2` 也会因 `.fam` 表型为 -9 失败；亲缘文件定位改为
  `ls output/*.sXX.txt` 并显式判空（原 `||` 兜底在 `set -e` 下写法脆弱）。
- **S0 模板在没装 vcftools 的机器上 `${VCFTOOLS} --gzvcf` 直接 rc=127**（且炸在写标记之前）：
  补 `plink --vcf --recode` 回退。

### 测试与证据

- 全量回归 **1073 passed**（0.4.0 为 939）。新增四个测试文件共收集 **130** 条：
  `test_verify_report_is_hard_gate.py`（31）、`test_gwas_verify.py`（36）、
  `test_gwas_gate_template.py`（60）、`test_gwas_e2e.py`（3）。
- **真工具端到端**：真 plink 造 bfile/`--pca`、真 GEMMA 跑 `-gk 2` + `-lmm 1`；
  阳性对照通过、三列表型（历史形态）被拦。
- **真实数据标定**：20000 SNP × 162 个体 → `.bed` 820003 字节与等式吻合；
  未过滤数据声称"已过滤" → 3 条 hard 同时红；真过滤后 18290 位点全绿；
  `ld_gwas` 产物（14 个位点、0 block）通过 + 1 条 warn。
- **变异验证 9 条全部指名红**：`bed.size`、`qc.maf`、清陈旧 `.failed`、编排层门禁四类
  （恢复回 0.4.0 时 14 条红）；`pca.rows`、`assoc.p_valid`、`methods.snp_set`、
  `sig.matches`、`region.size`。
- `docs/test-matrix.md` 补 `VERIFY-35..44`，条目 159 → **169**。

---

## [0.4.0] — 2026-10-29

**主题：根因 D ——「同一个断点的两端各说各话」。七条缺陷，每一条的两端各自都自洽，
放一起才矛盾。**

第二轮对抗审计（7 条 `STILL_PRESENT`）全部属于这一根因。它的阴险之处在于：
**任何单侧阅读、任何单阶段的测试都发现不了它** —— 文档 A 是对的、代码 B 也是对的，
只有把 A 和 B 放在一起才看得出它们说的不是一件事。七条各是它的一个面：

| # | 一端 | 另一端 |
|---|---|---|
| G02 | 围栏自称"可逐字照抄" | 引用了自己从没定义的 `${LOG_DIR}`/`log_info` → 照抄即 rc=1 |
| G03 | resume 用 `[ -f ]` 判"产物好了" | 门禁的 `have()` 要**非空**（0 字节算不存在）→ 重跑永久卡死 |
| G04 | 文档说整数 `0` = "明确不做此判定" | 代码按"非正整数"判畸形 |
| G05 | 四态判定先看 `.done` | 陈旧 `.done` + 存活 pid 被报成"已完成" |
| G06 | fastp 声明"clean FASTQ 是 Stage 1 的输入" | align-sort 的契约写**原始** FASTQ → 静默消费错的那一份 |
| G07 | 校验器读 `min_variants_indel` | Stage 0 的 schema 里没有它，也没被授权自造键 |
| G08 | docstring 示范"由阶段脚本调用" | 同一段示范 `conda run`（阶段脚本已在 conda 内）→ rc=127 |

> 为什么是 0.4.0 而不是 0.3.2：按本文件「版本号约定」，本版新增了**能力**
> （新 CLI 参数 `--prev-reads-file` 之外，本批新增多条门禁判据与一个 CLI 参数
> `--witness`/`--no-witness` 体系）→ `MINOR`。且三项**破坏性**的口径变更：
> 四态判定的优先级、`min_variants` 的 `0` 语义、`fastq_dir` 的决定权。

### 修复：七条「两端各说各话」，逐条

- **G02 照抄面引用了自己没定义的名字** —— `gwas-format-convert` 的 SESSION-SAFE 围栏
  改用 `$(dirname "${LOG_FILE}")`（与 6 个兄弟 skill 逐字相同），未定义的 `log_info` 换 `echo`，
  并补 `IN_VCF_GZ`/`PREFIX` 两个运行期占位（**只修前两处照抄仍 rc=1**）。提交前自查发现
  **同类残留未铺开**：6 份 gwas 兄弟模板另有 41 处未声明占位符、`gwas-ld-block` 缺 `source env.sh`，
  已一并补上。
- **G03 resume 判存在性比门禁松** —— 三处守卫 `-f` → `-s`，并写明"内容级问题 `-s` 覆盖不到"
  的边界。防线**从校验器源码推导**门禁的"存在"是什么，门禁将来收紧它会跟着收紧。
- **G04 `0` 的语义** —— 拆开 `raw <= 0` 单分支。豁免必须写成**整数** `0`：
  `False == 0` 与 `0.0 == 0` 都为真，类型写错必须留在畸形分支。
- **G05 四态判定顺序 + 开工清陈旧 `.done`** —— 判序改为 `.failed` → **pid 存活** → `.done`
  （两个站点）；阶段脚本**开工先清自己的 `.done`**（写 `.pid` 之前），与收尾清 `.failed` 成对。
  另补产物 glob 的空目录守卫。
- **G06 交接两侧对齐** —— align-sort 补输入契约表 + 逐样本赋值围栏（`R1`/`R2` 此前全仓无赋值点）；
  fastp 的 `sample_numbers`（**该键不存在**）改为 `samples`/`sample_names` + 空名单兜底；
  params-propose 补 `fastq_dir` 决策表；`reads_anchor` 的失败文案改掉错误前提。
- **G07 `min_variants_indel` 进 schema** —— 正规通路此前**无法声明**这个键，
  只能由校验器在 warn 里"教用户怎么写"。补语义三分说明（正整数 / `0` / 畸形），
  并点明不拿 SNP 标量去判 INDEL 的理由。
- **G08 docstring 示范与自述环境冲突** —— 改为裸 `python "${VERIFIER}"`，
  并补一整段机理（`conda run` 把 PATH 收窄成 `envs/Agent/bin`，那里没有 conda 可执行文件）。

**G01 保持不修**（用户裁定）：GWAS 管线整条没有阶段门禁。这是**已知边界**，
只维持 `docs/test-evidence.md` §11.6 的披露 —— 不假装它被解决了。

### 测试与证据

- **32 条变异，全部指名命中**（G02 **7**、G03 1、G04 4、G05 7、G06 7、G07 2、G08 2）：
  每条修复都验证了"还原它会让**具名**的 pytest nodeid 变红"——`rc != 0` 不算数
  （收集期错误 rc=4 会伪装成命中）。每次都按 md5 校验还原。
- **新增 6 条防线**，全部**按写法扫全仓**（不写死清单，从机器可读源推导目标集）：
  `test_bash_fences_do_not_reference_undefined_names`、
  `test_resume_guards_are_at_least_as_strict_as_the_gate`、
  `test_every_verifier_params_key_is_declared_in_the_schema`、
  `test_four_state_verdict_checks_pid_alive_before_done`、
  `test_stage_template_clears_stale_done_at_start`、
  `test_product_globs_guard_against_empty_directory`、
  `test_producer_output_form_appears_in_consumer_input_contract`、
  `test_stage1_input_claim_declares_selection_rule`、
  `test_nested_conda_run_demos_have_stage_context`。
  每条都带**判别力自检**（坏样本必红、好样本不误伤、并断言自己"推导出了东西"以防空转）。
- 全量回归 **939 passed**。逐条证据见 `docs/test-evidence.md` §11.12。

> **⚠️ 提交前的自查推翻了自己：G02 的防线第一版**自己**就是「纸面具备」。**
> 一份外部设计工作流对刚造好的防线提了质疑，逐条实测后**三条全部成立**：
> - 判据 (B)"调用 `log_*` 而全文档无定义"**判别力实测为零** —— 它不按名匹配（文档里
>   有**任意** `log_*()` 定义就整体放行），且正则的 `^` 要求 token 在**行首**，而全仓
>   **41 处真实调用里 33 处是缩进的**（全在失败分支 —— 正是它声称看住的地方）。
>   把 `wgs-express-filtering` 的整段定义删掉，谓词**仍返回 `[]`**。
>   更坏的是：判别力自检的坏样本恰好写成无缩进形式，两次变异注入的也是无缩进调用 ——
>   **自检与变异一起掩盖了它**。
> - 注释里写的"宽版 137 处命中"**任何口径都重算不出来**（实测 253 次出现 / 97 对 / 213 行）。
>   **写进代码注释的数字也是断言**，后人会照引。
> - 同类残留**没有铺开**：新判据 (D) 上线即抓出 **6 个 gwas 兄弟模板共 41 处**未声明占位符，
>   另发现 `gwas-ld-block` 调了 `skills/_shared/env.sh` 的 `sk_ensure_ld_path` 却没 source。
>
> 改法：判据收紧为**按名匹配 + 允许缩进**，新增 (C)/(D) 两条，**每条都配"真实形态"的正控**
> （缩进的失败分支调用、文档已定义**别的** `log_*`、不带 shebang 的片段示例），
> 并断言自己推导出了东西。变异 2 → **7**，全部指名命中。
> 设计方的另一条建议（强制 `log_*` 定义早于使用）复核后**不采纳**：会让 41 处正常的分块写法
> 全部误报 —— 那正是本条防线当初否掉"宽版"的同一个理由。

> **⚠️ 本轮最值得记的一条教训：防线是三次收紧才有效的，而每次收紧都抓出了真东西。**
> - 第一版按"断言单元"判 → 一条变异**溜过去**（把规则挪到下一句、同文件别处仍留关键词）；
>   收紧到"同句"后，立刻抓出一处**真残留**（fastp 的一句无条件断言，原先被下方解释块挡住）。
> - `.py` 侧的"单元"**不能用纯括号平衡** —— 多行 f-string 拼接的每一行各自都平衡，
>   不补「字符串拼接链」展开的话，**修好的代码反倒报红**。
> - 判据一度用 `_exec_code_lines()`（去注释）之外的原文扫描，把**说明文字**当成了实现。
>
> **另一条：本仓有一个跟踪中的符号链接指向仓外的部署副本**（`db_query.py`）。
> 一次变异**穿透**它写进了仓外文件，而 `git status` 全干净、仓内文件也没变 ——
> 直到全量回归报红才发现。已新增 `_repo_py_sources()` 统一跳过符号链接，
> 并只删掉自己注入的那一段（**不整文件覆盖** —— 副本有自己的既有漂移）。

---

## [0.3.1] — 2026-10-28

**主题：v0.3.0 的修复动作**自己**把「怎么跑」的配方弄失效了 —— 补齐并加一道
能自动发现这类脱节的防线。**

> 为什么是 0.3.1 而不是并进 0.3.0：0.3.0 已提交、打 tag、推送到远端，
> 改动已对外可见，不该改写已发布的记录。且按本文件「版本号约定」，
> 这一版是**文档纠错 + 测试补充、不改变对外契约** → `PATCH`。

### 修复：仓库自己的「怎么跑」配方不自足

v0.3.0 把 `tests/test_stage_verify.py` 从「缺工具静默 skip（rc=0）」改成
「缺工具收集期报错（rc=2）」——**方向正确**，但 `docs/test-matrix.md` 第 1 步
那条配方没有 `export PATH`，于是当场从"勉强算绿"变成**照着敲就报错**：

```
cd /home/chenyuxi/skill/agent && /home/chenyuxi/anaconda3/bin/python -m pytest tests/ -q
→ ERROR tests/test_stage_verify.py - RuntimeError: ...（退出码 2）
```

不是配方的文字写错了，而是**一处修复改变了另一处的有效性，而两边没有任何机制
把它们连起来**（本项目的 11.5 号失效模式的第七次换宿主 —— 前六次见
`docs/test-evidence.md` §11.5/§11.6/§11.7）。本机默认 PATH（含登录 shell）上
`samtools`/`bcftools`/`bgzip`/`tabix` **四个都没有**，实测确认。

- 修 `docs/test-matrix.md` 第 1 步：补 `export PATH`，并写明它**不是可选项**、
  给出 `SKILL_AGENT_ALLOW_SKIP_WGS_TOOLS=1` 这条显式跳过出口（会在
  warnings summary 里留告警，不无声跳过）。
- 新增失效模式防线 `_pred_pytest_recipe_missing_tool_env` + 参数化用例
  `test_run_recipes_declare_where_the_wgs_tools_come_from`：扫
  `docs/test-matrix.md` / `docs/test-evidence.md` 的 ```bash 围栏，**跑整目录
  （`tests/`）或点名 WGS 证据文件的配方必须说清工具从哪来**。
  点名单个**非 WGS** 文件不在射程内 —— 它不加载那个文件，本就不需要工具环境。

**只扫面向读者的「怎么跑」文档，不扫 dated 事件报告**
（`test-fix-report` / `session-concurrency-fix` / `rename-to-traitpilot` /
`harness-gap-analysis`）：那些是"某次运行发生过什么"的记录，其中的期望值
（如"期望 196 passed"）本就属于当时，**改它们等于篡改记录**。
这条界限是刻意的，已写进代码注释 —— 否则下一个维护者会以为那是漏判。

### 测试与证据

- `pytest tests/ -q` → **577 passed**（较 0.3.0 的 575 增 2：两条参数化配方护栏）
- `tools/concurrency/verify_fix_probe.py` → **64/64**
- `tools/concurrency/stage_verify_probe.py` → **FAILED 0**
- `tools/concurrency/skill_doc_consistency_probe.py` → **FAILED 0**
- 用例清单 `docs/test-matrix.md` 新增 **VERIFY-27**；逐条实测证据 `docs/test-evidence.md` §11.8

**双向 + 变异实测**（详见 §11.8）：
- 照抄修好后的配方（干净 shell，`env -i`）→ **577 passed**；
  同一条去掉 `export PATH` → 收集期 `RuntimeError`、退出码 2。
- **变异验证**：把 `docs/test-matrix.md` 那条配方回退成旧文本 → 护栏**变红并指名该块**；
  复原 → 全绿。
- 护栏判别力：负控 2 条、正控 3 条（显式跳过声明 / 点名单个非 WGS 文件 /
  pytest 只在注释里）。其中"点名单个非 WGS 文件"这条正控是刻意留的 ——
  过宽的正则会把它误判成缺口，从而把一整类合法配方全拦下，防线只能被关掉。
- 本轮写第一版时把 3 条正控错放进负控槽位，被 `test_guards_actually_discriminate`
  当场抓住（报"漏报"）—— **判别力自检这次抓的是我自己的手误**，正是它存在的理由。

> **这一版的教训**：前三次（11.5/11.6/11.7）都在修"修复没铺开"和"台账记漏了"，
> 这一次是同一个根因的第三种表现 —— **修复改变了别处文档的有效性**。
> 共同的自救办法仍是同一条：**别靠记忆，做一个能自动发现脱节的测量。**
> 补记见 `docs/test-evidence.md` §11.8。

---

## [0.3.0] — 2026-10-28

**主题：把门禁的"假绿"逐个拆掉 —— 判据读派生数据、判据只跑过 PASS、判据根本没被测试触碰，
三种形态在同一个版本里各修一遍。**

> 为什么是 0.3.0 而不是 0.2.1：本版**新加了 4 条 hard 判据**
> （`body_readable` / `genotypes` / `quickcheck` 的失败分支 / `index_drift`），
> 它们能**拦下以前放行的产物** —— 对使用者是可观察的行为变化，不只是一批修修补补。
> 另有一处语义收紧：表型侧 `fail_rate` 在缺 `状态` 列时由**假 PASS** 改为**明说未判定**。

### 修复：判据读**派生数据**而非本体（两个方向都错）

- **BAM 的 reads 数不再采信索引**（`read_count` 曾整条读 `samtools idxstats`）：
  - **陈旧/外来索引 → 放过坏数据**：200 reads 的健康 BAM 覆写成 0 reads 而索引未重建，
    idxstats 照旧值作答 → `[PASS] read_count: mapped=200`、rc=0。
    而 samtools 的 `older than` 警告**只在索引明确更旧时**出现（实测同秒覆写、
    `cp -p` 保留 mtime、外来索引**全都不警告**），故不能靠 stderr 判。
  - **索引漏计 → 拦下好数据**：Parabricks `pbrun applybqsr` 的 `.bai` 在中小输入上
    **系统性漏计**（真容器实测 10/200/300 reads → 索引报 0；1000→971；53296→53215），
    而 GPU 就绪时 parabricks 是文档规定的**默认后端** → 健康 BQSR BAM 被判"空 BAM"硬拦。
  - 修法：**本体计数为准**（`samtools view -c`，顺带就是"中段损坏"的判据），
    索引只作旁证。代价是健康路径多读一遍 BAM —— 刻意取舍，「放过坏数据」与
    「拦下好数据」都比"慢一点"贵得多，且下游 HaplotypeCaller 本就要全量读它。
  - 新增 `{label}.index_drift`(warn)：索引与本体分歧时**报出来**（漏计索引该被当坏产物
    暴露），但判 warn 不判 hard —— BAM 完好、下游可用，只需重建索引。
- **VCF 索引判据从"文件在不在"改为"真的用一次"**：原 `ok = have(vcf+".tbi") or have(vcf+".csi")`
  只判存在且非空，而文案却写"下游无法按区读取" —— 声称保证按区可读性，实际只保证文件在。
  实测四种坏索引全部 `[PASS]` rc=0：外来 `.tbi`（按区读 0 行、全量 3000 行）、纯文本 `.tbi`
  （rc=255）、截断的真 `.tbi`、**陈旧索引**（按区读 0 行、rc=0、stderr 全空）。
  下游 GATK `-L`、`bcftools -r`、`tabix` 会**静默**拿到空结果。
  修法：取全量扫描已知存在的首条记录坐标做一次按区读取，要求 rc=0 且 ≥1 行；
  拿不到坐标时登记"**未做可用性探测**"而非假装判过。
- **表型侧 `fail_rate` 的假 PASS**：缺 `状态` 列时 `n_fail` 取 0、`rate` 取 0.0，
  判据以 **hard 级 `[PASS] fail_rate: 0/3 个样本失败（0.0%）`** 出现在报告里 ——
  它**什么也没断言**，而读报告的人只看到一个绿色的"失败率 0%"。
  触发路径不是边角：`{trait}_phenotype_gwas_gapit.csv` 就是 `Taxa,<trait>` 两列、没有状态列，
  而它正是下游 GWAS 实际消费的文件之一。改为与 `value_range` 一致的处置：**明说未判定**。

### 修复：判据**根本没被测试触碰**（新增覆盖面测量手段）

审计证明"某判据没被测试覆盖"的办法是**强制它永远判 FAIL，看有没有人发现**。
本版把它反过来做成**可自动测量的指标**：给 `Report.add` 打桩记录
`(源码行号, level, passed)`，跑完整套测试后统计**哪些 hard 判据从未登记过 `passed=False`**。

修复前的结果：**hard 判据 42 种，4 种从未见过 FAIL** ——
`body_readable`（中段损坏的 BAM）/ `genotypes`（全 `./.` 或头部缺 `FORMAT/GT`）/
`quickcheck`（缺 BGZF EOF 块）/ `read_totals_recorded`（无失败分支，设计使然）。
这比"判据名有没有被提到"严一层：判据**跑了**，只是只在健康数据上跑过 ——
于是它接错参数、判反条件、把真值写成常量 `True`，整套回归**一个红灯都不会有**。

补 9 条阴性对照后 **4 → 1**。每条都先**自证 fixture 的前提**再断言：
如"中段损坏"必须先证 `quickcheck rc=0 且 view -c rc≠0`，否则测的不是那一层
（否则会"因错误的原因通过"）。9 个变异体逐一验证，**9/9 被捕获且都由指名的那条测试杀掉**。

新增的两条互补判据实测分工（都补了测试）：
| 损坏形态 | `quickcheck` | `view -c` | 拦截者 |
|---|---|---|---|
| 中段损坏（长度/头/EOF 不变） | rc=0（看不见） | rc=1 | `body_readable` |
| 缺 BGZF EOF 块 | **rc=16** | rc=0（照读） | `quickcheck` |

单靠任何一条都抓不全 —— 这正是"两条判据各司其职"的实测证据。

### 修复：WGS 门禁用例**静默跳过**（退出码与"全部通过"无法区分）

`tests/test_stage_verify.py` 原为整文件 `pytestmark = pytest.mark.skipif(...)`。
实测（造只含 python/bash 的 PATH）：`453 passed, 49 skipped`、**退出码 0** ——
在没装 samtools/bcftools 的机器或 CI 上，"整套门禁判据从未运行"看起来与"全部通过"完全一样。

- 改为模块级守卫 `raise RuntimeError`（**缺工具是失败、不是跳过**），消息含四个工具的
  探测结果与当前 PATH、两条可操作修法；确要跳过须**显式**设 `SKILL_AGENT_ALLOW_SKIP_WGS_TOOLS=1`。
- **四个工具都要判**：只判 samtools/bcftools 时，`bgzip`/`tabix` 缺失会让 **6 条**用例
  （combined GVCF / GVCF 身份 / INDEL 下限）**单独静默跳过**，而模块级守卫照样绿 ——
  缺口从大门挪到了侧门。
- 显式跳过路径**也要出声**：用 `warnings.warn` 而**不是** `print(..., file=sys.stderr)`。
  实测不带 `-s` 时 pytest **捕获**收集期 stderr（print 完全不出现），
  而 warnings summary 在默认输出里**必定**打印。
- 立场与产品侧一致：`stage_verify.py` 自己的 `need_tool()` 是 fail-closed 的
  （缺工具登记为 hard 失败），证据侧缺工具也必须拦。

### 文档：把"门禁管到哪"说清楚

`skills/phenotype-extract/SKILL.md` 原写"同一个门禁也可事后对**任意明细 CSV** 跑，
供 GWAS 入口复用"，而下游真正消费的两个 `_gwas_*` 产物**跑不了**：
plink.txt 无表头（`[err] 列 'IMF' 不在 CSV 中` rc=1，即"根本无法复核"而非"值不合格"）；
gapit.csv 无 `状态` 列（`value_range`/`fail_rate` 失去前提）。现收紧为"**明细 CSV**"，
并新增警告块说明两个导出**本身不过门禁**（是投影、不是被校验对象）。

### 测试与证据

- `pytest tests/ -q` → **575 passed**（较 v0.2.0 的 516 增 59）
- `tools/concurrency/verify_fix_probe.py` → **64/64**
- `tools/concurrency/stage_verify_probe.py` → **FAILED 0**
- `tools/concurrency/skill_doc_consistency_probe.py` → **FAILED 0**
- 用例清单 `docs/test-matrix.md`（新增 VERIFY-25 静默跳过 / VERIFY-26 覆盖面测量）；
  逐条实测证据 `docs/test-evidence.md` §11.7

> **这一版的教训值得单独记**：§11.6 的台账声称"33 条审计发现逐条处置"，
> 复核时发现**只覆盖 24 条** —— 记账时按"我记得改过哪些"写，漏掉的正是
> 改动分散在多轮、部分落在更早批次里的那些。更糟的是其中一条被标成"已由上一批覆盖"，
> 而**重新测量后那个判断是错的**。补救办法不是"下次仔细点"，而是**做一个能自动发现遗漏的
> 测量**：正如 v0.2.0 用 `test_defect_class_guards.py` 按失效模式扫全部文档、
> 本版用打桩测判据覆盖面 —— **台账的完整性也必须被测量，而不是被声明。**
> 补记见 `docs/test-evidence.md` §11.7。

---

## [0.2.0] — 2026-10-27

**主题：阶段结果校验门禁 —— 让"中途坏掉"在当步就被拦下，而不是传到下游很久以后才暴露。**

用户诉求（逐字）：「在WGS管线或者表型提取的每一步结束之后，需要对结果值进行校验，
以免出现中途错误还传递到后面步骤」

### 新增：阶段结果校验门禁（Stage Result Verification）

- **`skills/wgs-expressive-pipeline/scripts/stage_verify.py`**：按 `@stage` 注册的阶段校验器。
  每个阶段在**写 `.done` 之前**必须调用它；判据分 `hard`（不过则不写 `.done`）与
  `warn`（只告警，仍写 `.done`）。报告以 JSON 落盘 `{RUN_DIR}/.verify/{stage}.json`，
  同时输出人类可读版本。校验不通过 → 写 `.failed` + `exit 1`，编排层不得推进。
- **六个阶段 skill 的收尾门禁**（fastp-qc / align-sort / markdup-bqsr /
  haplotypecaller / joint-genotyping / filtering）：定位校验器 → 样本名单兜底 →
  调用校验 → 按结果写 `.done` 或 `.failed`。
- **可声明的阈值判据**（`--min-variants` 等）：调用方显式声明即 `hard`；
  未声明则登记 `warn` 并**明说"未做该判定"** —— 既不静默通过，也不误拦健康数据。
- **表型侧出口校验 `skills/phenotype-extract/scripts/validate.py`**：
  在写 GWAS 表型文件**之前**校验（值域 / 失败率 / 全同值 / 样本数 / 重复个体 / 参照相关性）。
  hard 未过 → 不写 GWAS 文件（明细 CSV 与校验报告仍落盘，供排查）。

### 修复：本批次实测踩到的门禁缺陷（V1–V19 + F1–F7，详见 `docs/test-evidence.md` §11）

按**失效方式**归类（每条都先用真实工具复现、再修、修完双向验证）：

- **判据读的不是本体**：`samtools idxstats` 读的是索引而非 BAM（陈旧索引掩盖空 BAM，
  `read_count`/`mapped_ratio`/`mapped_rate` 三条判据同时被骗过）；`dup_rate` 用会**跨行**的
  正则解析 metrics，从库名 `lib1` 里抓走 `1`，把真值 0 报成 100%。
- **判据根本没被触发**：`combined.g.vcf.gz` 缺失时 `if` 没有 `else`，静默通过；
  「变异数异常少」只在 docstring 里、代码里没有任何带宽判据；
  表型侧 `value_range` 在 CSV 缺 `状态` 列时**整条判据从报告里消失**，末尾照样打"✅ 全部检查通过"。
- **判据根本到不了**：裸 `tabix -p vcf` 在 `set -euo pipefail` 下杀死脚本
  （GATK 已自动写索引），健康数据既不写 `.done` 也不写 `.failed`，编排层误判"已中断"；
  `: "${VERIFIER:?}"` 与 `VAR="$(cmd)"` 都会绕过写 `.failed` 的兜底；
  编排层权威模板漏了 `${SAMPLES_CSV}` 的赋值（`set -u` 下 `unbound variable`）。
- **默认路径必拦健康数据**：`pbrun fq2bam` 不传 `--read-group-sm` 时生成写死的
  `SM:sample` 常量读组，而 parabricks 是 GPU 就绪时的默认后端 → 每个样本都被拦。
- **两个产物各造各的**：PLINK 与 GAPIT 两个表型导出走独立构造路径，`--fam` 缺样本时
  一个 3 行一个 4 行，同时写出且无人发现 → 改为由**同一个 `order`** 构造，分歧结构上不可能发生。
- **权威文档说了假话**：编排层判据表把 hard 的 `mapped_ratio` 只以 warn 的"比对率 ≥90%"面貌写出；
  `usage-guide.md` 建议"用 conda 绝对路径"（违反硬规则 #5.1），并称 Parabricks 会自动配好读组（实测为假）。
- **声称可声明、实际无从声明**：`--min-variants` 设计上"由调用方显式声明"，
  但全仓没有任何一处会传它，判据**恒停在 warn** → 补上 `run.params.json` 的 `min_variants` 回落通路。
- **陈旧标记把已修好的阶段报成失败**：成功路径写 `.done` 却不清上一轮的 `.failed`，
  而四态判定优先读 `.failed`。

**修复作用域本身也修了**：上面这批里**三条是已"修好"缺陷在没改到的文件里复发**
（A5→编排层模板、A7→joint-genotyping、A2→usage-guide）。根因是按"这次动过的文件"逐个改，
而缺陷按**写法**传播。故新增 `tests/test_defect_class_guards.py`：**自动发现全部 skill 文档、
按失效模式扫描**（裸 tabix / 读组自动生成主张 / 硬编码 conda 路径 / 样本名单无赋值 /
写 `.done` 不清 `.failed` / 比对率只写 warn / 权威模板自足），将来新增文件自动纳入。
它上线即找出审计自己都没报的**第四处** A2 站点。每条谓词都配**负控 + 正控**自检
（真违规必须抓到、纠正叙述不得误伤），并做过变异验证。

### 新增：版本载体（本文件 + `VERSION` + `--version`）

此前版本号是**纯装饰**（见上方 0.1.0 说明）。现在：`VERSION` 文件是唯一来源，
`__version__` 从它读取，`run.py --version` 与 REPL 横幅都会显示它。

### 测试与证据

- `pytest tests/ -q` → **516 passed**（较上一批 271 增 245：门禁模板 57 + 缺陷类防线 153 +
  探针自检 4 + 校验器 20 + 表型导出 6 + 版本载体 5）
- `tools/concurrency/verify_fix_probe.py` → **46/46**（真 samtools / bgzip / tabix / 真容器）
- `tools/concurrency/stage_verify_probe.py` → **FAILED 0**
- `tools/concurrency/skill_doc_consistency_probe.py` → **FAILED 0**
- 用例清单 `docs/test-matrix.md`（VERIFY-01…25、PROBE-01、VERSION-01）；
  逐条实测证据 `docs/test-evidence.md` §11

> **复核工具自身也被复核了**（第四批的连带发现）：`verify_fix_probe.py` 是"防判据变装饰"的
> 对策工具，审计却发现它自己就有两条恒真断言（陈旧变量 `rc == 1 or rc4 == 1`；
> 判据名只写进说明字符串、不参与断言）。实测把两个 critical 缺陷的检测代码整段删掉，
> 探针仍 `45/45 全绿`、pytest 仍 `49 passed` —— **"阶段 2 只做 markdup 也算通过"这条
> 已修的 critical 缺陷，整套证据链再也发现不了它回归**。现已改为读 `.verify/<stage>.json`
> 的**级别+真值**做断言，并加 `tests/test_probe_selfcheck.py` 静态防线
> （不许引用跨段陈旧变量、不许以 stdout 子串为唯一依据）。

---

## [0.1.0] — 2026-10-15（追溯整理）

**主题：从"依赖 Claude Code 的提示词集合"变成"自带 skills 的独立 Agent"。**

### 新增

- **技能内聚**：技能迁入 `skills/`，模型通过 `Skill` 工具按需加载 `SKILL.md` 指令再执行。
- **独立配置**：`config.json` 作为单一控制面板（凭证 / 模型 / 各可选能力开关）；
  优先级为「环境变量 > `config.json` > 代码默认值」。
- **harness 模块**：M1a 用量采集、M2 终止契约 + 预算熔断、M3 死循环熔断、
  M4 工具注册表/插件、M6 输入校验、M7 工具治理、M8a 权限模型、
  M9 沙箱后端（host/rlimit/docker）、M10 钩子与 trace、M11 幂等去重、
  M12 摘要压缩、M13 会话持久化与恢复、prompt cache、模型降级。
- **Web 前端**（Flask + SSE）：会话列表 / 归档删除 / 历史回放 / 思考折叠。
- **客户端韧性**：429/529/5xx 退避重试 + `Retry-After` 支持 + thinking 流式回调。
- **环境提取**：`environment/` 一键安装与自检脚本；表型 ML 栈独立成 `Phenotype` 环境。

### 之后的迭代（0.1.0 → 0.2.0 之间，均无版本号记录）

- 可移植化：技能改为运行时读取本机环境，去掉写死的 conda / 数据绝对路径。
- 通用化：移除专有物种描述与路径改写工具，数据路径全环境变量化。
- 改名：仓库名与产品名统一为 **TraitPilot**（详见 `docs/rename-to-traitpilot.md`）。
- 修复测试发现的 14 个缺陷（D1–D14，详见 `docs/test-fix-report.md`）。
- 修复会话并发缺陷：切走不再中断、切回看得见、界面解锁
  （详见 `docs/session-concurrency-fix.md`）。
- 对话框解放与上下文预算：弹性轮次、溢出恢复、压缩续跑
  （详见 `docs/dialog-liberation-and-context-budget.md`）。

---

## 版本号约定

`MAJOR.MINOR.PATCH`：

| 位 | 何时递增 |
|---|---|
| `MAJOR` | 破坏兼容：技能契约（如阶段产物文件名 / `run.params.json` 结构）变更，或 CLI 参数语义变更 |
| `MINOR` | 新增能力：新技能、新阶段判据、新 harness 模块、新 CLI 参数 |
| `PATCH` | 只修缺陷：判据修正、文档纠错、测试补充，不改变对外契约 |

**发版清单**：

1. 改 `VERSION`（唯一一处）；
2. 在本文件顶部加一节，写清**为什么值得单独发布**；
3. 跑全量回归：`pytest tests/ -q` + `tools/concurrency/` 下相关探针；
4. 提交并推送后，可选打 tag：`git tag -a v$(cat VERSION) -m "TraitPilot $(cat VERSION)"`。
