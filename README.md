# PaperTrail

面向本地科研文献的可核查证据检索项目。核心设计是“证据账本 + 文献版本谱系”：每条答案论断最终要能回到具体文件版本、PDF 页码和短证据片段。

## 当前阶段

S0–S5 已完成。最终产品体验与证据边界见 [产品契约](docs/product-contract.md)；各阶段记录见 [S0](docs/learning/stage-S0.md)、[S1](docs/learning/stage-S1.md)、[S2](docs/learning/stage-S2.md)、[S3](docs/learning/stage-S3.md)、[S4](docs/learning/stage-S4.md)和 [S5](docs/learning/stage-S5.md)。

更高难度的 P14 诊断集覆盖多步数值推导、跨文献证据聚合、统计结论边界和拒答；其真实模型结果及逐题复核见 [P14 评测记录](docs/learning/stage-P14-hard-evaluation-20261023.md)。

2026-12 增补 P14-01/P14-07 检索侧回归：从 P14 manifest 哈希绑定的四份一页合成 PDF 建隔离索引；BM25 与扩展 BM25 均在 top-5 找到目标文档，所需上下文词项齐全。报告只保存排名、页码、上下文哈希和耗时；这不验证证据引文是否完整，也不代表答案正确。运行 `python scripts/evaluate_p14_retrieval_context.py`；模型调用为 0。结果见 [P14 检索上下文报告](reports/p14-retrieval-context-2026-12-01.json)。

2026-12-02 对冻结 P14 全部 12 题运行 BM25/扩展 BM25 Recall@5/10。原扩展 BM25 的预期引文 Recall@5/10 为 84.21%/89.47%，top-10 完整证据覆盖 7/9 个可回答题。检索报告不测答案或拒答正确性；旧 QA 报告显示 P14-01 可答却在 synthesis/review 阶段拒答，P14-02 已回答且覆盖完整。P14-01 的生成遗漏与审查误拒无法由现有记录区分。P14-07 原题当时缺一条引文。详见 [P14 全集检索复核](docs/learning/p14-full-retrieval-context-2026-12-02.md) 与[逐题报告](reports/p14-full-retrieval-context-2026-12-02.json)。

2026-12-03 将通用计数/中位数同题扩展加入扩展 BM25；不读取题号或 gold。冻结 P14 复核显示 P14-07 top-5 证据从 2/3 升到 3/3；全题 Recall@5 从 84.21% 升至 89.47%，完整证据覆盖从 6/9 升至 7/9。模型调用为 0。它只修复 P14-07 检索覆盖，不代表答案正确率或端到端 QA 已闭环；P14-01 的 synthesis/review 误拒仍未修复。详见[同题修复记录](docs/learning/p14-synonym-repair-2026-12-03.md)与[机器报告](reports/p14-full-retrieval-context-synonym-repair-2026-12-03.json)。

同日 P14-01 四臂首次真实复测发现：dense rerank 将同页不同 chunk 压成一条，必需引文由 3/3 降至 1/3，导致 Rerank/Reflect 误拒。改为按 chunk 去重后，离线四臂都恢复 3/3 必需引文；Rerank/Reflect 两臂真实复测均不再拒答，claim 支持审查通过，Reflect coverage 为 sufficient。模型仍将两臂都标为 partial，未独立评分算术正确性；这证明拒答回归修复，不证明答案完整或准确。修复前后费用上界 `$0.00818772`、`$0.00476796`；累计上界 `$0.54717384 / $1.50`。详见[P14-01 证据路径与 live 复测](docs/learning/p14-01-evidence-path-repair-2026-12-03.md)、[修复后机器报告](reports/p14-01-four-arm-dense-fix-live-2026-12-03.json)。

2026-12-02 对 PT7/PT8/PT10/PT11 公开开发组做离线检索消融：16 道可回答题、20 个目标页、23 个 BM25 变体、0 外部模型调用。扩展 BM25@80 页召回 20/20、精确引文片段召回 18/20；扩展 BM25@20 为 15/20、11/20。页去重和词面元数据重排没有超过扩展 BM25@20。

