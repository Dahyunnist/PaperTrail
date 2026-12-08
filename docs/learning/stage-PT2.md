# PT2：解析、检索与证据覆盖

日期：2026-10-23

## 诊断与改动

原 PDF 解析依赖 PyMuPDF 的垂直排序。双栏段落在相近纵坐标时可能左右交错，导致章节上下文和检索块顺序错误。新增保守的双栏识别：仅当页面左右各有多个稳定文本块、横跨栏的锚点较少时，按左栏再右栏排序；全宽标题保留在对应纵向位置。不能稳定识别的页面保留原顺序。原文块仍按页保存，不把跨页文本合成无法单页核验的引用。

解析器版本已升至 `papertrail-s1-4`，保证后续增量索引会重建旧版解析块。用户现有数据库未重写；需要更新本机索引时，应使用原来源清单重新运行 `index`。

复核还发现，托管提示长度压缩原先从末尾删除证据，会静默删去子问题唯一的证据槽。现在只先删除仍有重复槽覆盖的候选；否则优先缩短最长摘录。最低压缩后仍不能满足长度上限时明确报错，不悄悄丢掉唯一槽。复杂问题已有逐子问题检索和候选扩展；本阶段没有改变排序策略或引用门槛。

新增双栏排序和槽保留回归测试。离线复现脚本 `scripts/evaluate_pt1_local.py` 读取本地冻结集和本地索引，报告页级召回、MRR、候选页精度、完整引文集合覆盖和延迟。输出只含题目 ID 与指标，不含问题、引文、路径或全文。

```powershell
python scripts/evaluate_pt1_local.py
```

## 冻结开发集结果

使用 8 道 PT1 开发题、单篇真实论文和既有本地索引；不重建原数据库、不调用模型 API。向量索引写入新的忽略文件 `.local/pt1-expanded-vectors.joblib`。结果保存为 `.local/pt2-real-retrieval.json`。

| 模式 | Recall@5 | MRR@5 | 完整目标页 / 8 | 候选页精度@5 | 完整引文集合 / 8 | 延迟中位数@5 |
|---|---:|---:|---:|---:|---:|---:|
| BM25 | 1.000 | 0.813 | 8/8 | 0.250 | 4/8 | 76 ms |
| 字符 TF-IDF + SVD 向量 | 0.250 | 0.188 | 2/8 | 0.073 | 1/8 | 101 ms |
| BM25 + 向量 RRF | 0.875 | 0.588 | 7/8 | 0.194 | 4/8 | 669 ms |

Recall@10 分别为 1.000、0.250、1.000；完整引文集合均为 4/8。页级命中不能代表证据完整：BM25 找到全部目标页，但 4 道题仍未检索到每个最小引文。需答案枚举多个独立要点的题目 PT1-02、PT1-03、PT1-04、PT1-05 有缺项。候选页精度统计的是 top-k 不重复 PDF 页中属于 gold 页的比例，不是最终答案引文准确率。

## 2026-11-16 离线诊断补记

合成多页用例发现，检索到任一 gold 页会被标为 `hit`，即使其余必要引文缺失。确定性评测现将结果区分为完整证据、目标页命中但证据不全、目标文档错页和目标文档未检出；旧的召回指标未改。合成测试先复现误标，再验证两种评测入口；本次离线套件共 30 项通过。独立复核另跑 `tests/test_evaluate.py` 的 10 项并确认通过。未使用真实 gold、私人 PDF 或模型。PT-1 第二标注仍暂停，本次改动不解除该阻塞。

P9 历史报告显示本机 CrossEncoder 权重缺失；本次运行环境也没有可用 `sentence_transformers`，所以 BGE 与 CrossEncoder 重排未跑。离线对照只能比较 BM25、字符向量和 RRF。此小样本不支持改变默认检索模式；BM25 在本集优于向量与 RRF。

## 历史问答边界与结果

