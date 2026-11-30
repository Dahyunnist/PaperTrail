# PT-2 来源清单离线边界核对（2026-11-30）

只检查索引器、来源清单解析和合成回归。新增越权相对路径用例：清单路径指向授权根目录外的临时合成 PDF 时，索引器拒绝输入，且尚未创建数据库。

并运行现有合成回归，核验内容 SHA 匹配、同内容副本去重、不同内容版本区分、增删来源协调，以及解析/写入失败时批次回滚。定向组 6 项通过：

```powershell
python -m pytest -p no:cacheprovider -q tests/test_s1.py::test_selection_rejects_relative_path_escape_before_database_creation tests/test_s1.py::test_s1_indexes_text_pages_notes_versions_and_exact_duplicates tests/test_s1.py::test_reconcile_updates_changed_paths_and_removes_deleted_sources tests/test_s1.py::test_reconcile_parse_failure_keeps_published_index_then_retry_succeeds tests/test_s1.py::test_reconcile_write_failure_rolls_back_entire_batch_then_retry_succeeds tests/test_pt2_hybrid_version_lifecycle.py
```

未发现需要修改索引器实现的可复现缺陷；原子回滚、哈希版本与重复检测已有合成覆盖。没有读取真实来源清单、gold、私人 PDF、现有数据库或密钥，没有调用模型。所有新输入与数据库只由 pytest 写入临时目录。

这组测试证明本地确定性边界，不证明真实语料质量。PT-2 真实独立完整证据覆盖仍依赖 PT-1 双标与仲裁；PT-1 当前暂停。
