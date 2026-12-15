# 页内容地址索引迁移（2026-12-07）

## 范围

本阶段只用测试生成的合成 PDF 与临时 SQLite。未读取私人 PDF、gold、索引或密钥；未联网、未调用模型、未提交或推送。

新增 schema v6：`chunk_contents` 按规范化正文与文本来源寻址；`version_pages` 保存版本、物理页、索引页 SHA、轻量文本 SHA、布局 SHA、解析器版本、section 前后状态、缓存块数及指纹来源；`version_page_blocks` 缓存每页原始解析块；`version_chunk_map` 将版本/页/chunk 映射到共享内容。`chunks` 增加可空 `content_id`，保留原有版本级 chunk、section、chunk ID 与 `chunks_fts`。布局 SHA 对稳定序列化的块类型、bbox、span 文本/字体/大小/flags/颜色与几何、图像尺寸/字节哈希、页面 rect/cropbox/rotation、矢量绘图类型/边界/路径做 SHA-256。

旧 v2/v3/v4/v5 数据库在首次可写打开时自动迁移。迁移使用 SQLite savepoint；失败会回滚新增 DDL、回填和 schema 版本号。旧 chunk 不能还原被过滤的原始页文本，因此回填页指纹标记 `legacy_reconstructed`，不用于页复用。v4 页没有原始解析块缓存计数，v5 页没有布局 SHA；两者在补齐新指纹前安全回退到解析。每次换版读取全部页文本，并调用 PyMuPDF 字典与绘图接口计算轻量文本 SHA 和布局 SHA。只有文本、布局、解析器版本、section 前态和原始块数都匹配时才复用缓存块并跳过版面语义解析与 `_split_long`；布局改变会重解析并重建对应页，即使提取文本完全相同。该正确性检查意味着 `get_text("dict")` 和 `get_drawings()` 仍会对所有页运行，不能宣称省掉底层布局提取成本。若前页标题变化导致 section 前态不同，后续页也会安全重解析。新版本仍创建版本专属 chunk ID、映射和旧版 FTS 行，以保持旧引用和查询语义。未变页共享 content ID，内容级 FTS 不重复插入。旧查询仍为主路径；`search_content_shadow` 是 ACL 受限的影子读取，不切换线上检索。

ACL 由映射连接到当前 `paper_versions`，并在 SQL `WHERE` 中、排序和 LIMIT 前校验 collection owner。移除版本时映射级联删除；没有版本引用的共享内容才从内容 FTS 和内容表清除。版本 SHA 改变后，旧 version 被 detach，旧 SHA 的证据读取仍拒绝。

## 验收

