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

## 向量 ACL 前置过滤补验（2026-12-09）

此前合成端到端测试证明 BM25/FTS 在 Top-K 前过滤 ACL，但缺少向量分支同等回归。新增 `test_vector_acl_filters_foreign_high_score_before_top_k`：以 Markdown 合成语料建向量索引，先确认蓝租户 owner 的 Top-1 是跨租户高分文档，再确认红租户 reader 的 `limit=1` 返回其授权文档。这样可区分向量候选前过滤与取 Top-K 后再删权限结果。

本测试单独 **1 passed**；增量、无 PDF 集成、父子上下文、页缓存迁移、排序、引用失败路径与请求预算相关聚焦套件合计 **45 passed**。仅验证本地 TF-IDF/SVD 向量索引的合成 ACL 行为；不验证 BGE 模型、真实论文、生产身份系统或 P14/PT15 效果。本轮未读取现存 PDF/gold，未调用模型/余额 API，未推送。