旧 P12 是真实私有语料上的 6 题非盲诊断，结果不一致：三次历史模型结果的完整覆盖分别为 0.8、0.4、0.8；目标页命中率分别为 0.8、0.2、0.6。不可回答题也曾出现一次错误作答。三次运行共用旧模型账本与同一小型题集；不重跑、不合并，也不把这些数字称为 PT1 的新基线。

本阶段没有把私有文献、问题或摘录发送到云端，因此没有新的问答 token、API 延迟或费用。离线检索时延不等于完整 RAG 回答时延。真实集只有一个开发论文，没有跨论文、冲突或拒答题；这些能力留待新的合成 PT3 夹具验证。

## 2026-11-30 合成排序确定性补记

审计 PT-2 dense 路径发现：相同余弦分数依赖 NumPy `argsort` 的并列次序，未定义稳定的 tie-break。现在分数降序后按 `chunk_id` 升序；内存合成向量测试用两个同分块核验次序。`tests/test_pt2_synthetic_retrieval.py`、`tests/test_pt2_hybrid_version_lifecycle.py`、`tests/test_evaluate.py` 共 15 项通过。该修改只证明并列排序确定性，不代表检索质量提升。未读真实 PDF、gold 或索引，未调用模型。真实完整 gold coverage、跨页/双栏真实文献效果仍未重新验收；PT-1 双人标注暂停是阻塞。

## 2026-12-02 公开开发集复跑漂移

同一冻结公开开发集、来源清单与 gold 哈希，BM25 审计连续两次得到相同结果：PT7/PT10/PT11 跨论文题中，gold 短语候选块为 **1**，抽取句候选槽为 **1**；命中句候选 rank 为 **35**。11 月 15 日报告记录过 **2** 个候选块及 rank **52、30**。来源和 gold 哈希相同，但排序结果不同；目前未确认漂移根因，不把旧结果当当前基线，也不把当前较低命中归因于特定代码改动。PT10 两槽及 PT11 两槽均未进入可用抽取候选，仍是未解决坏例。该变化只更新可复现断言，不代表质量改善；下一步需针对该查询复核分词、候选池和解析文本，再做同集回归。未调用模型，开发集结果不能外推。

## 检索 limit 输入门禁（2026-11-30）

纯内存入口测试发现，`retrieve`、dense 与 hybrid 未统一验证 `limit`；零、负数、布尔值及非整数可能继续进入检索路径，行为依模式而异。现在三入口都在 IO 前拒绝无效值，要求正整数。合成参数化测试覆盖 3 个入口 × 5 种非法值：**15 passed**，全程用 IO fail-fast stub，无 PDF、gold 或索引。此修复约束 API 输入，不代表检索效果变化；PT-1 继续暂停。

## 多子问题证据槽来源完整性（2026-11-30）

静态审查发现多子问题覆盖曾只看 passage 的 `subquestion_ids`；缺 `paper_id`、`version_id` 或 `chunk_id` 的 passage 仍能填满槽位。现在只有三个来源/版本/段落标识均为非空字符串的 passage 才能覆盖子问题；槽编号也必须是范围内的非布尔整数。纯内存合成 passage 回归覆盖完整双来源、缺任一来源标识及无效槽编号，先失败后修复。`tests/test_pt2_qa_slots.py`：**5 passed**。测试不建库、不读 PDF/gold/索引、不调用模型。该门禁验证结构完整性，不判定 passage 对 claim 的语义支持；真实 PT-2 质量仍受 PT-1 双人标注暂停影响。

## 横向 manifest 与 trace 必填字段收紧（2026-11-30）

