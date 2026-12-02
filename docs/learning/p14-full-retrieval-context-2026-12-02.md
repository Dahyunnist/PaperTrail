# P14 全集检索上下文复核（2026-12-02）

## 范围与复现

本次只复核冻结的 12 道 P14 开发诊断题、4 份一页合成 PDF。runner 先核对 manifest、gold 和 PDF 的 SHA-256，再建隔离索引；比较 BM25 与现有扩展 BM25 的 Recall@5/10。gold 只在本机读取，用于标出预期引文；报告不复制题目答案或引文。模型调用为 0。

```powershell
.\.venv\Scripts\python.exe scripts\evaluate_p14_full_retrieval_context.py
.\.venv\Scripts\python.exe -m pytest tests\test_p14_full_retrieval_context.py -q
```

逐题机器结果见 [完整检索报告](../../reports/p14-full-retrieval-context-2026-12-02.json)。

## 结果

| 检索臂 | Recall@5（预期引文） | 完整证据题数@5 | Recall@10（预期引文） | 完整证据题数@10 | 平均本机耗时 @5/@10 |
|---|---:|---:|---:|---:|---:|
| BM25 | 84.21% | 6/9 | 89.47% | 7/9 | 2.778 / 2.182 ms |
| 扩展 BM25 | 84.21% | 6/9 | 89.47% | 7/9 | 3.455 / 3.372 ms |

这里的 Recall 按 gold 中逐条核验过的引文计算，不是文档命中率、答案准确率或拒答准确率。题目仅 12 道，基于四份单页合成文档；延迟是本机单轮检索值，不是服务 P95。

全量回归 `python -m pytest -q -p no:cacheprovider`：**352 passed、6 failed**。失败为：`test_gold_schema_and_manual_pdf_quotes` 缺少本地原 PDF；`test_local_chat_client_uses_loopback_ollama_json_api` 被 Windows 拒绝 loopback 连接；`test_public_development_audit_scope_and_no_model_guard` 的候选短语块断言为 1、预期 2；3 个 `test_s3` 断言预期 `generated_claims_reviewed`、实际为 `generated_partial`。本次只改检索评测脚本、测试、报告与 README，没有修改这些失败路径所测的产品代码；仍保留这 6 个失败，不据此断言其基线状态。

## 坏例复核

- **P14-01**：旧 QA 报告显示该可答题被拒答，状态为 abstained；两条 claim 均被拒，refusal_stage 为 synthesis_or_review。现有记录不能区分 generation omission 与 review false negative，因此根因未定，也未修复。
- **P14-02**：旧 QA 报告显示状态为 generated_claims_reviewed，answered=true 且 coverage_complete=true。它不是 false abstention。当前检索报告只说明隔离检索能否取回预期引文，不复测综合答案质量。
- **P14-07**：原问题 top-5 与 top-10 均只取回 3 条预期引文中的 2 条。额外对可见开发题运行一次人工改写查询 `urban rural total sample size median deliveries Study A`，top-5 取回 3/3 条引文。此改写在同一开发题上调试，属于诊断候选，不是独立验证；产品查询逻辑未更改。
- **P14-04** 与 **P14-10**：本轮未修改或重跑其 QA 评分；旧报告中跨文献引用不全与对缺失统计量的错误回答仍是已知失败。

## 结论与边界

本次新增的是 12 题检索侧可复现实验，不是升级后的 QA 结果。P14 仍是开发诊断集，不是独立语料留出集。方案要求的 30 篇文献/50 题全语料评测、独立人工双标与模型重排消融尚未由本报告覆盖；缺少语料授权/人工标注或当前预算凭据时保持阻塞，不以合成小样本替代。
