# PT3：claim 溯源、缺项与合成验收

日期：2026-10-23

## 保护措施

每个回答 claim 保留指向精确 PDF 版本 SHA-256、物理页码、原文短引文、解析块和解析版本的证据对象。引用前重新校验源文件哈希、页码和原文；OCR 派生块不作为可引用证据。部分回答保留通过支持审查的 claims，并在回答正文和结构化结果中列出未覆盖要点。支持与相关性审查失败的 claim 不会进入答案。

Hosted 与 Ollama 响应若因长度上限截断，现明确报告截断类型和已消耗 token；生成阶段最多进行一次紧凑格式重试。重试仍截断时失败关闭，不循环重试。重试和原请求都计入使用量。复杂问题的子问题覆盖和缺项清单继续作为独立结果返回。

## 冻结合成数据

PT3 使用两篇人工编写的双栏/多页 PDF，包含样本量、组间数值、相对差、跨论文比较、缺失信息和不可回答题。冻结题集有 6 题、7 条最小证据引文。PDF、问题、黄金答案和评分规则见：

- `evals/fixtures/pt3-synthetic/`
- `evals/pt3-synthetic-gold-20261023.jsonl`
- `evals/pt3-synthetic-manifest-20261023.json`

黄金集哈希和两个 PDF 哈希写入 manifest；生成脚本在检测到冻结文件后拒绝覆盖。黄金引文复现校验：

```powershell
python -m papertrail.gold --sources evals/fixtures/pt3-synthetic/sources.yaml --gold evals/pt3-synthetic-gold-20261023.jsonl --minimum-questions 1
```

## 单次模型运行与人工复核

只索引上述两个合成 PDF。模型使用 DeepSeek `deepseek-flash`；历史账本去重后再创建 `.local/pt-master-usage.json`，脚本不覆盖历史账本或已存在的运行报告，并将全局费用限制在 `$0.50`。

```powershell
$env:PAPERTRAIL_LLM_PROVIDER = 'openai-compatible'
$env:PAPERTRAIL_LLM_MODEL = 'deepseek-flash'
$env:PAPERTRAIL_OPENAI_BASE_URL = 'https://api.deepseek.com'
python scripts/evaluate_pt3_synthetic.py
python scripts/verify_pt3_report.py
```

运行结果及逐题人工审阅在 [PT3 合成评测报告](../../reports/pt3-synthetic-model-20261023.json)。运行共 27 次 API 请求，提示 14,065 tokens、生成 1,969 tokens，费用上界 `$0.0065823`；中位延迟约 3.87 秒。历史账本去重总额 `$0.3959673`，本次后累计 `$0.4025496 / $0.50`，尚余 `$0.0974504`。未对旧 P9、P12、P13、P14 数据发起请求。

| 结果 | 数值 |
|---|---:|
| 可回答题有输出 | 5/5 |
| 自动覆盖判完整 | 4/5 |
| 人工完全正确 / 部分正确 / 错误 | 3/5 / 2/5 / 0/5 |
| 正确拒答 / 错误作答 | 1/1 / 0/1 |
| 模型支持审查通过 | 14/14 claims |
| claim 支持引文 SHA、页码和原文复核 | 18/18 |

PT3-SYN-05 保留已核实样本量，并明确缺少中位随访时长。PT3-SYN-06 在找不到 attrition rate 证据时正确拒答。跨论文样本量及分组比较和相对差计算均正确。

## 2026-11-16 离线诊断补记

确定性检索报告此前把“命中任一目标页”记作 `hit`，掩盖多页问题的缺项。现在报告按证据完整性细分失败类别；合成多页测试覆盖部分命中和完整证据。本次共运行 30 项离线测试，独立复核运行 `tests/test_evaluate.py` 的 10 项，均通过。未读取真实 gold 或私人 PDF，未伪造 gold、未调用模型。PT-1 第二标注仍暂停；此修复不代表 PT3 模型结果重测或质量提升。

## 2026-11-30 合成引用验证复核

复跑 `tests/test_pt3_citation_failure_paths.py`、`tests/test_qa_evidence_balance.py`、`tests/test_evaluate_qa.py`：12 passed。覆盖错文件、错页、错误短引文、错误 chunk、过期源哈希、无证据拒答、错误引文计分、部分答案计分与预算阻断分类；现有测试已覆盖这些确定性拒绝边界，无需新增 verifier 类型或重复功能。输入限测试临时目录的合成 PDF、SQLite 与 stub；未读真实 gold、私人 PDF 或既有索引，未调用模型。

