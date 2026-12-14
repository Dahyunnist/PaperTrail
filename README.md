# PaperTrail

面向本地科研文献的可核查证据检索项目。核心设计是“证据账本 + 文献版本谱系”：每条答案论断最终要能回到具体文件版本、PDF 页码和短证据片段。

## 离线入口

Windows CPython 3.12.14，按下文安装 requirements-dev.lock 后运行 `python -m scripts.demo_verified_turns`。只在新临时目录生成合成 PDF，入库后从 42 换版至 73，追问核对新页与 SHA，旧引用失效，另测一次无证据拒答。默认 BM25，无生成请求。会话绑定用户和租户；旧库空租户记录仅限原用户的空租户身份。

[复跑与恢复](docs/demo.md) · [架构与风险](docs/architecture-audit.md) · [合成轨迹](reports/upgrade-evaluation/verified.json) · [面试说明](docs/interview-notes.md)

## 当前阶段

S0–S5 已完成。最终产品体验与证据边界见 [产品契约](docs/product-contract.md)；各阶段记录见 [S0](docs/learning/stage-S0.md)、[S1](docs/learning/stage-S1.md)、[S2](docs/learning/stage-S2.md)、[S3](docs/learning/stage-S3.md)、[S4](docs/learning/stage-S4.md)和 [S5](docs/learning/stage-S5.md)。

更高难度的 P14 诊断集覆盖多步数值推导、跨文献证据聚合、统计结论边界和拒答；其真实模型结果及逐题复核见 [P14 评测记录](docs/learning/stage-P14-hard-evaluation-20261023.md)。

2026-12 P14-01/P14-07 retrieval-only 回归只用 manifest 绑定的四份一页合成 PDF。BM25 与扩展 BM25 对两题各自 top-5 找到目标文档，所需上下文词项齐全。持久复跑命令：`python scripts/evaluate_p14_retrieval_context.py --work-dir .tmp/p14-retrieval-2026-12-07-persistent-v2 --output reports/p14-retrieval-context-2026-12-07-persistent-v2.json`。`--work-dir` 必须是 `.tmp/` 下唯一新目录，索引、selection 与 config 会保留；报告只含排名、页码、上下文哈希和耗时，标记 `synthetic_only=true`、`model_calls=0`、答案/拒答准确率未评。检索上下文不代表证据引用完整或端到端答题正确。结果见 [P14 持久检索报告](reports/p14-retrieval-context-2026-12-07-persistent-v2.json)。

2026-12-08 对已暴露 PT15 六题做 post-hoc、retrieval-only BM25 检索诊断：五道可答题共六个目标证据页，@5/@10 均命中 4/6 页，4/5 题证据页完整；不可答题未用于拒答评分，模型调用为 0。原 PDF 哈希、数据库完整性及表行数匹配，但本地 PT15 SQLite SHA-256 与预登记值不符；诊断在保留的索引副本上完成，不能当冻结数据复跑或无退化证明。缺同口径历史召回基线；答案正确率、拒答正确率与语义准确率未测。报告和迁移副本：[PT15 post-hoc 诊断](reports/pt15-posthoc-retrieval-2026-12-08.json)。

2026-12-02 对冻结 P14 全部 12 题运行 BM25/扩展 BM25 Recall@5/10。原扩展 BM25 的预期引文 Recall@5/10 为 84.21%/89.47%，top-10 完整证据覆盖 7/9 个可回答题。检索报告不测答案或拒答正确性；旧 QA 报告显示 P14-01 可答却在 synthesis/review 阶段拒答，P14-02 已回答且覆盖完整。P14-01 的生成遗漏与审查误拒无法由现有记录区分。P14-07 原题当时缺一条引文。详见 [P14 全集检索复核](docs/learning/p14-full-retrieval-context-2026-12-02.md) 与[逐题报告](reports/p14-full-retrieval-context-2026-12-02.json)。

2026-12-03 将通用计数/中位数同题扩展加入扩展 BM25；不读取题号或 gold。冻结 P14 复核显示 P14-07 top-5 证据从 2/3 升到 3/3；全题 Recall@5 从 84.21% 升至 89.47%，完整证据覆盖从 6/9 升至 7/9。模型调用为 0。它只修复 P14-07 检索覆盖，不代表答案正确率或端到端 QA 已闭环；P14-01 的 synthesis/review 误拒仍未修复。详见[同题修复记录](docs/learning/p14-synonym-repair-2026-12-03.md)与[机器报告](reports/p14-full-retrieval-context-synonym-repair-2026-12-03.json)。