对照共享 v1 schema 与 PT `run_manifest` validator，发现 PT validator 接受 `schema_version=true`，manifest 的 `run_id=[]`、空白 `trace_id` 与无时区时间戳；trace validator 也接受空白 ID、无效时间戳，并会因列表型 `event_name` 抛 `TypeError`。现在版本必须是严格整数，manifest ID 必须是非空字符串、时间戳须带时区；trace 的 run/trace/span ID、事件名和带时区时间戳均严格校验。纯对象测试也确认缺失 ID 被拒绝。定向回归、trace 与 shared manifest 套件：**27 passed**。未读 PDF、gold 或索引，未调用模型；只验证字段合同，不证明运行记录来源真实。

## 固定合成检索基线复跑（2026-12-01）

在原 3 篇/3 查询合成固定样本上新增确定性 scorer，并跑 `tests/test_pt2_synthetic_retrieval.py` 两项：**2 passed**。查询 hash `003e7b11fc8ce3309cc12df140ce408b8f3f42ba58d52a4e093d0832c70a6269`；合成 gold document IDs 为 `synthetic-0`、`synthetic-1`，映射 hash `2ff820a614b272d176445983417d7fbd074d552cdc1c83d09f656ddcfc9b3d04`。Scorer 仅将每题对应 gold passage 计入 Recall；先发现跨题非目标 passage 令 Recall 达 1.5，回归修复后结果均在 [0,1]。

BM25、dense、RRF 各 3 题：Recall@5/10 均 1.000；answerable retrieval accuracy@5/10 均 1.000；完整 evidence coverage@5/10 均 1.000。单次检索延迟 P50/P95（ms）：BM25 1.853/2.2086、dense 3.6983/4.0932、RRF 5.0801/5.3066。Token 为 N/A。指标仅是此合成固定集，不代表真实文献；BGE、rerank、核验/拒答和端到端生成 arms blocked，未调用模型。JSONL report SHA-256：`f3c150734e253197f602c42967ae4ae659d24427db2f2134fd400140dacd74ff`。新建合成数据保留在 `.tmp/pt2-metrics-test-f78c57c2589b4dabbaa27fc610c8db12/`、`.tmp/pt2-metrics-run-5f8852fb815e48ee8ca7bbec4b880bee/`；本轮测试新建的合成 PDF/索引保留在 `.tmp/pt2-metrics-verify-a50cdac9fc40476d95eed74f78d7504e/`。未读私人 PDF、真实 gold 或现有索引。PT-1 双标仍 blocked。

### 第四检索臂：BM25 扩展（2026-12-01）

加入 `bm25_expanded`。实现使用固定停用词过滤及 AND/OR BM25 融合，不调用模型。沿用相同 3 题、合成 gold 映射与 scorer；全套定向测试 **5 passed**。完整评估运行两次，每次 12 行、每臂逐题 3 行，冻结查询 SHA-256 与 gold 映射 hash 未变，JSONL 报告 hash 两次均为 `4397232fabe7f77f802389b20c74099cbef00526eced23c21715ce0ec8c8c0b6`，逐行 payload 一致。四臂 Recall@5/10、answerable retrieval accuracy@5/10、complete evidence coverage@5/10 均为 1.000；BM25-expanded 检索延迟 P50/P95 为 3.0266/3.1206 ms（单次运行，仅供该环境观察，非稳定性能结论）；token N/A。该集是 3 题合成开发集，不能用于调参后宣称盲测或真实文献效果。BGE、rerank、生成/拒答臂仍 blocked；PT-1 双标仍暂停。

### 拒答边界离线核验（2026-12-01）

冻结 3 题均为可答题，故不把拒答准确率混入检索四臂分数。审计现有纯夹具测试：无证据时系统应输出 `abstained/refused`；预算门禁属于 `budget_blocked`，不能计为正确拒答；有证据却空拒答须拒绝。执行 `tests/test_s3.py::test_unanswerable_no_evidence_is_a_refusal_not_budget_block`、`tests/test_s3.py::test_answerable_question_with_wrong_empty_refusal_is_rejected` 与 `tests/test_evaluate_qa.py`：**14 passed**。这些既有测试用本地测试夹具/桩，不运行模型，不覆盖真实语料拒答准确率。未发现缺口，因此未重复新增相同测试。

