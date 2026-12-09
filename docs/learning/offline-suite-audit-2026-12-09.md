# 离线测试套件审计（2026-12-09）

## 合规复跑

使用仓库现有 `.venv`，未安装依赖。完整离线测试命令：

```powershell
.\.venv\Scripts\python.exe -m pytest tests --ignore=tests/test_gold.py -q -p no:cacheprovider --basetemp .tmp\offline-full-safe-20261209\basetemp
```

结果：**437 passed**，退出码 0。排除整个 `tests/test_gold.py`，避免该模块读取仓库 `evals/gold.jsonl`；人工 PDF 引文核验也不运行。测试输出保存在 `.tmp/offline-full-safe-20261209/pytest.log`，pytest 临时产物保留在同目录。

单独聚焦增量页索引、ACL 前置过滤、父子上下文和 P14 回归：

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_page_content_migration.py tests/test_no_pdf_enterprise_e2e.py tests/test_incremental_noop_index.py tests/test_fts_zero_limit.py tests/test_access_control.py tests/test_parent_context_qa.py tests/test_s1.py tests/test_pt4_acl_retrieval_regressions.py tests/test_p14_synthetic_chunk_coverage.py tests/test_semantic_rerank.py tests/test_p14_retrieval_context.py -q -p no:cacheprovider --basetemp .tmp\offline-focused-20261209\basetemp
```

结果：**82 passed**，退出码 0。P14 测试覆盖合成 chunk 保留与 retrieval-context 合同；它不是答案/拒答质量重评。没有运行 P14 人工 gold 专项测试。

## 执行边界与审计说明

- 首次使用 `D:\Anaconda3\envs\NN\python.exe` 收集测试时，29 个模块因缺少 `fitz` 或 `flask` 导入失败，测试未启动。未安装依赖。
- 随后一次未排除的全套运行得到 441 passed、1 skipped，但包含 `test_gold_schema_and_evidence_pointers_without_opening_source_pdfs`；pytest 测试进程读取并解析了 `evals/gold.jsonl`。此运行不作为遵守本轮“不读 gold”边界的验收证据。之后以排除整个 `tests/test_gold.py` 的命令完成合规复跑。此前读取已发生，不能撤销；我未在终端输出、人工查阅或复制其内容。
- `.tmp/offline-full-20261209/pytest.log` 保留首轮运行日志；`.tmp/offline-full-safe-20261209/` 与 `.tmp/offline-focused-20261209/` 保留合规复跑日志和测试产物。没有删除或覆盖已有临时目录。
- P14 challenge retrieval 测试通过 runner 本地读取 `evals/p14-challenge-gold-20261023.jsonl`，并读取 `evals/p13-synthetic/` 下由 manifest 绑定的合成 PDF；这些是合成 retrieval-only 测试输入，不是私人文献。该测试没有发送 gold/PDF，也不计算答案或拒答准确率。P14 retrieval question 文件与既有报告只做路径盘点，没有打开。
- 文件名盘点显示 PT15 的登记、报告、heldout gold 清单及 fixture PDF 路径存在；本轮只查看路径名，没有读取其内容。仓库没有 `test_pt15*` 专项测试模块；本轮不声称 PT15 数据重放或回归通过。
- 第一条全套命令只因测试代码使用 mock/provider seam 运行；本轮没有主动调用网络或外部模型。增量索引、ACL、父上下文及合成 P14-like 测试均通过上述 82 项聚焦套件。

## 未覆盖

真实私人 PDF/gold、真实身份服务、多租户部署、真实模型生成/拒答质量、PT15 heldout 评测和人工引文复核仍未验证。本记录不把 P14/PT15 数据存在性当作许可或质量证明。