PT-3 真实 20 题逐 claim 支持/矛盾/不足复核仍未完成，依赖 PT-1 两位标注者独立标注与仲裁；PT-1 继续暂停。本次合成验证不代表真实语义质量通过。

## 2026-11-30 双标与证据 readiness gate

新增 `papertrail.acceptance_gate.assess_acceptance` 纯数据预检：必须有 gold 来源、每题不同 annotator/reviewer 且 review 状态 approved；可答题必须有 SHA、有效页码、短引文及上游页/原文校验标志。缺任一项返回 `blocked`、issues 和 `accuracy: null`。完整合成输入返回 `ready` 并明确 `synthetic_only: true`；该工具不读取文献、不打分，也不替代真实 span verifier。

`tests/test_acceptance_gate.py tests/test_pt1_human_csv_import.py tests/test_evaluate_run.py tests/test_pt3_citation_failure_paths.py`：**35 passed**。回归覆盖完整 synthetic fixture 与缺 gold 来源、双标、页码、原文校验、evidence span、未通过 review 的拒绝。PT-1 双标仍暂停；PT-2/3 真实准确率不报告，真实 20 题逐 claim gate 未通过。

## 2026-11-30 readiness gate 离线收尾

复核提交 `9459fb8` 后运行 `tests/test_acceptance_gate.py tests/test_pt3_citation_failure_paths.py`：**11 passed**。敏感扫描命令退出码 1 来自 `rg` 无匹配，非测试错误；工作树只含既有 `.tmp/` 与 `.codex-test-tmp/` 未跟踪目录。未发现需修的确定性缺陷。

结论仅为合成 readiness gate 可区分 ready/blocked，且 blocked 时不输出准确率。真实 PDF/gold 未读取或创建；PT-1 双标仍暂停，真实 PT-2/3 文献验收未通过。本轮不推送。

主要失败：PT3-SYN-03 的 6 分钟与 25% 计算正确、引用也有效，但模型把“medicine delivery”语境中的 `delivery time` 译成“分娩时间”。自动支持审查通过了错误措辞。人工结果因此低于自动完整覆盖：仅 3/5 可回答题完全正确。该六题数据是本次一次性诊断集，后续不能再当作未触碰测试集。

## 架构

```mermaid
flowchart LR
    A[本地 PDF] --> B[页与版面解析]
    B --> C[分栏排序、章节与页内块]
    C --> D[BM25 / 本地向量 / RRF]
    D --> E[逐子问题候选与证据槽]
    E --> F[SHA、页码、原文校验]
    F --> G[claim 支持与覆盖审查]
    G --> H[完整回答 / 列明缺项的部分回答 / 拒答]
    I[OCR 派生块] -.不可直接引用.-> F
```

## 五分钟演示与对外边界

演示步骤见 [五分钟本地演示](../demo-5-minutes.md)。可描述为“构建 PaperTrail 本地论文证据检索原型，比较 BM25、字符向量和 RRF；实现版本哈希、页码、原文级引用校验、支持审查及缺项输出；用单篇真实论文开发集和小型合成诊断集分析失败”。不可声称生产级 RAG、普遍准确率或真实文献跨论文能力已验证。真实语料仅有 1 篇许可文字明确的开发论文，没有独立测试论文集。

## 2026-11-30 纯内存 claim 合成回归

`tests/test_qa_evidence_balance.py` 现用内存合成证据检查完整答案与部分答案：仅 Alpha claim 通过时保留该 claim，明确列出缺少的 Beta 子问题，并保留 `version_id` 到 claim 支持证据。定向运行 `tests/test_qa_evidence_balance.py tests/test_pt3_adversarial_synthetic.py tests/test_pt3_citation_failure_paths.py`：**6 passed**。既有引用失败测试覆盖错 PDF hash、错页、伪造引文、错 chunk 和 OCR 来源拒绝；合成版本生命周期测试覆盖更新后旧版本不再返回。此次新增断言只用内存数据；定向旧测试会创建并读取临时合成 PDF。未读私人 PDF、未读取 gold、未调用模型。

这些结果仅证明合成确定性路径。真实论文 claim 支持率、错误拒答率与 20 题验收仍 blocked：PT-1 双人标注暂停，真实 gold 不可用。

## 2026-11-30 readiness 输入枚举修复

复核确定性 gate 时发现，标注记录缺少或拼错 `answerability` 仍可能通过，只因 answerable 行需要证据页。现在只接受 `answerable` / `unanswerable`，其他值显式 blocked 且不输出准确率。新增缺失值、拼写错误和未知值三种合成回归。基线先跑 12 项通过；修复后 `tests/test_acceptance_gate.py tests/test_pt2_synthetic_retrieval.py tests/test_pt3_adversarial_synthetic.py` **15 passed**。合成评测与 gate 测试不代表真实语料表现；PT-1 双标和真实 20 题验收仍暂停。本轮未读私人 PDF/gold、未调用模型。