2026-12-08 按当前索引/ACL/父子上下文代码重跑冻结 P14 全部 12 题的 BM25/扩展 BM25 检索：BM25 Recall@5/10 为 84.21%/89.47%，扩展 BM25 为 89.47%/94.74%；top-10 完整证据覆盖 7/9、8/9。P14-07 扩展 BM25 恢复 3/3 引文。模型调用为 0；答案与拒答准确率未评。新报告与索引在 [P14 持久复跑报告](reports/p14-full-rerun-816cb55830084f6480a7dbfb38e51316.json) 和 `.tmp/p14-full-816cb55830084f6480a7dbfb38e51316/`；runner 要求唯一输出路径及唯一 `.tmp/` 工作目录，不覆盖或删除旧文件。该结果只验证 12 道合成题检索，不替代 P14 端到端 QA 或 PT15 回归。
2026-12-10 在提交 `0b57c0b` 重跑冻结 P14 12 题，manifest 与 gold SHA-256 分别为 `4d1174cb6b90243d52415838dbdbe62913aaab5d47cdf903d63e2d956633a62d`、`3d256ce7f0a7c52fba658c76c3c289ec40288e53f315a3d5e363e91e47f18102`，与 12-03 synonym-repair 报告一致。扩展 BM25 Recall@5/@10 为 89.47%/94.74%，完整证据覆盖为 7/9、8/9；P14-07 从 BM25 2/3 提升到扩展 BM25 3/3，P14-02 为 3/3。模型调用 0。该复跑确认当前分支在冻结合成检索集上保持同等覆盖，不测生成答案或拒答质量。报告：[P14 2026-12-10 复跑](reports/p14-full-retrieval-context-20261210-d7e22b1ea4894dd190cf5523fc487568.json)；索引与配置保留在 `.tmp/p14-full-retrieval-context-20261210-d7e22b1ea4894dd190cf5523fc487568/`。

同日 P14-01 四臂首次真实复测发现：dense rerank 将同页不同 chunk 压成一条，必需引文由 3/3 降至 1/3，导致 Rerank/Reflect 误拒。改为按 chunk 去重后，离线四臂都恢复 3/3 必需引文；Rerank/Reflect 两臂真实复测均不再拒答，claim 支持审查通过，Reflect coverage 为 sufficient。模型仍将两臂都标为 partial，未独立评分算术正确性；这证明拒答回归修复，不证明答案完整或准确。修复前后费用上界 `$0.00818772`、`$0.00476796`；累计上界 `$0.54717384 / $1.50`。详见[P14-01 证据路径与 live 复测](docs/learning/p14-01-evidence-path-repair-2026-12-03.md)、[修复后机器报告](reports/p14-01-four-arm-dense-fix-live-2026-12-03.json)。

2026-12-02 对 PT7/PT8/PT10/PT11 公开开发组做离线检索消融：16 道可回答题、20 个目标页、23 个 BM25 变体、0 外部模型调用。扩展 BM25@80 页召回 20/20、精确引文片段召回 18/20；扩展 BM25@20 为 15/20、11/20。页去重和词面元数据重排没有超过扩展 BM25@20。

同日又用 12 篇哈希核验的 CC BY 4.0 PDF 建立隔离索引，在同一 16 题上比较 BM25、离线 BGE 和 BM25+BGE/RRF。页 Recall@5/10 分别为 BM25 55%/65%、BGE 55%/65%、混合 65%/65%；精确短语 chunk Recall@5/10 分别为 40%/50%、30%/45%、混合 50%/55%。本机 CPU 平均/P95 检索延迟分别为 78.578/120.680 ms、181.320/515.071 ms、238.803/353.730 ms；这是单次小样本暖查询测量，不含解析、建索引和模型启动，不能当稳定性能值。混合检索在此已见开发集的 Recall@5 高于两单臂；这些结果不代表答案正确率或盲测收益。未测 LLM rerank、生成/Reflect、拒答准确率、token 成本；外部模型调用为 0。重建分两步运行：先用含 PyMuPDF 的 Python 执行 `--prepare-index-only`，再用含 sentence-transformers 的离线 Python 执行 `--evaluate-existing-index`；临时索引不提交。详见 [PT 公开检索消融](docs/learning/pt-retrieval-ablation-20261202.md) 和[机器可读 BGE 报告](evals/pt7-pt8-pt10-pt11-bge-ablation-20261202.json)。

2026-12-02 扩到 PT5–PT14 的 50 题/30 篇公开 PDF，比较 BM25、离线 BGE、BM25+BGE/RRF。50 题中 45 题可答、5 题不可答；本报告只计 45 题检索召回，不测拒答。页 Recall@5/10：BM25 54.24%/67.80%，BGE 40.68%/45.76%，混合 59.32%/69.49%；混合相对 BGE 的 Recall@5 提高 18.64 个百分点，相对 BM25 提高 5.08 个百分点。精确短语 chunk Recall@5/10：BM25 40.68%/47.46%，BGE 22.03%/32.20%，混合 42.37%/49.15%。平均/P95 延迟：BM25 130.904/185.433 ms，BGE 173.240/237.498 ms，混合 290.640/427.394 ms。该诊断包含曾标为 test_holdout 的 PT6/PT9/PT12，结果已揭盲，不能再称盲测；不含 PT15/PT17 final-paper-disjoint holdout。仅 45 个可答问题，未做稳定负载；不代表答案正确率、拒答质量或生产性能。LLM rerank/生成/Reflect 仍受模型预算与本地运行时阻塞，外部模型调用为 0。详见[50题检索诊断](evals/pt5-pt14-public-50-bge-ablation-20261202.json)。

