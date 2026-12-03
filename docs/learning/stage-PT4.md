# PT4：版本对账、索引失效与权限边界

日期：2026-10-23

## 来源版本与增量恢复

`paper_versions.version_id` 仍由源 PDF 的 SHA-256 确定，解析版本另存于 `parser_version`。配置目录的“索引已选来源”现在把所选清单视为这些配置 root 的完整快照：清单遗漏或文件删除会清除旧位置；同一路径哈希变化会解绑旧版本并索引新版本。重复运行不改索引修订号；新增、替换、删除会递增修订号，供向量索引识别过期。源文件从不由对账操作删除。

清单先整体解析和校验，再做对账。完整快照对账把旧位置解绑、论文版本/分块/FTS 写入和索引修订号放在同一个 SQLite 事务中。任一文档写入失败，整批回滚；旧索引继续可查，同一清单可安全重试。进度回调会另开连接写任务表，因此完整快照提交前先缓存进度，提交后再回调，避免与索引事务争用 SQLite 写锁。普通增量索引仍按文档独立提交。后台任务仍按原队列恢复。个人上传采用独立单文件任务，不把它误当成上传目录的完整快照。上传删除只删应用管理目录内文件；共享哈希版本在仍有其他来源位置时保留。

## 测试环境复查

仓库原先没有 `pyproject.toml`、依赖锁或 Python 版本声明；`requirements-dev.txt` 只有宽范围直接依赖。采用本机提供的 Windows x64 CPython 3.12.14，建立 `.venv`，并添加 `.python-version` 与精确版本快照 `requirements-dev.lock`。`pip check` 通过。新环境复现命令见 README。

PT4 临时数据库用例覆盖同清单幂等、源哈希变化、删除失效和修订号。首次定向运行发现 MCP 在请求证据时使用旧 `fitz` 别名，PyMuPDF 新版向 stdout 写弃用警告，破坏 JSON-RPC；改用 `pymupdf` 后通过。

新增第二篇文档写库故障注入：先建立两篇旧版本，再替换来源；在第二篇写入时抛错，断言 SQLite 表、FTS 和修订元数据均回到原快照，旧文档仍可检索且新版本未部分发布。恢复写入后重试，同批两篇新版本完整可检索，旧版本失效。定向命令：`python -m pytest tests/test_s1.py::test_reconcile_write_failure_rolls_back_entire_batch_then_retry_succeeds tests/test_s1.py::test_reconcile_parse_failure_keeps_published_index_then_retry_succeeds tests/test_s1.py::test_reconcile_updates_changed_paths_and_removes_deleted_sources -q`；结果 `3 passed`。

Web 后台进度回调另开 SQLite 连接，若在整批事务内更新任务行会争用写锁。完整快照现在延后发布进度；`tests/test_s5_web.py::test_web_can_index_explicit_authorized_selection` 通过。全套可运行测试：`180 passed, 1 deselected`；排除项是需要 loopback socket 的本地 Ollama 测试，当前受限环境不允许绑定 socket。

完整测试：`52 passed in 26.04s`。已运行 `tests/test_s1.py`、`tests/test_s3.py`、`tests/test_s5_web.py`、`tests/test_mcp_server.py` 定向回归，并运行全量 pytest。没有调用模型。

## Web 与权限边界

文献列表显示内容版本 ID 与哈希。已保存回答显示 claim、原文引句、物理 PDF 页、版本 ID；保存覆盖缺项，可区分有缺项与未记录缺项。

应用与 MCP 服务均使用一个 `PAPERTRAIL_DB`。本地默认 Principal 固定为 `local-dev`。HTTP 认证中间件可通过服务端 WSGI environ 注入 `Principal`；MCP 嵌入调用可显式传入 `Principal`。请求参数和请求体不提供 `user_id` 入口。

本轮加入 `collections(owner_id)`，论文版本关联集合。共享 `access.py` 的检索在 SQL 候选过滤前按 Principal 的 owner 限制；向量和 BGE 检索先筛出授权版本，再计算候选分数。页证据先校验集合所有权，再核验 PDF 当前 SHA 与页码。HTTP `/api/search`、`/api/evidence/<sha256>/<page>`、问答及 MCP `search_papers`、`get_evidence` 共用此授权边界；MCP 资源列表和读取也按 owner 隔离。

