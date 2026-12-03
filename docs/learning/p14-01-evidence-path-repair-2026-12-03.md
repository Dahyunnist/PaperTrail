# P14-01 证据组织修复（2026-12-03）

## 失败证据

旧模型评测在 `synthesis_or_review` 阶段拒答。覆盖缺口称两个容器没有样本量；旧 extractive 输出只包含两条故障率证据。冻结 gold 要求样本量与两条故障率，且都在 Study B 同一篇、同一页。

代码原因是每篇论文默认最多选两条短引。对同时包含实体逐项计算和整体统计的问题，这会删掉必要的第三条证据。

## 改动和复测

`papertrail.qa` 现在识别“实体枚举 + 整体统计 + 数值指标”问题，并将同篇论文证据上限提高到可覆盖多个实体事实及整体事实的数量。总证据数仍受用户请求的 `limit` 限制。

复测只用冻结 P14 合成题和 manifest 绑定的合成 PDF。题目、gold 与 PDF 哈希在本地核对；模型调用为 0。全部 3 条必需证据均通过原 PDF 哈希/页码/短引校验并进入上下文。12 项定向回归通过。机器报告：[P14-01 evidence path](../../reports/p14-01-evidence-path-repair-2026-12-03.json)。

复测命令：

```powershell
.\.venv\Scripts\python.exe scripts\evaluate_p14_01_evidence_path.py
.\.venv\Scripts\python.exe -m pytest tests\test_p14_01_evidence_path.py tests\test_p14_full_retrieval_context.py tests\test_pt2_synthetic_retrieval.py -q -p no:cacheprovider
```

## 边界

这次关闭的是初始证据准备缺口，不是回答质量。首次四臂真实生成后，纯向量与 BM25+BGE/RRF 给出部分回答；Rerank 与 Reflect 仍拒答。离线逐臂检查发现 dense rerank 将同一页的不同 chunk 压成一条，导致必需证据从 3/3 降到 1/3。

## Dense rerank 修复与真实复测

Dense rerank 现保留不同 chunk，只去重相同 chunk。新增回归保护同页多 chunk；定向语义检索测试 **6 项通过**。冻结 P14-01 模型关闭复核中，四臂都选中 **3/3** 必需引文。可复现机器报告：[四臂引文覆盖](../../reports/p14-01-dense-chunk-coverage-2026-12-03.json)；运行 `python scripts/evaluate_p14_01_dense_chunk_coverage.py`，模型调用为 0。

随后只重跑受影响的 Rerank 和完整 Reflect 臂。两臂都不再拒答，claim 支持审查通过；Reflect 的 coverage outcome 为 `sufficient`。两臂的 `model_reported_complete` 仍为 false，状态仍是 partial。机器报告只存脱敏状态、费用、延迟和页级引用，不保存答案文本；没有独立裁定答案算术正确性。因此拒答回归已修复，回答完整性和事实准确性仍未验收。

首次四臂报告：[初始 live retest](../../reports/p14-01-four-arm-retest-2026-12-03.json)。修复后两臂报告：[dense rerank live retest](../../reports/p14-01-four-arm-dense-fix-live-2026-12-03.json)。两次费用上界分别为 `$0.00818772` 和 `$0.00476796`；累计账本峰值 `$0.54717384 / $1.50`。两次仅使用合成 P14-01 题与四份哈希核验的合成 PDF；gold 未发送。