公开许可组目前有 30 篇论文、50 道题，达到 PT1 设定的规模下限；这个总数包含开发诊断组，不能当作独立测试样本数。PT5、PT7、PT8、PT10、PT11、PT13 与 PT14 是开发诊断组；PT6 首轮 holdout 已暴露。PT9 与 PT12 共 6 篇论文、12 道题，完成一次非盲合并测试；测试后未调参。k=10 时 BM25、向量与混合检索分别命中 7/10、7/10、7/10 道可回答题的至少一个目标页；混合检索完整页覆盖为 7/10。两道跨论文题均未完整覆盖目标页。QA 摘录路径覆盖 5/11 个黄金页，逐字匹配 0/13 条黄金引文；未调用生成模型。这些数值只描述固定的 6 篇论文、12 道题小样本，不支持跨领域泛化或生产质量结论。详见[最终 holdout 评测](docs/learning/final-public-holdout-evaluation-20261023.md)。PT6 结果未用于调参，PT9/PT12 结果也未用于后续调参。PT1 另有 1 篇本地开发论文和 8 道题。公开组来源、许可、页级证据及各开发诊断见 [PT5](docs/learning/stage-PT5.md)、[PT6](docs/learning/stage-PT6.md)、[PT7](docs/learning/stage-PT7.md)、[PT8](docs/learning/stage-PT8.md)、[PT9](docs/learning/stage-PT9.md)、[PT10](docs/learning/stage-PT10.md)、[PT11](docs/learning/stage-PT11.md)、[PT12](docs/learning/stage-PT12.md)、[PT13](docs/learning/stage-PT13.md)与 [PT14](docs/learning/stage-PT14.md)。私有来源仍保存在忽略目录 `.local/`，不会提交或上传。

PT3 合成验收集已冻结，含 2 篇人工构造 PDF 和 6 道新题。冻结清单在 `evals/pt3-synthetic-manifest-20261023.json`；生成器会拒绝覆盖现有冻结文件。模型评测脚本仅索引这两份合成 PDF，并将请求费用写入去重后的本地总账。结果和逐题复核见 [PT3 记录](docs/learning/stage-PT3.md)，演示步骤见 [五分钟演示](docs/demo-5-minutes.md)。

2026-12-07 对已揭盲 PT5–PT14 公开开发集（50 题、59 证据槽）完成固定 top-50 候选下的 9 组 RRF 权重/k 消融，使用本地 BGE 缓存，外部调用为 0。现有默认 2:1、k=60 没有被其他配置在页与短语 Recall@5/10 上全面胜出，故默认不变；实验只评价检索，不代表答案或拒答质量。逐槽报告和结论见 [PT-2 记录](docs/learning/stage-PT2.md) 与 `.tmp/pt5-pt14-rrf-fusion-20261207-a1/rrf-fusion.json`。

PT4 补齐配置来源版本对账、过期索引清理和证据覆盖显示；本机 Web 与 MCP 仍是单用户。PT5/PT6 收录 6 篇 CC BY 4.0 官方出版者 PDF，两个按论文隔离的 6 题诊断组均有 manifest 与页级哈希。PT6 首轮结果显示，找到目标页不等于检索到完整引文。详情见 [PT4](docs/learning/stage-PT4.md)、[PT5](docs/learning/stage-PT5.md)和 [PT6](docs/learning/stage-PT6.md)。

PT-4 的合成一键演示和离线回归命令见 [PT-4 离线复现与演示](docs/learning/pt4-offline-demo-20261115.md)。它只验证索引生命周期、ACL、引用页和导出边界，不代表 PT-1–PT-3 验收。

PT-3 两题 synthetic-only 四臂复现命令：`.\.venv\Scripts\python.exe scripts\reproduce_pt_synthetic_ablation.py --output reports\pt-synthetic-four-arm-2026-12-02.json`。报告记录 Recall@5/10、引用核验/正确弃答计数与实测延迟；不是答案准确率或真实模型质量，详见 [PT-3 阶段记录](docs/learning/stage-PT3.md)。

## 源资料

2026-12-03 runner v2 把 fake Reflect 作为独立第四臂；引用核验是跨臂共同指标。三题报告：[合成四臂结果](evals/pt-synthetic-four-arm-2026-12-03.json)。只验证合成控制路径，真实模型 rerank/Reflect 指标仍为 `not_measured`。

方案四臂、四项指标和两条坏例的证据矩阵见[升级验收矩阵](docs/learning/pt-upgrade-acceptance-matrix-2026-12-03.md)。后续证据更新：15 题公开开发集已完成四臂真实生成，见下方 PT15 记录；P14-01 已做修复后同题模型复测，P14-07 仅验证检索覆盖。当前没有独立语义准确率；P14-07 生成答案未复测。原矩阵保留为当时快照，不代表当前最新状态。

2026-12-03 完成 15 题公开开发集四臂真实生成：220 次请求、费用上界 `$0.09414054`；项目 cap `$1.50`，累计上界 `$0.53421816`，余 `$0.96578184`。四臂 model-reported 完整回答率均为 0/13；正确拒答均为 2/2。此完整率不是独立语义准确率。27 条历史请求仍保留未归属标记，但成本已按完整主快照计入，未知成本 0、未结预留 0；账本允许请求。P14-01 已完成修复后同题模型复测；P14-07 仅完成检索复测。详见[15题四臂记录](docs/learning/pt15-public-four-arm-model-2026-12-03.md)和[机器报告](reports/pt15-public-four-arm-model-2026-12-03.json)。