测试覆盖 A/B 两个 Principal 的检索隔离、跨集合直接 SHA 读取拒绝、HTTP 与 MCP 共用授权、HTTP 不采信请求体伪造 `user_id`，以及默认 `local-dev` 对既有单用户库的访问。此为应用层授权测试，不代表生产身份认证或完整多租户安全验收。生产部署必须由可信认证中间件注入 Principal；当前不做登录界面。

## API 与隐私

PT4 ACL 定向回归：42 passed。全仓回归：86 passed；单独运行被排除的 `test_local_chat_client_uses_loopback_ollama_json_api`：1 passed。普通运行环境拒绝该测试的 loopback 连接，获准本机回环测试后通过。测试还覆盖旧数据库迁移和重建索引后保留集合 owner。PT4 不调用模型。未读取或提交本机论文路径、私有 PDF、题目、摘录或忽略目录内容。

## 2026-11-16 PT4 离线门禁复核

重新审查 Web/MCP 入口、Principal 注入、collection ACL、direct evidence/resource、上传与 job owner、来源换版/删除、reconcile 原子恢复及旧引用失效。未发现缺失的本地合成门禁，因此不重复改造。

定向运行 `tests/test_access_control.py tests/test_pt4_acl_retrieval_regressions.py tests/test_jobs.py tests/test_s5_web.py tests/test_pt2_hybrid_version_lifecycle.py tests/test_pt3_citation_failure_paths.py tests/test_s1.py`：**56 passed**。全部为临时数据库、合成 PDF/身份和故障注入；没有读私人 PDF 或 gold，也未调用模型。

离线门槛已覆盖：匿名/缺 Principal 失败关闭、请求字段不能伪造身份、跨 owner 搜索/直读/资源/导出/上传/job 拒绝、排序前 ACL、换版/删除后旧引用立即失效、reconcile 后 ACL 继承与版本清理、重建失败回滚并可重试。审计记录见 [PT4 离线门禁复核（2026-11-16）](pt4-offline-gate-rerun-20261116.md)。

追加真实 stdio JSON-RPC 子进程回归：匿名和 JSON-RPC 伪造身份对搜索、资源列表/读取均失败关闭；可信启动层注入的 owner-a、owner-b 各自可读本方证据，不能读取对方证据。命令 `tests/test_mcp_stdio_auth_boundary.py tests/test_mcp_server.py tests/test_access_control.py`：**22 passed**。身份由服务端启动层注入；stdio transport 本身不认证调用者。

仍阻塞部署级验收：需部署方提供实际认证层与 Principal 注入契约，并联测目标 MCP host/transport；跨进程/共享存储隔离也未覆盖。在此之前不宣称生产多租户认证已通过。

## 问答评审页面与导出（2026-11-16）

复杂问题拆解此前未存入 turn 历史，页面和答案评审导出无法复核。新增兼容迁移 `qa_turns.subquestions_json`，Web 对话显示拆解条目，并链接 owner-scoped answer-eval JSONL 下载。导出包含子问题、claims、已校验引用和可填写的人工评分字段；引用继续校验当前 owner、源 SHA、物理页和摘录原文。旧 turn 子问题为空列表。

`tests/test_s5_web.py tests/test_access_control.py tests/test_s3.py`：**64 passed**。仅合成夹具与 mock；未读私人 PDF/gold，未调用模型。人工评分通过下载后填写 JSONL；本页未提供在线评分提交表单。

## 在线答案评分（2026-11-16）

新增对话内评分表单，支持正确、部分正确、错误、正确拒答、错误拒答及备注。保存时从服务端 Principal 取 reviewer 身份；先校验 turn 属于当前 Principal 的 conversation，跨 owner 统一 404。历史页面显示已保存评分，答案评审 JSONL 导出真实评分、reviewer 与备注；底层透明 reward 仍按已有评分公式计算。

`tests/test_s5_web.py tests/test_access_control.py tests/test_reward.py`：**33 passed**。覆盖表单展示、有效评分写入、跨 owner 拒绝、JSONL 往返和 reward 记录；全部合成问答/数据库，无模型、私人 PDF 或 gold。

## 对话列表 owner 隔离（2026-11-16）

