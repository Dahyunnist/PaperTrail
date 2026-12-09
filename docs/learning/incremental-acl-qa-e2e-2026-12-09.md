# 增量入库到引用核验合成端到端回归（2026-12-09）

## 覆盖链路

新增 `tests/test_incremental_acl_qa_e2e.py`，在 pytest 临时目录创建两份合成 PDF、SQLite 索引和 tenant collections。允许文档修订前后保持第 1 页不变、只改第 2 页；计数器证明只解析/切分第 2 页。逐 chunk 对照确认第 1 页及第 2 页未变内容复用 content ID，旧变更 chunk 消失、新 chunk 建立。

测试随后用 owner 检索证明高分 foreign 文档排在前面；reader 以 `limit=1` 检索仍只得到其有权访问的文档，验证 ACL 在 top-k 预算前生效。真实 `qa.ask` 路由接收 fake provider：输入包含经 ACL 筛选的 child 证据和受 ACL 保护的 parent context。结构化 citation 保留当前文档 SHA、物理页码、chunk ID 和 child quote；quote 不包含 parent-only 标记，并通过 `_validate_quote` 对临时合成 PDF 的 SHA、页码和原文校验。

## 复现

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_incremental_acl_qa_e2e.py tests/test_no_pdf_enterprise_e2e.py tests/test_parent_context_qa.py tests/test_page_content_migration.py tests/test_semantic_rerank.py tests/test_pt3_citation_failure_paths.py -q -p no:cacheprovider --basetemp .tmp\enterprise-e2e-final-1de66f3367b24b6a9da1dc5032ef4fa6\basetemp
```

结果：**32 passed**，退出码 0。完整输出保留于 `.tmp/enterprise-e2e-final-1de66f3367b24b6a9da1dc5032ef4fa6/pytest.log`。测试只在临时目录生成 PDF；fake provider 替代生成/审查边界。本轮未读取任何现存 PDF/gold，未运行 `tests/test_gold.py`，未联网或调用模型；未删除或覆盖已有文件/临时目录。

该测试证明合成数据上的增量、ACL、parent-context、child citation 与确定性 QA 路由合同；不代表真实文献准确率、拒答率或生产身份服务验收。