2026-12-03 单人来源核验集含 15 题、12 份 CC BY 4.0 PDF、13 道可答、2 道预期拒答；16 条登记证据短引均通过来源/页码匹配，答案语义未独立复核。离线 BM25/BGE/RRF 页 Recall@5 为 56.25%/62.50%/62.50%。真实四臂生成结果见上方记录；样本是公开开发集，不是盲测，不能外推到生产或未见题。

预算重算：峰值 `$0.006048/请求`；最大 16 次调用/问答。重建账本按 1,715 个去重主快照请求累计 `$0.44007762`，27 笔归因未明但逐笔成本有上界，继续纳入累计额。完整核对报告检查点相符；未知成本 0。四臂评测已把 220 次新请求逐笔预留、结算，总上界 `$0.53421816`，低于 `$1.50` 硬 cap。原损坏账本保留，评测使用独立重建账本。

问答 Reflect 可用 `papertrail ask --no-reflect` 独立关闭，不改变 `--mode` 的 rerank 选择。真实模型 rerank 与 Reflect 指标均为 `not_measured`；fake-provider 合成路径只验证策略合同。

2026-12-09 PT15 runner 另提供 `--max-provider-requests N` 原子运行级请求上限与 `--disable-retries`。预算触顶结果记为 `budget_blocked`；部分 QA 记为 `partial`；模型/请求失败记为 `incomplete`，均不计为有效拒答或完整准确率。定向 fake-provider 回归通过；本轮未调用模型、余额 API 或读取 gold/PDF。

2026-12-10 PT15 runner 后续改动为新运行记录安全 QA 诊断：阶段枚举、证据/claim 计数、覆盖项数量、Reflect 状态及错误是否存在。报告不保存问题、答案、引文、覆盖文本或异常正文；既有报告不会被追溯补齐这些字段。request-cap 与评分合同定向套件 **24 passed**，未调用模型。

2026-12-09 按当前代码启动 PT15 15 题四臂复测，在首题的一次 provider 请求后以 `ModuleNotFoundError` 停止；费用上界 `$0.0003084`。本轮不完整，不报告准确率或拒答率。旧评测报告只记录异常类型，没有模块名或堆栈；合成诊断复现了 `all-in-rag` 环境缺少 `fitz` 时的 QA 引文校验异常，但不能证明它就是原请求的确切堆栈。项目 `.venv` 依赖闸通过；当前代码已在付费前检查运行依赖。新版本完整复测尚未完成，不能用 12-03 的历史结果证明 P14 修复后的 PT15 表现。详见[失败运行报告](reports/pt15-public-four-arm-model-2026-12-09.json)与[合成依赖复现](reports/pt15-synthetic-fitz-reproduction-2026-12-09.json)。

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

检索命令支持 `--mode bm25|vector|hybrid|bge|hybrid_bge|hybrid_bge_wide|hybrid_bge_dense_rerank|hybrid_bge_rerank`；LLM rerank 需要配置 OpenAI-compatible model。页面排序实验可用 `python -m papertrail.evaluate --compare --modes hybrid_bge_wide hybrid_bge_rerank ...`。当前保持默认 `bm25`。需要重建潜在向量索引时使用 `python -m papertrail vector-build`。可用 `python -m papertrail index --ocr-fallback ...` 对低文本 PDF 页尝试本机 Tesseract OCR；OCR 文本会标为派生内容，不可直接作为引用。

2026-12-07 增加 schema v6 页指纹、缓存版面块、内容寻址 chunk 和版本映射；旧数据库可回填，旧 FTS 仍为主检索，内容级 FTS 仅影子对照。每页布局 SHA 覆盖块类型、边界框、文本 span 几何/样式、图像尺寸与哈希、页面几何及矢量绘图，捕获文本相同但布局变化；因此每次换版仍提取 PDF 字典和绘图作指纹。布局、文本 SHA、解析器版本、section 前态均匹配时复用解析块并跳过 splitter；布局变化重解析并重建该页 chunk。为兼容旧检索仍创建新版本 chunk 映射及旧 FTS 行。合成布局、删除原子性与现有迁移/S1/ACL/生命周期/S3 相关套件共 97 项测试通过。索引换版事务失败保持所有旧/新 FTS、page maps、共享内容与 revision 原样；删除也同步清理证据，向量工件靠 revision 在下次查询惰性重建。真实库 parity、并发迁移及备份回滚仍未验证。详见[页内容迁移记录](docs/learning/page-content-migration-2026-12-07.md)。

父子上下文通过已授权 child hit 的 section/page chunks 回捞；跨页 section 只取 child 所在物理页块，并随生成上下文携带同 version 的 SHA、页码和 section ID。租户 ACL 在上下文读取时再次校验；不可定位 child 或缺上下文时安全退回 child 引文。parent context 是补充材料，citation quote 始终来自经 SHA/页码验证的 child chunk；表格/公式窗口仍受字符上限约束，不证明 PDF 抽取完整性。

