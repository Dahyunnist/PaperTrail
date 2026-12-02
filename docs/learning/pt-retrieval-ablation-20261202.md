# PT-2/PT-3 公开开发集检索消融（2026-12-02）

## 范围与复现

使用 PT7、PT8、PT10、PT11 四个公开开发组，共 16 道可回答题、20 个目标页。报告绑定 runner commit `0e7414e7b2b591ac5e3bd7f4e5e07de58d5b7c20`，记录各公开 gold 与开发索引 SHA-256。报告只保留聚合计数，不含题面、引文或逐题 gold。模型调用数为 0。

旧 `.local` 开发索引缺少当前 schema 的 `collections` 表。为保护源文件，先用 `scripts/prepare_pt_public_ablation_indexes.py` 将四个公开开发索引复制到新临时目录，再只迁移副本。脚本拒绝覆盖已存在目录，并核验四个源索引哈希未变。复制清单和索引副本保留在本机 `.tmp/`。

```powershell
.\.venv\Scripts\python.exe scripts\prepare_pt_public_ablation_indexes.py --output-dir .tmp/pt-public-ablation-index-20261202-r2
.\.venv\Scripts\python.exe scripts\evaluate_pt_retrieval_ablation_dev.py --database-dir .tmp/pt-public-ablation-index-20261202-r2 --output evals/pt7-pt8-pt10-pt11-retrieval-ablation-20261202.json --summary-only
.\.venv\Scripts\python.exe -m pytest tests\test_pt_retrieval_ablation_dev.py tests\test_pt2_pt3_public_development_audit.py -q -p no:cacheprovider
```

## 结果

| 模式 | 深度/输出 | 页召回 | 精确引文片段召回 |
|---|---:|---:|---:|
| BM25 | 20 | 70% (14/20) | 50% (10/20) |
| BM25 | 40 | 95% (19/20) | 70% (14/20) |
| BM25 | 80 | 95% (19/20) | 85% (17/20) |
| 扩展 BM25 | 20 | 75% (15/20) | 55% (11/20) |
| 扩展 BM25 | 40 | 90% (18/20) | 75% (15/20) |
| 扩展 BM25 | 80 | 100% (20/20) | 90% (18/20) |
| 扩展 BM25 + 元数据重排 | 80 候选降至 20 | 75% (15/20) | 55% (11/20) |
| 扩展 BM25 + 页去重 | 80 候选降至 20 | 90% (18/20) | 45% (9/20) |

扩展 BM25 从深度 20 增至 80，页召回提高 25 个百分点，精确片段召回提高 35 个百分点。元数据重排和页去重在这个开发样本上没有超过扩展 BM25@20；不据此改变默认策略。

## 未验收项与边界

- 报告还记录 `ask(..., generate=False)` 和多种摘录选择器；top-5 QA 两模式均为页召回 50% (10/20)、精确片段召回 25% (5/20)。
- 这是四个开发组的诊断结果，不是冻结 holdout，也不代表答案正确率或跨领域效果。
- 本节首轮仅比较 BM25/扩展 BM25 与本地词面选择器；后续“离线 BGE 与 RRF 对照”及“50 题/30 篇公开语料扩展诊断”已分别补跑 BGE/RRF。LLM rerank 和完整生成闭环仍未运行。
- 样本均为可回答题。因此拒答精确率不可计算；无生成器或人工复核，答案正确率不可计算；未调用模型，不报告模型 Token 或模型延迟。
- PT1 双人标注与冻结 holdout 仍未完成。历史 PT10/PT11 漏检和 2026-11-15 审计计数漂移仍是未解决坏例。

机器可读汇总：[检索消融报告](../../evals/pt7-pt8-pt10-pt11-retrieval-ablation-20261202.json)。

## 离线 BGE 与 RRF 对照（2026-12-02）

为隔离个人索引，新增独立 runner：只接受 PT7/PT8/PT10/PT11 来源 manifest 中登记的 CC BY 4.0 development PDF，并逐份校验 SHA-256；从 12 份公开 PDF 新建临时 SQLite 索引，不读取 `.local`。在本地 CPU、强制 Hugging Face 离线模式下加载已缓存的 `BAAI/bge-small-zh-v1.5`（revision `7999e1d3359715c523056ef9478215996d62a620`）。开发 gold 只在本机打分，报告仅写聚合数和哈希。外部模型调用为 0。