命令：

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_page_content_migration.py tests/test_s1.py tests/test_access_control.py tests/test_pt2_hybrid_version_lifecycle.py tests/test_pt4_acl_retrieval_regressions.py tests/test_s3.py tests/test_jobs.py tests/test_parent_context_qa.py -q --basetemp .tmp\layout-fingerprint-v6-final -p no:cacheprovider
```

结果：**97 passed**。运行集包含迁移、S1、ACL、PT2 版本生命周期、PT4 ACL、S3、后台任务和父上下文。回归验证旧 schema 回填、内容复用、影子候选 parity、ACL、删页/旧引用失效、迁移与整批写入回滚、相同页面复用、文本相同但布局变化时重解析并重建 chunk、section 前态回退，以及 v4/v5 升级。合成修订两页 PDF并保留一份旧副本时，计数为 `layout_reused_pages=3`、`layout_parsed_pages=1`、`reused_pages=1`、`reparsed_pages=1`、`extracted_pages=4`；唯一语义版面解析页为第 2 页，`split_call_count=1` 且唯一 splitter 输入来自变更页。布局指纹需扫描字典/绘图，因此这些数不表示省去了 PyMuPDF 提取。旧临时运行 `elapsed_ms=26.917` 未包含 v6 布局指纹成本，不作为本版本性能基准。

## 限制

这是双写与影子读阶段。旧 `chunks_fts` 仍是权威检索路径；影子 FTS 的 BM25 分数不能直接与旧索引比较，因为共享内容改变了 FTS 文档频率。布局指纹检查需要对每页执行 PyMuPDF 字典/绘图提取；缓存命中只省去版面解释、块重组与 chunk splitting，不能省去字典提取。布局哈希覆盖块类型、bbox、span 几何/样式和矢量图形；PDF 渲染器行为或外部资源差异仍需真实语料校验。旧 FTS 为每个新版本仍写版本专属行。真实语料 parity、并发迁移、生产数据库备份/回滚演练均未执行。`extracted_pages` 计文本抽取页，`layout_reused_pages` / `layout_parsed_pages` 计缓存命中与语义版面解析，`reparsed_pages` 计未复用页的 chunk 切分/映射构建量。

## 后台状态可追溯性

静态检查发现 `index_selection` 已返回页级复用、重解析和耗时计数，但后台 worker 完成时丢弃这些计数。状态 API 现在在 `progress.index_summary` 返回固定白名单的聚合数值与 `issue_count`；不复制文件名、路径或 issue 内容。重试与上传状态合同不变。

离线验证：`tests/test_jobs.py` 检查重试后统计可见，未知字段不外泄，布尔值不作为计数接受。测试注入合成索引结果，没有执行 PDF 索引。

## 换版与删除原子性审计

`index_selection(reconcile=True)` 先在事务外解析整批输入；解析失败不会改索引。随后 source-location detach、旧版本及其 sections/chunks/page maps 删除、新版本 chunks/两套 FTS/page cache 写入、孤立共享内容回收和 `index_revision` 更新都在同一 SQLite 事务。现有写入中断回归扩展到对比 `papers`、`paper_versions`、locations、sections、chunks、旧/影子 FTS、页缓存、版本映射、共享内容及 revision 全表快照。

上传删除在一个 SQLite 事务中删除 location；无其他 location 时再删版本、旧 FTS、级联的 chunks/sections/page maps/cache，回收共享内容及影子 FTS，并更新 revision。注入共享内容回收异常后，DB 快照、检索结果、向量 revision 和合成 PDF 均保持原状；恢复后删除成功，BM25、影子检索及重建后的向量检索不再返回被删版本。向量工件是独立文件，不随 SQL 事务即时删除；revision 变化让下次向量查询重建它。测试保留另一篇合成文档，验证惰性重建，不触碰真实语料。

后续离线核对扩展到非 `reconcile` 单文档路径。失败注入在 `_insert_document` 完成写入后抛错，SQLite per-document context 会回滚旧版本 detach、新版本、两套 FTS、page maps 和共享内容；发现聚合 `locations_changed` 原先在事务内提前置位，失败后仍会错误递增 `index_revision`。现已只在 per-document 事务成功提交后合并该标志。新测试逐表快照、查询旧/新 marker 与 revision；失败后状态完全一致。

## 相同内容版本的无解析快路径

进一步核对发现，即使文件 SHA 和 `PARSER_VERSION` 都命中当前索引，普通与 `reconcile=True` 两条路径仍先调用 Markdown/PDF parser，再由 `_insert_document` 判为 duplicate。现先按 SHA/解析器版本查当前版本；命中时只确保 source location 存在并计为 duplicate，跳过文本/布局解析、chunk 重建和 FTS 写入。来源清单仍会读取文件计算 SHA，以验证输入未变；这不是免读源文件的增量协议。

回归使用临时合成 Markdown，首次入库后将 parser 替换为立即失败的函数，再对普通和 reconcile 两条路径各重导入一次。两项均通过，旧检索命中和 `index_revision` 不变，页提取与 chunk 写入计数为 0。命令在当前缺 PyMuPDF 的 pytest 环境中仅为导入 `s1_index` 注入空 `fitz` 模块；测试数据是 Markdown，未调用 PDF API。结果：`tests/test_incremental_noop_index.py` **2 passed**；没有重跑 PDF 全套。

验收状态核对：P14-07 的公开开发集检索扩展与 P14-01 的四臂 chunk 去重修复有历史报告，但本轮未重放其 gold 或模型轨迹。最新公开 50 题报告仍是检索指标，不是生成/拒答验收。PT15 没有本轮可安全运行的专项结果；其真实 gold 与端到端质量不得据此标记通过。

## FTS 非正 Top-K 边界

合成 Markdown 回归先复现 `s1_index.search(..., limit=0)` 返回一条授权命中：SQL 为零 limit 预留至少一个候选，结果循环也会先追加再检查数量。`search_or` 与内容影子 FTS 使用相同循环/候选逻辑。现三种入口在查询前对 `limit <= 0` 返回空列表。参数化测试覆盖三种入口的 0 与 -1；与无解析重复导入测试合跑：**8 passed**。该修复只约束 Top-K 数量，不替代 ACL；现有 FTS owner `EXISTS` 仍在 SQL 的排序和 LIMIT 前执行。无模型调用、无 PDF/gold 访问。

最新安全定向命令（纯合成 fixtures）：

```powershell
$base = ".tmp\final-synthetic-audit-20261207-<唯一值>"
.\.venv\Scripts\python.exe -m pytest tests/test_page_content_migration.py tests/test_s1.py tests/test_access_control.py tests/test_pt2_hybrid_version_lifecycle.py tests/test_pt4_acl_retrieval_regressions.py tests/test_s3.py tests/test_jobs.py tests/test_parent_context_qa.py tests/test_pt3_citation_failure_paths.py tests/test_pt3_adversarial_synthetic.py -q --basetemp $base -p no:cacheprovider
```

结果：**104 passed**，`git diff --check` 通过。P14 full/evidence-path 与 PT15 专项数据回归未执行；前者读取 gold，后者仓库无专用测试模块。本轮仅确认已有测试合同与历史状态，不宣称 P14/PT15 数据重放或质量复验。

## 无 PyMuPDF 企业检索合成集成回归（2026-12-09）

新增 `tests/test_no_pdf_enterprise_e2e.py`，以合成 Markdown、临时 SQLite 和解析器适配器验证页级复用：同 SHA 文档由既有无解析测试覆盖；修订版本只重切变更页，未变页复用 content ID。另一用例把高排名外部文档与低排名授权文档放入同一 FTS 查询，`limit=1` 仍返回授权候选；再验证同租户 parent context 可回捞，错租户与 stale version ID 不附加父上下文。测试无 PDF/PyMuPDF、gold 或模型依赖。

复跑命令：

```powershell
D:\Anaconda3\envs\NN\python.exe -m pytest tests/test_no_pdf_enterprise_e2e.py tests/test_incremental_noop_index.py tests/test_fts_zero_limit.py -q --basetemp .tmp\no-pdf-e2e-final-20261209-b1 -p no:cacheprovider
```

结果：**10 passed**；`git diff --check` 通过。此回归仅证明合成 Markdown/parser-adapter 与临时 SQLite 合同，不覆盖真实 PDF 布局、真实语料内容、完整公开 50 题重跑、P14/PT15 答案准确率、真实 LLM 或生产认证。未读取私人 PDF/gold，未调用模型；已有临时目录未清理。