同日又用 12 篇哈希核验的 CC BY 4.0 PDF 建立隔离索引，在同一 16 题上比较 BM25、离线 BGE 和 BM25+BGE/RRF。页 Recall@5/10 分别为 BM25 55%/65%、BGE 55%/65%、混合 65%/65%；精确短语 chunk Recall@5/10 分别为 40%/50%、30%/45%、混合 50%/55%。本机 CPU 平均/P95 检索延迟分别为 78.578/120.680 ms、181.320/515.071 ms、238.803/353.730 ms；这是单次小样本暖查询测量，不含解析、建索引和模型启动，不能当稳定性能值。混合检索在此已见开发集的 Recall@5 高于两单臂；这些结果不代表答案正确率或盲测收益。未测 LLM rerank、生成/Reflect、拒答准确率、token 成本；外部模型调用为 0。重建分两步运行：先用含 PyMuPDF 的 Python 执行 `--prepare-index-only`，再用含 sentence-transformers 的离线 Python 执行 `--evaluate-existing-index`；临时索引不提交。详见 [PT 公开检索消融](docs/learning/pt-retrieval-ablation-20261202.md) 和[机器可读 BGE 报告](evals/pt7-pt8-pt10-pt11-bge-ablation-20261202.json)。

2026-12-02 扩到 PT5–PT14 的 50 题/30 篇公开 PDF，比较 BM25、离线 BGE、BM25+BGE/RRF。50 题中 45 题可答、5 题不可答；本报告只计 45 题检索召回，不测拒答。页 Recall@5/10：BM25 54.24%/67.80%，BGE 40.68%/45.76%，混合 59.32%/69.49%；混合相对 BGE 的 Recall@5 提高 18.64 个百分点，相对 BM25 提高 5.08 个百分点。精确短语 chunk Recall@5/10：BM25 40.68%/47.46%，BGE 22.03%/32.20%，混合 42.37%/49.15%。平均/P95 延迟：BM25 130.904/185.433 ms，BGE 173.240/237.498 ms，混合 290.640/427.394 ms。该诊断包含曾标为 test_holdout 的 PT6/PT9/PT12，结果已揭盲，不能再称盲测；不含 PT15/PT17 final-paper-disjoint holdout。仅 45 个可答问题，未做稳定负载；不代表答案正确率、拒答质量或生产性能。LLM rerank/生成/Reflect 仍受模型预算与本地运行时阻塞，外部模型调用为 0。详见[50题检索诊断](evals/pt5-pt14-public-50-bge-ablation-20261202.json)。

公开许可组目前有 30 篇论文、50 道题，达到 PT1 设定的规模下限；这个总数包含开发诊断组，不能当作独立测试样本数。PT5、PT7、PT8、PT10、PT11、PT13 与 PT14 是开发诊断组；PT6 首轮 holdout 已暴露。PT9 与 PT12 共 6 篇论文、12 道题，完成一次非盲合并测试；测试后未调参。k=10 时 BM25、向量与混合检索分别命中 7/10、7/10、7/10 道可回答题的至少一个目标页；混合检索完整页覆盖为 7/10。两道跨论文题均未完整覆盖目标页。QA 摘录路径覆盖 5/11 个黄金页，逐字匹配 0/13 条黄金引文；未调用生成模型。这些数值只描述固定的 6 篇论文、12 道题小样本，不支持跨领域泛化或生产质量结论。详见[最终 holdout 评测](docs/learning/final-public-holdout-evaluation-20261023.md)。PT6 结果未用于调参，PT9/PT12 结果也未用于后续调参。PT1 另有 1 篇本地开发论文和 8 道题。公开组来源、许可、页级证据及各开发诊断见 [PT5](docs/learning/stage-PT5.md)、[PT6](docs/learning/stage-PT6.md)、[PT7](docs/learning/stage-PT7.md)、[PT8](docs/learning/stage-PT8.md)、[PT9](docs/learning/stage-PT9.md)、[PT10](docs/learning/stage-PT10.md)、[PT11](docs/learning/stage-PT11.md)、[PT12](docs/learning/stage-PT12.md)、[PT13](docs/learning/stage-PT13.md)与 [PT14](docs/learning/stage-PT14.md)。私有来源仍保存在忽略目录 `.local/`，不会提交或上传。

PT3 合成验收集已冻结，含 2 篇人工构造 PDF 和 6 道新题。冻结清单在 `evals/pt3-synthetic-manifest-20261023.json`；生成器会拒绝覆盖现有冻结文件。模型评测脚本仅索引这两份合成 PDF，并将请求费用写入去重后的本地总账。结果和逐题复核见 [PT3 记录](docs/learning/stage-PT3.md)，演示步骤见 [五分钟演示](docs/demo-5-minutes.md)。