## 2026-11-30 未评估完整度指标修正

确定性报告审计发现，extractive 路径的 `coverage_complete` 为 `null`，按题型完整答案率却把所有 `null` 算成失败，输出误导性的 `0.0`。现在若整组都未评估完整度，指标返回 `null`（不适用）；有评估值时仍以组内样本为分母。新增测试先复现 `0.0`，再验证 `null`。修复后 QA 评测、PT-3 合成 scorer、内存 claim 与 readiness gate 定向共 **20 passed**。这修正报告语义，不表示答案质量变化；不构成真实文献验收。未读私人 PDF、gold 或索引，未调用模型。

## 2026-11-30 错误拒答与无依据 claim 汇总

逐题结果已有 `false_refusal` / `unsupported_claim` 分类，但汇总缺少对应比率，无法直接比较这些失败。新增 `false_refusal_rate`，分母仅为预期可回答题；新增 `unsupported_claim_case_rate`，分母为全部评测题，统计出现至少一条被拒 claim 的题目。保留原 `false_answer_rate` 定义为预期不可回答题中实际返回已接受 claim 的比例。纯内存合成分类测试覆盖 partial、false refusal、failed 和 unsupported claim；相关四个测试文件共 **21 passed**。指标只补报表口径，不表示真实质量变化；未调用模型。

本轮边界说明：审计命令误读取 `evals/pt3-synthetic-gold-20261023.jsonl` 前两行；定向套件中的既有 `tests/test_pt3_adversarial_synthetic.py` 在 pytest 临时目录生成并读取合成 PDF。均非私人资料，但前者超出本轮“不读 gold”的要求；后续本轮未再读取任何 gold 或 PDF。

## 2026-11-30 readiness 畸形行失败关闭

只审纯数据 gate 时发现，annotation 或 evidence span 列表若含非对象行会抛 `AttributeError`，而非返回 `blocked`。先用 `None` 合成行复现两条崩溃路径；现在对无效容器、非对象行与错误 span task ID 记录明确 issue 并失败关闭。只运行纯内存 `tests/test_acceptance_gate.py`：**15 passed**；未运行会碰 PDF/gold 的评测。此前误读合成 gold 的记录保留，PT-1 仍暂停。

## EvidenceSpan 题目归属门禁（2026-11-30）

纯内存 gate 检查发现，格式有效但 task ID 不属于任何标注题的 EvidenceSpan 会被忽略，整批仍可 `ready`。先用孤立合成 task ID 复现；现在返回 `evidence_span_task_unknown` 并阻断。只运行纯内存 `tests/test_acceptance_gate.py`：**16 passed**。未读、生成或测试 PDF/gold，未调用模型。此前对合成 gold 的误读记录保留；PT-1 仍暂停。

## 支持性拒绝分类口径（2026-11-30）

评测器曾把所有被剔除 claim 都算作 `unsupported_claim`，包括支持成立但不相关、或证据映射失败的 claim。现在 QA diagnostics 单独计数 `support == unsupported`；评测分类读取此计数，保留总 `rejected_claims` 供审计。纯合成回归区分 1 条明确不支持与 2 条其他剔除原因；测试也核验被拒的无关 claim 不会改变正确拒答分类。定向内存测试 **2 passed**。未读、生成或测试 PDF/gold，未调用模型；这仅修正合成统计口径，不表明真实答案质量变化。

## 未审查摘录的支持率不适用（2026-11-30）

报告此前把 extractive 模式返回的逐字摘录计为已审查 claim，因此可能显示 100% 支持通过；该模式没有模型支持性审查。现在仅 model-reviewed 路径计算 `claim_support_acceptance_rate`；extractive 或无已审查 claim 时返回 `null`。纯内存测试核验不适用、3/4 和空分母：**1 passed**。未读取、生成或测试 PDF/gold，未调用模型；不代表真实质量变化。

## 无引用时的引用 precision 分母（2026-11-30）

评测报告在没有任何引用时把 `citation_precision_at_gold_pages` 输出为 `0.0`，混淆“无可计算分母”和“引用全不匹配”。现在无引用返回 `null`；有引用时按匹配引用数/总引用数计算。纯内存测试核验空分母和 1/2：**1 passed**。未读取、生成或测试 PDF/gold，未调用模型；只修正指标含义。

## 部分证据覆盖与缺失槽报告（2026-11-30）