首页最近对话原按全库排序，泄露其他 Principal 的对话标题和 ID；直接打开他人对话还会抛未处理异常。最近列表现在按服务端 Principal 过滤，直接访问非本人对话返回 404。测试先复现标题泄露，再验证 owner A/B 隔离。

`tests/test_access_control.py tests/test_s5_web.py`：**33 passed**。均为临时 SQLite 和合成问答，无私人 PDF/gold、模型调用或远端写入。

## PT4 验收矩阵补充（2026-11-16）

逐项核对 reconcile 版本生命周期与原子恢复、BM25/vector/BGE 检索前 ACL、HTTP/MCP direct resources、旧引用失效、引用来源定位、上传/job/conversation/review owner 和首页文献元数据。发现文献列表缺少 collection owner 过滤，先由双 Principal 合成负例复现，再修复 `library_documents` 与 Web 调用，避免跨用户标题、文件名和 SHA 泄露。

全 PT4 离线组：`tests/test_access_control.py tests/test_pt4_acl_retrieval_regressions.py tests/test_mcp_stdio_auth_boundary.py tests/test_mcp_server.py tests/test_jobs.py tests/test_s5_web.py tests/test_pt2_hybrid_version_lifecycle.py tests/test_pt3_citation_failure_paths.py tests/test_s1.py`：**61 passed**。逐项测试名和复现步骤见 [PT4 验收证据矩阵](pt4-offline-gate-rerun-20261116.md)。

已覆盖计划内本地门槛。生产身份/MCP host 与跨进程存储等待部署方；PT1 双标与真实 PT2/PT3 质量等待人工输入。全局仪表盘、笔记和比较数据是否按 Principal 隔离，现有计划未定义，需先定产品边界。

## MCP 资源 stdio 与版本生命周期（2026-11-16）

扩展真实子进程 stdio JSON-RPC 回归，验证双用户 resources/list/read 隔离及源换版：reconcile 前旧 URI 失败并从列表消失；reconcile 后新 SHA 可读、旧 SHA 仍拒绝。此前相同 ACL/版本规则已有内存 handle 和 HTTP 覆盖，本次补实际 stdio transport 链路，无运行时代码变化。

`tests/test_mcp_stdio_auth_boundary.py tests/test_mcp_server.py tests/test_access_control.py tests/test_pt4_acl_retrieval_regressions.py tests/test_pt3_citation_failure_paths.py tests/test_pt2_hybrid_version_lifecycle.py`：**36 passed**。合成 fixture，无模型、私人 PDF 或 gold。生产认证继续依赖部署方身份注入。

## 跨论文证据契约合成复核（2026-11-30）

扩展两篇人工编写的合成 PDF 对照回归，逐条核验比较结果的 `paper_id`、`version_id`、SHA-256、物理页、chunk 和引文与临时 SQLite 索引一致；并核验 evidence ID 唯一、每篇论文均有候选证据。`tests/test_s4.py`：**1 passed**。测试只用临时合成 PDF 和索引，不调用模型，也不改比较器实现。

这验证存储来源与展示引用的数据契约，不验证支持/反对的语义判断。真实 20 题逐 claim 验收仍需 PT-1 双人标注及仲裁；PT-1 继续暂停。本阶段真实语料关口未通过。

## 跨论文冲突与可比性契约检查（2026-11-30）

只检查比较器、界面与合成测试代码，未读取 PDF、索引或 gold。现有流程会并列显示单条证据，每条保留论文、SHA、页码、chunk 与原文；用户可分别标注“支持”或“反对”。既有两篇合成论文测试已覆盖相反立场标签及来源核验，本次不重复添加测试。

流程没有指标比较矩阵、不可比状态或逐格来源字段，也不会自动把不同论文段落配成冲突对。因此它支持人工并列审阅，不满足“将不可比指标标为不可比、每个比较单元都可追溯来源”的验收契约。当前未定义该契约，不宣称此项通过；需先冻结合成比较表的数据结构与不可比判定规则，再实现和验证。

真实五题跨论文关口仍因 PT-1 双人标注暂停而未验收。不得从本次代码检查推断真实论文冲突识别质量。

## 跨论文比较矩阵最小数据契约（2026-11-30）

