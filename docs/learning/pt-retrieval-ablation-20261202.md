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
- 本轮仅比较 BM25/扩展 BM25 与本地词面选择器；计划中的 BGE+RRF、LLM rerank 和完整生成闭环未在本轮运行。
- 样本均为可回答题。因此拒答精确率不可计算；无生成器或人工复核，答案正确率不可计算；未调用模型，不报告模型 Token 或模型延迟。
- PT1 双人标注与冻结 holdout 仍未完成。历史 PT10/PT11 漏检和 2026-11-15 审计计数漂移仍是未解决坏例。

机器可读汇总：[检索消融报告](../../evals/pt7-pt8-pt10-pt11-retrieval-ablation-20261202.json)。
