# P14-01-like 合成证据 chunk 覆盖回归（2026-12-09）

## 坏例机制

历史 P14-01 报告记录同页多条必要证据在 dense rerank 后从 3/3 降到 1/3，触发 Rerank/Reflect 拒答。真实 P14 fixture 的本地 PDF/答案复跑本轮不可用；本记录不复刻其题面、数值、gold 或论文内容。

## 合成复现与修复核验

新增 `tests/test_p14_synthetic_chunk_coverage.py`。夹具包含两个合成页和三条必要 evidence chunks，其中两条位于同页。测试先以旧的 page-level dedup 函数复现只保留 2/3 chunk；再调用当前真实 `hybrid_bge_dense_rerank_search` 路径，确认 chunk-level dedup 保留 3/3。没有按题 ID、题面或文本配置分支；mock 只替代 embedding/candidate provider 边界。

命令：

```powershell
D:\Anaconda3\envs\NN\python.exe -m pytest tests/test_p14_synthetic_chunk_coverage.py tests/test_semantic_rerank.py -q --basetemp .tmp\p14-synthetic-chunk-20261209-r2 -p no:cacheprovider
```

结果：**7 passed**；`git diff --check` 通过。此回归只验证检索重排保留合成证据 chunk，不证明 P14-01 答案正确、拒答质量或真实 PDF provenance。答案准确率、拒答率未测；未读取私人 PDF/gold，未调用模型。真实 P14 原报告中的修复结果仍是历史证据，本轮没有重放。