新增纯数据验证器 `validate_comparison_matrix`。矩阵要求每个论文/维度组合恰有一个单元格；状态限 `comparable` 或 `not_comparable`。可比单元格必须给值；不可比单元格必须给原因且值为空。每格必须带同一论文的 EvidenceSpan，含版本、SHA-256、正页码、chunk ID 与原文短引文。验证器保留每条 span 的立场标签，不推导共识或自动裁决冲突。

三篇人工编写合成来源的内存夹具覆盖同指标并列、指标定义不一致、支持与反对观点并存、缺来源拒绝、跨论文来源错配、缺不可比原因和矩阵缺格。`tests/test_s4.py`：**2 passed**。此处只验数据契约；不计算真实指标、不核实真实 span、不提供持久化比较表 UI，也不作生产质量声明。未读取真实 PDF、gold 或索引，未调用模型。

真实五题跨论文验收仍因 PT-1 双人标注暂停而未通过。该合成契约不能替代人工来源校验或语义仲裁。

## 换版、ACL 与答案评测导出复核（2026-11-30）

复核来源换版/删除后旧引用失效、MCP `search_papers` 与 resources/direct evidence、Web 引文定位及 owner-scoped 人工评测导出。合成回归先发现 Web 评测导出只用 `isinstance(page, int)`，把 JSON `true` 当页码 1，随后在读取阶段误报来源缺失 404。现在显式拒绝布尔页码，并返回无效证据引用 409。

定向命令 `tests/test_access_control.py tests/test_mcp_stdio_auth_boundary.py`：**25 passed**。覆盖全组 ACL、MCP stdio、换版/删除失效、答案导出来源/引文验证与人工审阅归属；全用临时合成来源和数据库，无私人 PDF/gold、模型或远端写入。

此修复只规范合成与应用输入错误分类，不代表部署身份/MCP host 验收通过。PT-1 标注仍暂停，PT-2/3 真实文献质量关口未通过。

## EvidenceSpan 哈希格式门禁（2026-11-30）

纯内存比较矩阵复核发现，EvidenceSpan 的 `sha256` 仅检查 64 字符长度；64 个非十六进制字符也会通过。先在既有矩阵夹具加 `g` 重复 64 次的负例，确认校验器未拒绝；现在要求完整匹配 64 位小写十六进制。只运行 `tests/test_s4.py::test_comparison_matrix_requires_sources_and_preserves_incompatible_conflicting_cells`：**1 passed**。未读、生成或测试 PDF/gold，未调用模型；该修复只验证哈希格式，不验证来源内容或比较语义。

## 比较矩阵 ID 类型检查顺序（2026-11-30）

继续纯内存检查发现，论文 ID/比较维度先放入 `set` 去重，再检查字符串类型；列表等不可哈希值导致 `TypeError`。现在先验证非空字符串，再检查重复项，非法值统一返回契约 `ValueError`。两种输入先各自失败复现；随后运行两项矩阵纯内存测试，共 **3 passed**。未读取、生成或测试 PDF/gold，未调用模型；真实比较质量仍未验收。

## 比较矩阵 cell 输入边界（2026-11-30）

继续纯内存审查发现，cell 容器、cell 行、paper ID 或 evidence ID 类型错误会分别触发迭代、属性或哈希异常。先用五种合成输入复现失败；现在验证容器、对象行、非空字符串 ID 和状态类型，并统一抛契约 `ValueError`。加上此前 ID 与完整矩阵回归，三组纯内存测试 **8 passed**。未读取、生成或测试 PDF/gold，未调用模型；不构成真实来源验收。

## 比较矩阵 ID 容器类型（2026-11-30）

完整纯内存矩阵显示，字符串本身会被当作字符序列处理；例如 `paper_ids="p"` 或 `dimensions="x"` 能错误通过。先用两种已填满矩阵负例复现，再要求两个容器都必须为列表。四组纯内存矩阵测试共 **10 passed**。未读取、生成或测试 PDF/gold，未调用模型；不代表真实比较验收。

## EvidenceSpan 立场标签校验（2026-11-30）

比较矩阵保留可选 `stance`，但先前未校验标签值，未知字符串会进入有效矩阵。合成负例先复现；现在若提供 stance，只接受现有标签枚举。纯内存矩阵与 ID 容器测试共 **3 passed**。未读取、生成或测试 PDF/gold，未调用模型；只校验标签结构，不推断论文立场正确性。