后台索引任务终态的 `progress.index_summary` 保留页复用、重解析、版面解析和耗时聚合数；不暴露文件名、路径或 issue 内容。纯合成合同测试验证状态 API 保留统计。

2026-12-07 离线回归边界：页级增量、布局变更、换版/删除事务回滚、BM25/向量 ACL 前置过滤、父子上下文页码/SHA/租户隔离均有合成测试；本轮安全套件 **104 passed**。单文档增量写入中断也保持旧索引、两套 FTS、共享内容和 revision 原样。测试目录有 P14 检索-only 测试，但 runner 会创建并自动清理临时目录，本轮因保留文件要求未运行；P14 full/evidence-path 测试会加载冻结 gold，本轮未运行。当前没有 `test_pt15*` 专用模块，PT15 历史报告不是本轮回归证明。故本轮不声称 P14/PT15 数据重放或质量复验。

2026-12-09 向量 ACL 补验：新增纯 Markdown 合成回归，确认跨租户高分向量候选不会占用授权用户的 Top-1；它补上既有 FTS ACL 测试未覆盖的向量分支。增量索引、父子上下文、ACL、引用与预算聚焦套件 **45 passed**。这是本地 TF-IDF/SVD 合同验证，不是 BGE 或真实文献效果；未读现存 PDF/gold，未调用模型/余额 API。详见[增量与 ACL 端到端记录](docs/learning/incremental-acl-qa-e2e-2026-12-09.md)。

本机只读 MCP stdio 演示可用 `python -m papertrail mcp --db .local/papertrail.sqlite3 --allow-local-dev-principal` 显式启动。提供 `search_papers`、`get_evidence`、文献元数据资源和原文页资源；工具与资源直读共用集合 ACL，证据调用会重新校验 PDF SHA-256。未注入可信 Principal 时，MCP 工具和资源操作默认拒绝；演示开关只使用固定 `local-dev` 身份，不提供多租户身份认证。个人笔记不会进入 MCP 搜索。

可选本机生成需先启动本机 Ollama 并准备模型，再设置 `PAPERTRAIL_LLM_MODEL`；服务只连接 `PAPERTRAIL_OLLAMA_URL`（默认 loopback `http://127.0.0.1:11434`），没有云端回退。生成 claim 会引用已校验的原文页，并经本机模型逐条审查；模型不可用或没有支持证据时拒答。请把 LLM 支持性判断视为审查信号，不等同于人工核验。

QA 轨迹默认存于本机 SQLite。人工评分用 `python -m papertrail trajectory-rate --db .local/papertrail.sqlite3 --turn-id <turn-id> --rating correct`，可选 `--note` 记录理由；导出用 `python -m papertrail trajectory-export --db .local/papertrail.sqlite3 --out .local/trajectories.jsonl`。导出含问题、回答、引用指针和用户评分，应按本机研究数据管理。

S3 使用 `python -m papertrail ask --db .local/papertrail.sqlite3 --question "你的问题"` 获取经 SHA、页码和原文校验的摘录；通过返回的 `conversation_id` 传给后续 `ask --conversation-id ...` 保留短上下文，或使用 `history --conversation-id ...` 回顾。当前没有配置生成模型，因此 S3 只给出可核验摘录，不自动撰写综合答案。

S4 使用 `python -m papertrail compare --db .local/papertrail.sqlite3 --topic "主题" --claim "待比较论断"` 收集并列原文；通过 `compare-label` 逐条标记 `supports|contradicts|conditions|context|unclear`，也可通过 `compare-gap` 记录用户提出、待复核的研究空白候选。`compare-report` 汇总标注和证据。

启动本机演示工作台：`python -m papertrail web --db .local/papertrail.sqlite3 --sources configs/sources.example.yaml --selection configs/s1-pilot.jsonl --allow-local-dev-principal`，再打开 `http://127.0.0.1:5000`。演示开关仅在 loopback 请求中生效，并让所有请求共享固定 `local-dev` 身份。没有服务端 Principal provider 时，请求默认返回 401；请求 header、query 或 body 不能声明身份。工作数据保存在 `.local/`。

`PRINCIPAL_PROVIDER` 必须由可信服务端认证集成注入。项目当前未接入生产 SSO/认证中间件；本机演示身份不构成生产身份或多租户隔离。

2026-12-07 ACL 扩展：集合现支持 `tenant_id` 和 `owner/editor/reader` 成员级别；旧库迁移保留原 `owner_id`，并为现有集合补 owner 成员记录。BM25/FTS、向量、BGE、直接证据读取、MCP 资源、文档列表及 QA 父上下文都在候选返回前检查成员与租户。`Principal` 的租户必须由可信服务端 provider 提供；项目仍未实现生产认证。SQLite 合成隔离测试覆盖 owner 兼容、reader/editor 授权、跨租户拒绝和召回前过滤；真实身份系统、多租户线上部署及备份恢复尚未验证。