PT-2 的 provenance 门禁可将缺来源/版本/passage ID 的子问题槽标为缺证据；答案组装仍直接信任审查结果的 `covered_subquestions`，可能报告 `coverage_complete=false`，却把该槽从结构化 `missing_subquestions` 中漏掉。现将审查覆盖与有来源、版本、passage ID 的证据槽取交集，并用同一缺失列表生成部分答案提示。纯内存双题 passage 回归覆盖“审查声称全覆盖但 B 槽无合格来源”与完整双来源情况，并核对 complete-answer 指标分别为 0 与 1；另用 stubbed `chat_json` 验证无 `evidence_ids` 的 claim 经一次合成修复后仍被拒绝。`tests/test_pt3_partial_coverage.py tests/test_pt2_qa_slots.py`：**8 passed**。未读 PDF、gold、索引或用户文件，未调用模型；只验证答案状态、来源结构与确定性指标，不证明语义支持。PT-1 双人标注和真实 PT-3 验收继续暂停。

## Claim 引用 ID 空集拒绝（2026-12-01）

复核已接受 claim 的最终门禁发现 `all(...)` 对空 `evidence_ids` 为真，不能独立保证每条 claim 有引用。现在要求 claim 文本非空、引用 ID 为非空列表、每个 ID 为范围内严格整数，且每个来源引用字段完整。纯内存参数化回归覆盖 null、标量、空列表、布尔值、负数、越界及字符串 ID；`tests/test_pt3_partial_coverage.py tests/test_pt2_qa_slots.py`：**19 passed**。未读 PDF、gold 或索引，未调用模型。真实语义支持验收仍 blocked。

## Readiness gate 畸形题目 ID 失败关闭（2026-11-30）

纯内存审查发现，标注行的 `task_id` 若是列表等不可哈希值，首轮会正确判为无效，但后续证据覆盖检查仍把它用于字典查询，触发 `TypeError` 而非返回 blocked。先添加回归并确认崩溃；现在后续检查跳过无效 ID，gate 返回 `blocked`，不输出准确率。`tests/test_acceptance_gate.py`：**17 passed**。未读取、生成或测试 PDF/gold/索引，未调用模型。真实 PT-3 质量仍因 PT-1 双人标注暂停而未验收。
# Synthetic-only 四臂合同回归（2026-12-02）

新增 `tests/test_pt_synthetic_ablation_flow.py`，临时生成两份小型 PDF 并建立隔离 SQLite 索引。两题答案由合成原文机械确定：Alpha 有可验证引用；Gamma 无证据，应拒答。此历史测试曾把 `fake_reflect_citation_check` 作为第四臂，但没有调用生产 Reflect 策略，实际是重复 BM25 检索加共享引用校验；因此它不构成 Reflect 覆盖。模型边界完全未调用。两项测试验证检出 Alpha、SHA/页码/原文引文和 Gamma 拒答；摘要标记 `synthetic_only`、`external_model_calls=0`，不含答案正确率。2026-12-03 的 v2 runner 修正臂定义并加入实际假提供方 Reflect 流程，见下文。

新增独立复现器 `scripts/reproduce_pt_synthetic_ablation.py`。运行 `.\.venv\Scripts\python.exe scripts\reproduce_pt_synthetic_ablation.py --output reports\pt-synthetic-four-arm-2026-12-02.json` 会在系统临时目录生成 PDF 与索引，只写新 JSON 报告并拒绝覆盖。报告固定两题输入 manifest SHA，按四臂给出 Recall@5/10、可验证引用数、无证据正确弃答数和实测平均检索延迟；`answer_accuracy=null`、`synthetic_only=true`、`external_model_calls=0`。测试 `tests/test_pt_synthetic_ablation_flow.py tests/test_pt_synthetic_ablation_runner.py`：**3 passed**；报告 schema 与覆盖保护另有 runner 测试。两题仅验证实现合同，不能外推真实文献或 50 题质量。未调用模型、未读私人 PDF 或 gold。

# P14-like 合成坏例引用闭环（2026-12-02）

P14 原报告没有逐题答案轨迹，不能据此复现真实 P14 bad-case。本回归改用测试内生成的单份 synthetic-only PDF，注入两种故障：错页指针、伪造短引文。修正来源记录后，同一 SHA/page/quote 校验通过；篡改 SHA 仍失败。`tests/test_pt3_citation_failure_paths.py::test_synthetic_badcase_wrong_page_and_fabricated_quote_recover_after_correction` 验证此合同。该测试只证明引用 provenance gate，不评估检索召回、语义支持、回答正确性或拒答质量；不代表真实 P14 两题已修复。可复现命令：`python -m pytest tests/test_pt3_citation_failure_paths.py::test_synthetic_badcase_wrong_page_and_fabricated_quote_recover_after_correction -q`。模型调用为 0。真实论文逐 claim 验收仍需 PT-1 双人标注；LLM rerank、生成与 Reflect 仍需新预算及授权核验。