## MCP 请求形状失败关闭（2026-11-30）

纯内存调用发现，MCP 请求的 `params` 若为数组，`initialize` 会因调用 `.get()` 抛 `AttributeError`，而非返回协议错误。新增回归先复现崩溃；现在非对象请求返回 `-32600`，非对象参数返回 `-32602`，通知仍不产生响应。`tests/test_mcp_handle_validation.py`：**2 passed**。测试只传内存请求与未使用的占位数据库路径；未打开文件、PDF、gold 或索引，未调用模型。此项只验证请求形状处理，不替代部署认证验收；真实 PT-4/跨论文验收仍受 PT-1 双人标注暂停影响。

## MCP search 与 direct-resource 无身份拒绝（2026-11-30）

纯内存审查 `tools/call` search 与 `resources/read` direct-resource 两条入口。两者在触及数据库前都要求由服务端注入 `Principal`；请求体伪造 `user_id` 或 `principal` 不能代替它。现有代码已满足拒绝合同，无需改生产逻辑；新增同一参数化回归锁定两条路径的 `-32001` 响应。`tests/test_mcp_handle_validation.py`：**4 passed**。占位数据库未打开；未读文献、PDF、gold、索引语料或用户文件，未调用模型。此检查证明无可信身份时 fail-closed，不替代 collection owner 的持久化集成验收；PT-1 与真实论文验收仍暂停。

## 检索 JSONL 查询标识隐私（2026-11-30）

审计确认 `/api/search.jsonl` 只输出检索元数据，不输出正文、标题或路径；发现可选 `query_id` 原样回显任意调用方文本。现改为输出其 SHA-256，并补纯内存映射测试及路由回归，防止实现接线漏掉脱敏。`tests/test_pt4_jsonl_export_privacy.py` 与 `test_jsonl_search_export_hashes_caller_supplied_query_id`：各 **1 passed**。

本轮另跑 9 项既有合成集成回归：stdio MCP 注入身份与 A/B scope；MCP direct reads/resources collection ACL；collection search/direct read ACL；reconcile 更新/删除后的版本可见性；替换/删除后旧 citation 失效及增量重建；web/MCP 旧版本隐藏；search JSONL ACL、正文省略及旧 SHA 过滤。9 项全部通过。测试自动创建的数据留在新的 `.tmp/pt4-synthetic-1977f703990441a9a0c65139e55cd3d9/` 和 `.tmp/pt4-export-bc3e609b1bd84010ba0f30feef64bcf3/`，均未清理；不涉及用户文档或现有索引。本检查针对 retrieval-only JSONL；answer-eval JSONL 仍包含人工评审所需的问题、答案和已核验证据摘录。未读 PDF、gold 或索引内容，未调用模型。

## 离线 follow-up 与引用完整性（2026-12-01）

将短追问上下文拼接提为纯函数，保留原规则；引用完整性现在统一要求来源 ID、版本 ID、SHA-256、正整数页码、passage ID 与非空引文。Evidence slot 覆盖及生成 claim 接受都复用此门禁；缺任一字段的来源不能支撑 complete，也不能进入已接受 claim。`tests/test_pt2_qa_slots.py` 单测 **7 passed**；与 PT-3 partial coverage 合跑 **10 passed**。覆盖追问改写、完整/缺字段引用及无效槽位。只用内存合成对象，未读 PDF、gold 或索引，未调用模型。未有合格公开 bad-case，本阶段 bad-case 复测仍 blocked。

## 比较 EvidenceSpan 必须显式标注立场（2026-12-03）

按矩阵合同，比较表须保留每条来源证据的 `supports`、`contradicts`、`conditions`、`context`、`unclear` 或 `unclassified` 状态。新增纯内存负例后先复现缺陷：EvidenceSpan 完全没有 `stance` 字段仍能通过校验。现在要求字段存在且属于已知标签；`unclassified` 可表达尚未人工归类，不能静默丢失立场数据。

执行 `tests/test_s4.py -k comparison_matrix -q -p no:cacheprovider`：**10 passed，1 deselected**。测试只使用内存合成 span；未读 PDF、gold、公开开发 fixture 或人工标注数据，未调用模型。修复只保证矩阵保留显式立场字段，不代表真实五题跨论文语义验收；该关仍因 PT-1 双人标注未完成而 pending。