2026-12-07 公开 50 题/30 篇 PT5–PT14 开发集复跑（报告 `f26d23a188334e8eab24b1cc159945e8`）：45 道可答题、59 个证据槽。page Recall@5/10：BM25 54.2373%/67.7966%，BGE 40.6780%/45.7627%，混合 59.3220%/69.4915%；P95 检索延迟分别为 132.685/117.891/216.491 ms。该公开开发集已揭盲；结果仅为 retrieval-only，不是答案准确率或拒答准确率，也不构成独立测试集或生产延迟结论。外部模型调用为 0。详见[本次 50 题复跑报告](reports/pt5-pt14-public-50-retest-f26d23a188334e8eab24b1cc159945e8.json)。

2026-12-07 对已揭盲公开 50 题/30 篇开发集补做脱敏 evidence-slot 诊断：59/59 条目标短引都存在于解析页和索引 chunk，30/30 来源版本均向评测 principal 开放；hybrid@5 的 24 个漏页来自候选召回/融合排序层。BGE/RRF 同分排序现以 chunk ID 稳定打破；三臂全量复跑与此前页/短语 Recall 数值完全一致，因此只证明确定性，不代表召回改善。逐槽输出只含短哈希 ID 和 rank，未含题面/gold；报告保留在 `.tmp/pt5-pt14-public-50-slot-diagnostic-20261207-a311/slot-diagnostic.json`，外部模型调用 0。样本已揭盲，仅作开发诊断。

2026-12-07 另对已揭盲 50 题开发集做 hybrid RRF pool10/20/50 消融。pool50 与原 59 槽结果一致；pool10/20 页 Recall@5 较低，短语 @5 略高但 @10 较低，指标互有取舍，默认候选池保持 50。外部模型调用 0，仅使用本地 BGE；逐槽哈希诊断见 `.tmp/pt5-pt14-candidate-depth-ablation-20261207-cc7/candidate-depth.json`，详细边界见 [PT-2 记录](docs/learning/stage-PT2.md)。