# Reflect 独立策略合同（2026-12-03）

新增 `_reflect_evidence` seam 与 `ask(..., reflect_enabled=...)`，Reflect 开关只控制证据不足后的定向二次检索；检索 `mode`（含 rerank 模式）独立。CLI 可用 `papertrail ask --no-reflect` 关闭 Reflect。假筛选器测试覆盖初始证据充分、二次检索补足证据、二次检索无结果后保持不足；问答集成回归确认最后路径走 `abstained`，没有凭空生成 claim。未改证据或拒答门槛。

验证命令：`python -m pytest tests/test_pt3_reflect_strategy.py tests/test_s3.py::test_qa_runs_one_focused_retrieval_when_screen_finds_gap tests/test_s3.py::test_qa_keeps_initial_evidence_when_focused_search_returns_nothing -q -p no:cacheprovider`。这是 fake-provider 与本地合成 PDF/索引合同测试，不调用模型；不代表真实模型质量。真实语料的 LLM rerank、Reflect、生成、拒答准确率和 token 指标保持 `not_measured`。

# Reflect 作为独立 synthetic 消融臂（2026-12-03）

复核旧复现器时发现第四臂名为 `citation_check`，实际只是所有臂共用的引用指标，不能代表 Reflect。现改为 schema v2：`retrieval_only`、本地 TF-IDF+BM25/RRF `hybrid`、固定词项排序 `deterministic_rerank`、以及调用生产 `_reflect_evidence` 的 `fake_reflect`。引用 SHA/页码/原文校验是四臂共用指标；拒答只用合成实体是否存在于检索文本判定。

三题合成 fixture 覆盖 Alpha 直接召回、Beta 初始查询故意漏掉后由 fake Reflect 二次检索找回、Gamma 不可答且二次检索仍不足。真实报告为 [pt-synthetic-four-arm-2026-12-03.json](../../evals/pt-synthetic-four-arm-2026-12-03.json)，绑定 manifest SHA `1b8c878cc8353f1a57b64d2a736348029862572985395f213ef5dd191afe9cad`；报告只存聚合，不含题面、引文、源文本。一次运行中 BM25 Recall@5 为 0.5，hybrid 为 1.0，确定性 rerank 为 0.5，fake Reflect 为 1.0；fake Reflect 2 次触发、找回 1 次、仍失败 1 次。四臂引用核验率为 0.5/1.0/0.5/1.0；合成不可答题均正确拒答。报告延迟只是一轮本地观测，hybrid 包含 TF-IDF 向量索引初始化，不作性能结论。`answer_accuracy=null`，真实模型 rerank/Reflect 与 token 成本为 `not_measured`。这些结果是人为构造回归合同，不能说明真实文献质量。

此回归先暴露评测器把二次检索结果原地并入初始候选列表，导致“初始召回”计数错误；也暴露 Reflect 合并重复 chunk 的问题。现快照初始命中状态后评分，并在证据合并时按 chunk ID 去重。命令：`python -m pytest tests/test_pt_synthetic_ablation_runner.py tests/test_pt_synthetic_ablation_flow.py tests/test_pt3_reflect_strategy.py tests/test_pt3_partial_coverage.py tests/test_pt3_citation_failure_paths.py tests/test_s3.py::test_qa_runs_one_focused_retrieval_when_screen_finds_gap tests/test_s3.py::test_qa_keeps_initial_evidence_when_focused_search_returns_nothing -q -p no:cacheprovider`。本轮定向套件：**29 passed**；外部模型调用为 0。

## 父上下文提示预算截断边界（2026-12-07）

纯合成回归发现，索引阶段虽会整体保留表格/公式块，`_synthesize_local` 在 hosted prompt 预算不足时仍用字符串切片截断父上下文，能把半张表传给 provider。现改为按剩余预算重新选择边界安全窗口；块超限或 child quote 无法定位时省略父上下文，child quote 与引用校验不变。新增 fake-provider 测试先复现截断，再验证输出要么保留完整表格、要么省略该父上下文。相关窗口与回归测试 **3 passed**；本次仅调用 monkeypatch 的假 provider，未访问 PDF/gold、未请求真实模型。此修复是上下文预算合同，不表示 P14 生成答案或拒答已修复；P14 历史结果与边界保持不变。