PT4 补齐配置来源版本对账、过期索引清理和证据覆盖显示；本机 Web 与 MCP 仍是单用户。PT5/PT6 收录 6 篇 CC BY 4.0 官方出版者 PDF，两个按论文隔离的 6 题诊断组均有 manifest 与页级哈希。PT6 首轮结果显示，找到目标页不等于检索到完整引文。详情见 [PT4](docs/learning/stage-PT4.md)、[PT5](docs/learning/stage-PT5.md)和 [PT6](docs/learning/stage-PT6.md)。

PT-4 的合成一键演示和离线回归命令见 [PT-4 离线复现与演示](docs/learning/pt4-offline-demo-20261115.md)。它只验证索引生命周期、ACL、引用页和导出边界，不代表 PT-1–PT-3 验收。

PT-3 两题 synthetic-only 四臂复现命令：`.\.venv\Scripts\python.exe scripts\reproduce_pt_synthetic_ablation.py --output reports\pt-synthetic-four-arm-2026-12-02.json`。报告记录 Recall@5/10、引用核验/正确弃答计数与实测延迟；不是答案准确率或真实模型质量，详见 [PT-3 阶段记录](docs/learning/stage-PT3.md)。

## 源资料

2026-12-03 runner v2 把 fake Reflect 作为独立第四臂；引用核验是跨臂共同指标。三题报告：[合成四臂结果](evals/pt-synthetic-four-arm-2026-12-03.json)。只验证合成控制路径，真实模型 rerank/Reflect 指标仍为 `not_measured`。

方案四臂、四项指标和两条坏例的证据矩阵见[升级验收矩阵](docs/learning/pt-upgrade-acceptance-matrix-2026-12-03.md)：当前只有三题合成合同跑满四臂；16/50 题公开开发集均只跑三种检索臂；P14-01/P14-07 的证据路径改动均已无模型同题复测，生成答案仍未复测。

2026-12-03 完成 15 题公开开发集四臂真实生成：220 次请求、费用上界 `$0.09414054`；项目 cap `$1.50`，累计上界 `$0.53421816`，余 `$0.96578184`。四臂 model-reported 完整回答率均为 0/13；正确拒答均为 2/2。此完整率不是独立语义准确率。27 条历史请求仍保留未归属标记，但成本已按完整主快照计入，未知成本 0、未结预留 0；账本允许请求。P14-01/P14-07 的证据路径均已修复但生成回答未复测。详见[15题四臂记录](docs/learning/pt15-public-four-arm-model-2026-12-03.md)和[机器报告](reports/pt15-public-four-arm-model-2026-12-03.json)。

2026-12-03 单人来源核验集含 15 题、12 份 CC BY 4.0 PDF、13 道可答、2 道预期拒答；16 条登记证据短引均通过来源/页码匹配，答案语义未独立复核。离线 BM25/BGE/RRF 页 Recall@5 为 56.25%/62.50%/62.50%。真实四臂生成结果见上方记录；样本是公开开发集，不是盲测，不能外推到生产或未见题。

预算重算：峰值 `$0.006048/请求`；最大 16 次调用/问答。重建账本按 1,715 个去重主快照请求累计 `$0.44007762`，27 笔归因未明但逐笔成本有上界，继续纳入累计额。完整核对报告检查点相符；未知成本 0。四臂评测已把 220 次新请求逐笔预留、结算，总上界 `$0.53421816`，低于 `$1.50` 硬 cap。原损坏账本保留，评测使用独立重建账本。

问答 Reflect 可用 `papertrail ask --no-reflect` 独立关闭，不改变 `--mode` 的 rerank 选择。真实模型 rerank 与 Reflect 指标均为 `not_measured`；fake-provider 合成路径只验证策略合同。