2026-12-09 新增无 PyMuPDF 的合成检索集成回归：10 项通过。测试覆盖变更页与未变页复用、同 SHA 无解析、SQLite FTS ACL 在 top-k 前过滤、同租户 parent context 回捞，以及错租户/stale version 拒绝。命令、范围与限制见[中文学习记录](docs/learning/page-content-migration-2026-12-07.md#无-pymupdf-企业检索合成集成回归2026-12-09)。此结果不代表真实 PDF、完整 50 题、P14/PT15 答案准确率或真实 LLM 能力；未读取私人 PDF/gold，模型调用为 0。

2026-12-09 新增 P14-01-like 合成证据保留回归：旧 page-level 去重会丢掉同页不同 chunk，当前 rerank 对三条合成必要证据保留 3/3；7 项定向测试通过。它验证 chunk 保留机制，不是原 P14 重放，也不证明答案/拒答质量。详见[合成回归记录](docs/learning/p14-synthetic-chunk-coverage-2026-12-09.md)。

2026-12-09 离线套件审计：排除会读取 `evals/gold.jsonl` 的整个 `tests/test_gold.py` 后，完整套件 **437 passed**；增量索引/ACL/父上下文/P14 retrieval 聚焦套件 **82 passed**。P14 retrieval 测试只在本地用合成 P14 gold 与合成 PDF；PT15 路径存在但没有专用测试模块，本轮未读其 gold/PDF、未做 PT15 重放。首轮未排除的执行误触 `evals/gold.jsonl` schema 测试，不计作合规证据；细节与保留日志位置见[离线套件审计记录](docs/learning/offline-suite-audit-2026-12-09.md)。

2026-12-09 P14-like 同页多证据回归扩展到 LLM rerank：修复前同页第二条 chunk 被 page-level 去重丢弃；当前按 chunk 排序并保留 SHA/页码/chunk ID，旧 `page_order` 响应仍兼容。假 provider 与增量/ACL/父上下文聚焦套件 **80 passed**，无真实模型调用。只证明合成检索候选保留，不代表 P14 答案或拒答质量；详见[阶段记录](docs/learning/p14-like-llm-rerank-chunk-retention-2026-12-09.md)。

2026-12-09 新增合成端到端回归：页级增量复用、ACL 在 Top-K 前过滤、受 ACL 约束的 parent 回捞、fake provider QA、child quote 的 SHA/物理页码/原文核验串成同一测试；32 项相关回归通过。只在 pytest 临时目录生成 PDF，不读现存 PDF/gold，不调用模型。详见[端到端审计记录](docs/learning/incremental-acl-qa-e2e-2026-12-09.md)。

2026-12-10 PT15 四臂真实生成复测因运行级 100 请求上限停止：向量与 BM25+BGE+RRF 各完成 15 行，但分别有 8 条 partial；Rerank 仅完成 2/15 行，Reflect 未启动。费用上界 `$0.04289154`，未超过 `$0.6048` 预留；报告状态 `budget_blocked`。现有结果不支持四臂端到端准确率或完整拒答率结论；只对已完成且可评分的拒答记录计算，不把 partial、incomplete、budget-blocked 记为正确拒答。后续续跑必须引用原报告，只处理尚未触发请求的问题，使用新输出和新鲜预检；已尝试请求不得自动重放。详见[PT15 复测报告](reports/pt15-public-four-arm-model-rerun-2026-12-10.json)。

2026-12-10 两次安全续跑后共 203 次请求，评测累计费用上界 `$0.08537958`。四臂均有 15/15 题记录；最后一次续跑按获批计划 SHA-256 `384115a73be05af2e7025601807d091d7789256b9245fb0a2f3a0b49265c7c79` 只补 Reflect 未请求题，发出 3 次请求，费用上界 `$0.00107724`，未重放旧请求。每臂 2/2 预期拒答正确。按 runner 的 `evaluation_state=completed` 分母，可答记录数依次为 2/3/3/2；四臂 `answered_rate`、model-reported complete rate、expected-page citation rate 均为 0。各臂状态计数（completed/partial/incomplete/budget-blocked）依次为向量 4/8/3/0、混合 5/8/2/0、Rerank 5/8/1/1、Reflect 4/10/1/0。15/15 表示题目均有状态记录，不代表有效答案；因此没有四臂端到端准确率结论。Rerank 保留一次历史 `budget_blocked` 记录，所以汇总状态仍为 `budget_blocked`；最后续跑本身没有触及其 10 次请求上限。详见[最终续跑报告](reports/pt15-public-four-arm-model-finalize-2026-12-10.json)。

2026-12-10 对同一 15 题公开开发集做 retrieval-only 诊断，复制现有索引到隔离目录，外部/模型调用为 0。16 个目标页中，向量与 dense rerank 各召回 9 页（56.25%），BM25+BGE/RRF 召回 7 页（43.75%）；完整证据题分别为 7/13、6/13、7/13。答案与拒答准确率未测，不能据此推断四臂生成质量或非回退；hybrid/rerank 的 P95 含本机模型冷启动异常值。详见[PT15 15题检索诊断](reports/pt15-retrieval-only-12ad846fc4ba4c5e82a32ae31e81029b.json)。

2026-12-10 PT15 证据页配额修复与新鲜索引复测：根因是旧逻辑按整篇论文限两条摘录，导致噪声页占满配额并跳过同文后续目标页。现按来源页限额，不重排候选句；P14-01 合成回归选择预期证据 3/3。PT15 15 题公开开发集、fresh group-isolated PDF 索引、model_calls=0：limit=5 时 vector 目标页 10/16、完整证据题 10/13；hybrid BGE/RRF 8/16、8/13；dense rerank 10/16、10/13。limit=8 时分别为 vector 11/16、10/13；hybrid 10/16、10/13；dense rerank 10/16、10/13。它们是证据检索指标，不是答案正确率、拒答率或生成端四臂结果；目标页召回仍不完整。专项门：证据配额/P14 6 passed；ACL、父上下文、增量和 P14 检索 26 passed；fresh-index、请求上限及 QA 分类 29 passed。详见 [limit=5 报告](reports/pt15-qa-per-page-aa472f27e3ed465fa35801f7ca337bc5.json)、[limit=8 报告](reports/pt15-qa-per-page-limit8-846be2537a634c13af8236e4490c52f1.json)与 [P14-01 3/3 复测](reports/p14-01-page-cap-recheck-d56b82b8caa3464ab7d521b94df9b45a.json)。

PT15 下一轮生成评测计划：新 runner 从 hash 校验的公开 PDF 重建各组独立索引并持久保存在 `.tmp/`，设置 evidence_limit=8，不自动清理工作目录。新计划使用 fresh index，不导入旧结果；因此会再次评测旧 run 中已尝试的 15 题四臂条件。最多 100 次请求且关闭重试，请求上限可能导致部分条件仍未完成。plan SHA-256 `5addba7132ef2224d2604e7a593a1c3b03bedeefba4d3f9661770a879971e682`，15 题、四臂、最多 100 个 provider 请求、关闭重试、单次 reserve `$0.6048`、项目 cap `$1.50`。2026-12-10T14:50Z 余额/模型/账本/来源预检通过，provider balance `$6.32133333`，累计账本 `$0.63286182`，项目剩余 `$0.86713818`，inference_calls=0。当时等待用户确认；后续批准及执行结果见下文。

2026-12-10 PT15 新鲜索引四臂计划（SHA-256 `5addba7132ef2224d2604e7a593a1c3b03bedeefba4d3f9661770a879971e682`）经用户批准并通过新鲜余额/模型预检后执行。100 次请求硬上限触发，费用上界 `$0.04506630`，未超过 `$0.6048` 预留。仅向量与 BM25+BGE+RRF 两臂启动：向量 5/15 `completed`、10/15 `partial`；混合 3/15 `completed`、9/15 `partial`、1/15 `budget_blocked`、2/15 `incomplete`；Rerank 与完整 Reflect 未启动。已完成可答记录中，向量答题 0/3、混合 0/1；预期拒答各 2/2 正确。partial 记录均标记 `coverage_partial`；完整回答率和目标页引用率均为 0。该结果不能作为四臂比较、端到端准确率或完整拒答率结论。报告：[PT15 100 请求上限复测](reports/pt15-public-four-arm-model-evidence8-2026-12-10.json)。下一步先修 QA partial 根因，再制定续跑计划；续跑需新鲜预检和新计划批准，且不能重放已触发请求。

对本次新鲜索引 SQLite 轨迹做本地聚合诊断（不发送题目或 gold）：两臂检索候选都含 15/16 个目标页；筛选器接收的前 12 个候选中，向量含 13/16、混合含 12/16；最终证据分别命中 10/16、11/16。所有 partial 都因 `coverage_partial`。这把损失定位到检索后候选筛选/证据组织阶段，但尚未证明唯一根因，也未修复；Rerank/Reflect 仍未运行。下一步应离线检查候选页多样性与引用提取，并先通过 P14 同页多证据回归，再生成新预算计划。

2026-12-10 PT15 screen/evidence 离线修复：筛选候选先按来源页分散取样（每页最多 2 个 chunk，再填满 12 个），并将选中页的同页 chunk 一并保留给引用提取，减少 top-12 截断与单 chunk 误筛。回归覆盖后置目标页映射及同页 chunk 保留；P14 同页多证据门通过。相关定向套件 **46 passed**，无模型请求；真实答案质量仍待复测。修复后计划 SHA-256 `d0a056a7c3f8296a3de7122443c242f17f643e7f7fd01be76cfeb38fd3aa7f40`，15 题四臂，最多 100 请求、关闭重试、预留 `$0.6048`、项目 cap `$1.50`。2026-12-10T15:21:21Z 新鲜余额/模型/账本预检通过：余额 `$6.31333333`，运行前账本 `$0.67792812`，inference_calls=0。计划会从头评测四臂，包含先前已尝试题；100 请求上限可能仍不够。该计划后来被新代码计划取代，详见下条。

2026-12-10 PT15 coverage 修复后四臂复测：离线定位到简单单问也被送入 multi-subquestion coverage 校验；简单问答的 synthesis 不产出 `covered_subquestions`，因此 claim review 完整仍会被误标为 `generated_partial`。修复后仅多子问题启用该覆盖校验，单问题保留 reviewer 判定。另修复 screen 候选索引映射及同页 chunk 保留。定向 QA/P14/PT15 回归共 **83 passed**（47+36），model calls=0。
- 新计划 SHA-256 `4d2950487623c32d213bc64a35bde2f28148cd0e9c1e6c4aab1a63ffb218ca5b` 经用户批准；2026-12-10T15:34:41Z 新鲜余额/模型/账本预检通过：provider balance `$6.304`，运行前账本 `$0.72437712`，project cap `$1.50`，reserve `$0.6048`，推理调用 0。计划重跑公开 15 题四臂、最多 100 请求、禁重试；仅发送公开题目和检索证据，不发送 gold 或私人文档。
- 真实运行触及 100 请求上限并以 `budget_blocked` 停止，实际费用上界 `$0.04645842`，未超 reserve；累计预算 `$0.77083554/$1.50`。纯向量：11 completed、2 partial、2 incomplete，52 请求；9 条 completed 可答记录中 6 条模型报告完整，正确拒答 2/2，预期页引用率 6/9。BM25+BGE+RRF：9 completed、3 partial、1 budget-blocked、1 incomplete，48 请求；7 条 completed 可答记录中 5 条模型报告完整，正确拒答 2/2，预期页引用率 5/7。此处是模型报告完整率及引文命中，不是独立语义准确率；gold 未发送，人工语义评分未做。Rerank 和 Reflect 未启动，故四臂对比未完成。
- 报告：[coverage 修复后 PT15 四臂报告](reports/pt15-public-four-arm-coverage-fix-2026-12-10.json)。修复后部分答复从 `generated_partial` 推进到 `generated_claims_reviewed`，但还不能证明答案语义准确；仍有 synthesis/review 拒答、partial 和请求预算截断。未清理索引、报告或临时目录。

2026-12-11 PT15 答案取证与四臂续跑：生成答案、claim 和引用页码/来源 SHA 写入本地 `.tmp/` JSONL；题面、gold、来源原文不写入工件，也不发送 gold。定向升级回归 **36 passed**。这三份已批准计划合计 300 次请求，评测费用上界 `$0.13630128`，项目账本 `$0.8606784/$1.50`。最新各臂（请求数累计；完成/部分/不完整/预算拦截；模型报告完整可答答案；目标页命中）：vector 105；11/2/2/0；7/13；8/13。BM25+BGE+RRF 98；10/3/0/1；6/12 已观察可答题；8/12。Rerank 52；12/2/1/0；8/13；9/13。Reflect 45；8/2/0/1；4/9 已观察可答题；5/9。各臂预期拒答均 2/2；各臂另有 2 个可答题被拒。单评审离线 rubric 复核 25 个模型报告完整答案：12 正确、6 部分、7 错误；不是盲评或多人复核。vector 已 15/15 行，hybrid 14/15，Rerank 15/15，Reflect 11/15；100 请求上限停止续跑，故完整四臂比较仍未完成。以上是公开开发集诊断，不能外推 held-out 或生产。详见[PT15 答案复核](reports/pt15-public-four-arm-answer-review-2026-12-11.json)、[四臂续跑报告](reports/pt15-public-four-arm-resume-local-answers-2026-12-11.json)和[vector/hybrid 留存答案报告](reports/pt15-vector-hybrid-answer-capture-2026-12-11.json)。生成答案只在 `.tmp/`；未清理任何目录。