### 合成排序坏例闭环（2026-12-01）

扩展 BM25 与 RRF 曾以“同分时保留合并字典插入顺序”排序，结果会随检索来源的输入顺序变化。新增两个纯内存夹具：扩展 BM25 构造两组不同 rank 组合、总分相同的 chunk；RRF 用相同权重构造交叉 rank 同分。修复后均以分数降序、`chunk_id` 升序打破同分。执行 `tests/test_pt2_synthetic_retrieval.py`：**7 passed**。本地合成输入只验证并列排序确定性，不是 P14 文献坏例，也不证明检索质量提升；未读 PDF、gold 或索引，未调用模型。
## 全量离线测试复核（2026-12-02）

使用项目 `.venv` 执行 `python -m pytest -q -p no:cacheprovider --deselect=tests/test_gold.py::test_gold_schema_and_manual_pdf_quotes`：**365 passed，1 deselected，0 failed，92.37 秒**。唯一排除项单独保持红色：未排除时 `tests/test_gold.py::test_gold_schema_and_manual_pdf_quotes` 因找不到本地私人来源 `06_Snoke2018_General_and_Specific_Utility_Measures.pdf` 失败；没有改测试、全局 skip 或读取该 PDF。

公开开发检索消融结果引用已提交摘要：30 篇/50 题，BM25/BGE/RRF 与向量模式结果见 `docs/learning/pt-retrieval-ablation-20261202.md`。这些是开发集检索指标，不是答案或拒答准确率。模型生成、LLM rerank/Reflect 需新预算与授权核验；PT-1 仍需第二名独立标注者，双标 gold 保持 pending。未调用模型。

## 公开 50 题报告与冻结 gold 一致性（2026-12-03）

新增报告合同测试：逐组核对当前公开 source manifest SHA、manifest 登记的 JSONL gold SHA、报告记录的本地 gold SHA；并验证问题 ID/题面/弃答标记/证据槽结构、页码与内容哈希格式、题数及 evidence slot 汇总。复核得到 10 组、50 题、45 道可答题、5 道不可答题、59 个可答证据槽；报告仍标记 retrieval-only、`external_model_calls=0`，答案正确率和不可答拒答率未评估。执行 `tests/test_public_bge_ablation_contract.py`：**7 passed**。

本次只在本机解析已许可公开开发 gold 的 JSONL 字段并计算 SHA；没有读取真实 PDF、私人 gold、PT-1 标注 CSV 或索引，没有输出题面/答案/引文，也没有调用模型。CSV/JSONL validator 测试只生成并处理测试临时目录中的短合成 PDF。此一致性检查能发现文件漂移和结构损坏，不证明标注语义正确；PT-1 双人标注仍 pending。真实 LLM rerank、Reflect、生成与拒答指标保持 `not_measured`。

CSV 导入器与 PT-1 JSONL validator 的既有测试只用测试内生成的短 PDF/CSV/JSONL 夹具复核，覆盖两人字段差异、短引文页码/跨度与 SHA 不匹配拒绝。三文件定向套件合计：**23 passed**。没有读取已交付标注 CSV、人工 PT-1 gold 或真实 PDF；测试标签是机械生成的 synthetic fixture，不能计作人工标注验收。

## 公开 50 题检索复跑（2026-12-07）

对同一已揭盲的 PT5–PT14 公开开发集复跑：45 道可答题、59 个证据槽。page Recall@5/10：BM25 0.542373/0.677966，BGE 0.406780/0.457627，混合 0.593220/0.694915；P95 检索延迟分别为 132.685、117.891、216.491 ms。报告记录 `external_model_calls=0`。结果仅描述 retrieval-only 页面召回和检索耗时；不测端到端答案准确率或拒答准确率，已揭盲数据不作独立测试集或泛化证据。

