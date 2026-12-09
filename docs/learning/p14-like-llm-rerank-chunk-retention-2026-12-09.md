# P14-like LLM rerank 同页证据保留（2026-12-09）

## 可复现缺陷

现有 dense rerank 已按 chunk 去重，但 LLM rerank 仍调用 page-level 去重。新加的假 provider 回归输入三条证据 chunk，其中两条来自同一页；修复前结果只有两条，遗漏同页第二条证据。该 fixture 只模拟机制，不含 P14 原题、gold、引文或论文内容。

## 修复

LLM rerank 现在用 `_unique_chunk_rows` 构造最多 12 条候选，并将 `chunk_id` 与各 chunk 摘录分别交给 rerank 边界；输出仍保留来源 SHA、物理页码和 chunk ID。候选页摘要仍按 SHA+页去重，保持 `rerank_candidate_pages` 评测元数据含义。请求使用 `chunk_order`；解析器继续接受旧 `page_order`，以兼容已有 provider 响应。只替换假 provider，没有真实模型调用。

## 复现与验收

新回归先失败：预期 `[a2, a1, b1]`，旧实现只返回 `[a1, b1]`。初次实现切换后，整套测试捕获 fallback 分支残留变量 `pages`；改为使用候选 `evidence_rows` 后通过。最终断言还核验排序结果保留每个 chunk 的 SHA/页码，candidate page metadata 对重复页只记一条。

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_semantic_rerank.py tests/test_p14_synthetic_chunk_coverage.py tests/test_page_content_migration.py tests/test_no_pdf_enterprise_e2e.py tests/test_incremental_noop_index.py tests/test_fts_zero_limit.py tests/test_access_control.py tests/test_parent_context_qa.py tests/test_s1.py tests/test_pt4_acl_retrieval_regressions.py -q --basetemp .tmp\enterprise-p14-generic-20261209-r4\basetemp -p no:cacheprovider
```

结果：**80 passed**。第一轮缺陷复现为 1 failed；中间修复轮捕获 fallback `NameError`；最终回归通过。最终日志保存在 `.tmp/enterprise-p14-generic-20261209-r4/pytest.log`。`git diff --check` 通过。

测试覆盖合成 rerank 候选、页级增量/复用、ACL 先过滤、父上下文租户/version 边界和旧 rerank 响应键兼容。未运行 `tests/test_gold.py`；未读取 `evals/gold.jsonl`、私人 PDF 或 P14/PT15 gold；未调用模型或网络。P14 原题答案、拒答质量和 PT15 heldout 仍未由本轮验收。