| 检索臂 | 页 Recall@5 | 页 Recall@10 | 精确短语 chunk Recall@5 | 精确短语 chunk Recall@10 | 平均/P95 延迟（ms） |
|---|---:|---:|---:|---:|---:|
| BM25 | 55% | 65% | 40% | 50% | 78.578 / 120.680 |
| BGE | 55% | 65% | 30% | 45% | 181.320 / 515.071 |
| BM25+BGE/RRF | 65% | 65% | 50% | 55% | 238.803 / 353.730 |

本轮相同索引、相同 16 题和 20 个证据槽；混合臂在 Recall@5 高于两单臂，但 Recall@10 页覆盖与 BM25 持平。BGE 单臂没有优于 BM25，混合臂延迟更高。延迟来自单次暖查询测量，不含 PDF 解析、建索引和模型启动；16 题 P95 易受单题波动影响，不是稳定性能值。样本是已见开发集，不是盲测；不能据此声称生成答案、拒答或生产质量提升。没有运行 LLM rerank、生成、Reflect，也没有计算 token 成本或答案正确率。临时数据库、BGE 向量和失败的首轮索引副本保留在 `.tmp/`，不提交。

复现先用具备 PyMuPDF 的环境建隔离索引，再用具备 sentence-transformers 的本地环境执行评估；模型下载关闭：

```powershell
$env:HF_HUB_OFFLINE = '1'
$env:TRANSFORMERS_OFFLINE = '1'
python scripts/evaluate_pt_public_bge_ablation.py --work-dir .tmp/pt-bge-public-<run-id> --output evals/pt7-pt8-pt10-pt11-bge-ablation-20261202.json --prepare-index-only
python scripts/evaluate_pt_public_bge_ablation.py --work-dir .tmp/pt-bge-public-<run-id> --output evals/pt7-pt8-pt10-pt11-bge-ablation-20261202.json --evaluate-existing-index
python -m pytest -q -p no:cacheprovider tests/test_public_bge_ablation_contract.py
```

详细聚合、来源 manifest/gold 哈希与样本边界见[机器可读 BGE 报告](../../evals/pt7-pt8-pt10-pt11-bge-ablation-20261202.json)。

## 50 题/30 篇公开语料扩展诊断

为匹配计划样本规模，新增 `--full-public-50-diagnostic` 入口，覆盖 PT5–PT14 的 10 个 manifest 与 30 篇 CC BY 4.0 PDF。runner 逐份核 PDF 哈希，并核对 manifest 声明的 gold 路径与 SHA-256。隔离索引写入新的 `.tmp/` 目录；不读取 `.local`。PT6/PT9/PT12 的 manifest 标为 `test_holdout`，本次显式允许它们只用于揭盲诊断；PT15/PT17 的 final-paper-disjoint holdout 未读取。外部模型调用为 0。

50 题中 45 题可答、5 题不可答。检索召回只对 45 道可答题和 59 个 gold 页/短语槽计分；不可答拒答率未测。

| 检索臂 | 页 Recall@5/10 | 精确短语 chunk Recall@5/10 | 平均/P95 延迟（ms） |
|---|---:|---:|---:|
| BM25 | 54.24% / 67.80% | 40.68% / 47.46% | 130.904 / 185.433 |
| BGE | 40.68% / 45.76% | 22.03% / 32.20% | 173.240 / 237.498 |
| BM25+BGE/RRF | 59.32% / 69.49% | 42.37% / 49.15% | 290.640 / 427.394 |

相较 BGE，混合臂页 Recall@5 +18.64 个百分点；相较 BM25 +5.08 个百分点。混合臂 P95 延迟约 1.54 倍 BM25。结果来自已见公开题，包含曾标记为 holdout 的 PT6/PT9/PT12；这些题已揭盲，不得再声称盲测。这里只测检索候选覆盖，不测生成答案、拒答、LLM rerank、Reflect、token 成本或生产性能。

复现：

```powershell
.\.venv\Scripts\python.exe scripts\evaluate_pt_public_bge_ablation.py --work-dir .tmp\pt-bge-public-50-<run-id> --output evals\pt5-pt14-public-50-bge-ablation-20261202.json --prepare-index-only --full-public-50-diagnostic
$env:HF_HUB_OFFLINE = '1'
$env:TRANSFORMERS_OFFLINE = '1'
python scripts\evaluate_pt_public_bge_ablation.py --work-dir .tmp\pt-bge-public-50-<run-id> --output evals\pt5-pt14-public-50-bge-ablation-20261202.json --evaluate-existing-index --full-public-50-diagnostic
python -m pytest -q -p no:cacheprovider tests\test_public_bge_ablation_contract.py
```

完整聚合和 manifest/gold 哈希见[机器报告](../../evals/pt5-pt14-public-50-bge-ablation-20261202.json)。