机器报告：`reports/pt5-pt14-public-50-retest-f26d23a188334e8eab24b1cc159945e8.json`；隔离运行目录：`.tmp/pt5-pt14-public-50-retest-f26d23a188334e8eab24b1cc159945e8/`。报告和运行目录保留原样。本记录按已给出的聚合结果补充，不解析逐题数据。

## 公开 50 题逐槽诊断与混合排序复核（2026-12-07）

依据最新已揭盲 PT5–PT14 开发集报告，45 道可答题、59 个证据槽。仅在本地对照 CC BY 4.0 source manifest/gold SHA，并核验隔离索引：59/59 条黄金短引均能在目标页抽取文本和目标页索引 chunk 中找到；30/30 个公开来源版本均对评测 principal `local-dev` 授权。故本样本的漏召回不是页抽取、切块缺失或 ACL 排除。旧报告只有聚合值，不含逐槽 arm rank；新增脚本输出 59 条脱敏槽记录，题目 ID、slot、page、chunk ID 均为单向短哈希，不包含题面、短引、答案或原文。

逐槽结果显示 hybrid page Recall@5 为 35/59，24 槽未命中；其中 6 槽落在 hybrid 排名 6–10，18 槽未入 top-10。24 个 @5 漏页中，19 个在 BM25 与 BGE 单臂 top-5 均未命中，2 个仅 BM25 命中、2 个仅 BGE 命中、1 个两臂均命中；至少一单臂在 top-10 命中 10 槽。问题集中于候选召回/融合排序，不能据此断言一种具体权重是唯一根因。

检查 `semantic.bge_search` 与 `hybrid_bge_search` 发现同分时依赖 NumPy/字典顺序，可能改变跨文档排名。新增稳定 `chunk_id` 次级排序和纯内存交叉文档回归。修复后在同一 50 题/30 篇冻结开发集复跑 BM25、BGE、hybrid；页 Recall@5/10 与短语 chunk Recall@5/10 均逐臂和旧报告完全一致：BM25 54.2373%/67.7966% 与 40.6780%/47.4576%；BGE 40.6780%/45.7627% 与 22.0339%/32.2034%；hybrid 59.3220%/69.4915% 与 42.3729%/49.1525%。因此修复保证并列排序可复现，但没有改善当前数据的召回，也未关闭 24 个漏页。不能将开发集复跑称为泛化收益。

逐槽报告在 `.tmp/pt5-pt14-public-50-slot-diagnostic-20261207-a311/slot-diagnostic.json`；它核验无原题/短引文本泄漏。运行使用本地缓存 BGE revision `7999e1d3359715c523056ef9478215996d62a620`，90 次本地 embedding 推理，外部模型/API 调用 0。原始报告未覆盖；临时副本和诊断文件保留。定向合成合同与排序测试：**10 passed**。

## 公开 50 题 hybrid RRF 候选深度消融（2026-12-07）

在同一已揭盲开发集和同一 59 evidence slots 上，固定 RRF 权重 2:1、`k=60`，比较 BM25/BGE 单臂候选池 10、20、50。旧默认 pool=50 为基线；新参数只作显式离线消融，默认检索不变。外部模型/API 调用 0；本地缓存 BGE revision 与上一报告一致，135 次 query embedding。逐槽结果只记录哈希 ID 与目标 rank，没有题面或 gold 原文。

| hybrid 候选深度 | 页 Recall@5/10 | 短语 chunk Recall@5/10 | 平均/P95 耗时（ms） |
|---|---:|---:|---:|
| 10 | 55.93% / 67.80% | 44.07% / 47.46% | 177.250 / 193.834 |
| 20 | 57.63% / 64.41% | 44.07% / 45.76% | 164.885 / 192.667 |
| 50（现有 RRF） | 59.32% / 69.49% | 42.37% / 49.15% | 173.572 / 196.904 |