默认只读扫描 `configs/sources.example.yaml` 指定的目录。扫描只计算哈希与 PDF 页级文本统计，不复制或改写源文件。请先检查并按本机路径调整配置，再运行：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.lock
.\.venv\Scripts\python.exe -m papertrail.audit --sources configs/sources.example.yaml --out docs/corpus-audit.md --inventory-out .local/corpus-inventory.jsonl
.\.venv\Scripts\python.exe -m pytest
```

`.python-version` 和 `requirements-dev.lock` 固定测试环境为 Windows x64 / CPython 3.12.14，并锁定直接及传递依赖。若要主动升级依赖，请先更新 `requirements-dev.txt`，再生成并验证新的锁文件。

`.local/` 盘点明细和本地检索数据库包含完整路径/全文，默认忽略且不应提交。`docs/corpus-audit.md` 保存可共享的统计摘要、路径说明和异常清单。PDF、全文抽取物、索引、模型缓存和密钥均不进入 Git。

可将 `.env.example` 复制为 `.env` 配置可选生成模型；本机 Ollama 无需 API 密钥。不要提交 `.env` 或文献盘点产物。

## 阶段路线

1. S0：资料盘点、人工黄金集与基线设计。
2. S1：文本 PDF/笔记解析与 SQLite FTS5 关键词检索基线。
3. S2：本地向量候选、BM25/RRF 检索与增量向量索引；OCR 作为可选回退。
4. S3：证据约束回答、claim 级引文核验和拒答。
5. S4：跨论文比较、版本谱系与冲突对照。
6. S5：Web 学习助手、PDF 管理、个人笔记/回顾、进度和学习报告导出。

每阶段形成独立 Git 提交，提交 message 使用中文。

检索命令支持 `--mode bm25|vector|hybrid|bge|hybrid_bge|hybrid_bge_wide|hybrid_bge_rerank`；LLM rerank 需要配置 OpenAI-compatible model。页面排序实验可用 `python -m papertrail.evaluate --compare --modes hybrid_bge_wide hybrid_bge_rerank ...`。当前保持默认 `bm25`。需要重建潜在向量索引时使用 `python -m papertrail vector-build`。可用 `python -m papertrail index --ocr-fallback ...` 对低文本 PDF 页尝试本机 Tesseract OCR；OCR 文本会标为派生内容，不可直接作为引用。

本机只读 MCP stdio 演示可用 `python -m papertrail mcp --db .local/papertrail.sqlite3 --allow-local-dev-principal` 显式启动。提供 `search_papers`、`get_evidence`、文献元数据资源和原文页资源；工具与资源直读共用集合 ACL，证据调用会重新校验 PDF SHA-256。未注入可信 Principal 时，MCP 工具和资源操作默认拒绝；演示开关只使用固定 `local-dev` 身份，不提供多租户身份认证。个人笔记不会进入 MCP 搜索。

可选本机生成需先启动本机 Ollama 并准备模型，再设置 `PAPERTRAIL_LLM_MODEL`；服务只连接 `PAPERTRAIL_OLLAMA_URL`（默认 loopback `http://127.0.0.1:11434`），没有云端回退。生成 claim 会引用已校验的原文页，并经本机模型逐条审查；模型不可用或没有支持证据时拒答。请把 LLM 支持性判断视为审查信号，不等同于人工核验。

QA 轨迹默认存于本机 SQLite。人工评分用 `python -m papertrail trajectory-rate --db .local/papertrail.sqlite3 --turn-id <turn-id> --rating correct`，可选 `--note` 记录理由；导出用 `python -m papertrail trajectory-export --db .local/papertrail.sqlite3 --out .local/trajectories.jsonl`。导出含问题、回答、引用指针和用户评分，应按本机研究数据管理。

S3 使用 `python -m papertrail ask --db .local/papertrail.sqlite3 --question "你的问题"` 获取经 SHA、页码和原文校验的摘录；通过返回的 `conversation_id` 传给后续 `ask --conversation-id ...` 保留短上下文，或使用 `history --conversation-id ...` 回顾。当前没有配置生成模型，因此 S3 只给出可核验摘录，不自动撰写综合答案。

S4 使用 `python -m papertrail compare --db .local/papertrail.sqlite3 --topic "主题" --claim "待比较论断"` 收集并列原文；通过 `compare-label` 逐条标记 `supports|contradicts|conditions|context|unclear`，也可通过 `compare-gap` 记录用户提出、待复核的研究空白候选。`compare-report` 汇总标注和证据。

启动本机演示工作台：`python -m papertrail web --db .local/papertrail.sqlite3 --sources configs/sources.example.yaml --selection configs/s1-pilot.jsonl --allow-local-dev-principal`，再打开 `http://127.0.0.1:5000`。演示开关仅在 loopback 请求中生效，并让所有请求共享固定 `local-dev` 身份。没有服务端 Principal provider 时，请求默认返回 401；请求 header、query 或 body 不能声明身份。工作数据保存在 `.local/`。

`PRINCIPAL_PROVIDER` 必须由可信服务端认证集成注入。项目当前未接入生产 SSO/认证中间件；本机演示身份不构成生产身份或多租户隔离。