BM25 pool50 页 Recall@5/10 为 54.24%/67.80%，短语 chunk 为 40.68%/47.46%，平均/P95 为 84.022/104.180 ms；BGE pool50 分别为 40.68%/45.76%、22.03%/32.20%、89.228/101.076 ms。hybrid 耗时包括 BM25、BGE 与 RRF 查询，不含模型装载；单次 45-query 开发诊断，不是稳定性能结论。

逐槽变化：pool10→50 页 @5 新命中 5、丢失 3；页 @10 新命中 4、丢失 3。短语 chunk @5 新命中 2、丢失 3；@10 新命中 2、丢失 1。pool20→50 页 @5 新命中 3、丢失 2；短语 @5 新命中 1、丢失 2。pool50 与现有报告的四项 Recall 完全一致。浅池在短语 @5 有小幅净增，但页 @5 与 @10 没有同时优于基线；深度 20/50 的页和短语指标互有取舍。故不改默认候选深度，也不宣称整体提升。

逐槽报告保留于 `.tmp/pt5-pt14-candidate-depth-ablation-20261207-cc7/candidate-depth.json`。复现脚本：`scripts/ablate_pt5_pt14_hybrid_candidate_depth.py`；输入是同一公开隔离索引副本，需在新的 `.tmp/` 唯一目录保存输出。

## 公开 50 题 RRF 权重与 rank constant 消融（2026-12-07）

复用同一公开隔离索引、BGE 缓存和 50 题/59 证据槽，固定两臂各取 top-50、融合输出 top-10；比较 BM25:BGE 权重 1:1、2:1、1:2 与 `rank_constant` 20、60、100。每个配置复用相同 BM25/BGE 候选，只重新融合，不按题号或题面调整。数据已揭盲；只测检索，不测答案或拒答正确性。45 道可答题触发本地 BGE query embedding 45 次，外部模型/API 调用 0。

| BM25:BGE | k | 页 Recall@5/10 | 短语 chunk Recall@5/10 | P95（ms） |
|---|---:|---:|---:|---:|
| 1:1 | 20 | 59.32% / 64.41% | 42.37% / 47.46% | 421.701 |
| 1:1 | 60 | 54.24% / 66.10% | 37.29% / 47.46% | 421.578 |
| 1:1 | 100 | 54.24% / 66.10% | 37.29% / 47.46% | 421.570 |
| 2:1 | 20 | 55.93% / 69.49% | 44.07% / 49.15% | 421.563 |
| **2:1（现有默认）** | **60** | **59.32% / 69.49%** | **42.37% / 49.15%** | **421.547** |
| 2:1 | 100 | 54.24% / 71.19% | 37.29% / 49.15% | 421.546 |
| 1:2 | 20 | 47.46% / 55.93% | 30.51% / 33.90% | 421.565 |
| 1:2 | 60 | 52.54% / 57.63% | 32.20% / 35.59% | 421.670 |
| 1:2 | 100 | 52.54% / 57.63% | 32.20% / 35.59% | 421.579 |

2:1、k=100 将页 Recall@10 从默认 41/59 提到 42/59，但 Recall@5 从 35/59 降到 32/59，短语 Recall@5 从 25/59 降到 22/59。2:1、k=20 让短语 Recall@5 多命中 1 槽，但页 Recall@5 少命中 2 槽。1:1、k=20 的页 Recall@5 持平，其他召回指标未全面优于默认。权重和常数没有形成跨指标的稳定优势，默认 2:1、k=60 保持不变。P95 在同一次单机运行中为 421.546–421.701 ms；候选检索共用，变化只在融合阶段，不能据此宣称稳定性能差异，也不与旧报告的不同计时口径直接比较。

报告：`.tmp/pt5-pt14-rrf-fusion-20261207-a1/rrf-fusion.json`。脚本：`scripts/ablate_pt5_pt14_rrf_fusion.py`。报告只含哈希标识和排名，不含题面、答案或引文正文；不得将已揭盲开发结果当作泛化证据。
