# PaperTrail 架构审计 · 2026-12-14

## G0
本地 master 57ac023、演示分支与 origin/master 缓存 a4217ae 均为开发基线 36354c8f50de41293ec78e729423f7b66bd455e2 的祖先。origin 为 github.com/Dahyunnist/PaperTrail，未联网。切分支前 git status 干净。保留开发分支的页复用、租户过滤和 PT15 修复。Windows CPython 3.12.14，requirements-dev.lock 固定开发依赖，requirements-rag.txt 仅约束可选语义依赖范围。

基线在仓库根目录 PowerShell 运行，44 passed，0 failed，0 skipped，42.42 s。仅临时合成和假响应。

```powershell
.\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider tests/test_incremental_acl_qa_e2e.py tests/test_parent_context_qa.py tests/test_page_content_migration.py tests/test_no_pdf_enterprise_e2e.py tests/test_pt3_reflect_strategy.py tests/test_pt3_citation_failure_paths.py tests/test_pt4_acl_retrieval_regressions.py tests/test_incremental_noop_index.py --basetemp "$env:TEMP\pt-upgrade-$([guid]::NewGuid())"
```

## 入口与职责
- papertrail/cli.py 的 index 接受 YAML roots、JSONL selection 和 SQLite --db。s1_index 解析、分块、版本替换和 FTS 同库事务；低文本页可选 --ocr-fallback，失败留 ocr_errors，派生文本不能当原文。页缓存需核文本、布局和解析版本。删除、失败回滚见 tests/test_page_content_migration.py。
- search/ask 默认 bm25。retrieval 分派本机 LSA vector、hybrid 和 semantic 的可选 BGE、RRF、重排。acl_sql 在截断前约束集合。qa.ask 负责追问、筛证、有限补检、原文校验、会话持久化。无 PAPERTRAIL_LLM_MODEL 时返回 verified_excerpts 或 abstained；生成模式可能把 bm25 扩为 bm25_expanded。local_llm 控制预算。
- web.py 的 /ask、/api/search 与 /api/answer-eval/<conversation_id>.jsonl 服务页面与导出，未授权请求拒绝，身份来自可信 provider。mcp_server 走只读 stdio，复用 access。configs 放配置，tests 放合同，scripts 为实验入口，evals、reports、docs/learning 保留历史分母。
- 审查范围内未确认可删的依赖或脚本。旧 FTS 与内容映射仍承担兼容及对照职责。旧评测器与新版样本/计费范围不同，不合并成绩。临时目录、历史报告和未跟踪数据不清理。

## 风险与本轮范围
|风险|证据与处置|
|---|---|
|安全 高|qa_conversations 只查 owner，跨租户同名用户需隔离；Web 列表、历史、导出、复核同步处理。|
|正确性 高|旧引用可能被当成当前推论。用换版追问验证新 SHA，分开评估引用和支持关系。|
|维护 中|qa.py 混合对话、验证、生成。抽取会话授权职责，保留 ask API。|
|迁移 中|旧记录没有租户，不猜租户；旧客户端保留无租户模式。|
|费用 高|PT15 首次试跑一请求后异常，依赖需先检查；本轮纯离线。|
|体验 中|短中文整句易被识别为追问。保留短问兼容，记录边界。|

## ADR 01 · 保留单条问答链路
选择在现有 QA 边界收敛会话存在性和身份检查。新增可空 tenant_id，旧行保留 NULL，调用者需显式传入匹配租户。规划前检查，写入用 BEGIN IMMEDIATE 再查，避免首次创建竞争。最近一轮按 SQLite 插入顺序选取。Web 列表、复核和导出应用相同身份条件。旧程序不认识租户列，回退前隔离新写入库，禁止旧程序对多租户库提供服务。历史摘录未逐次重新判定集合撤权，生产环境仍需补此策略。

保留 OCR、页复用、ACL 和有限 Reflect，不增加调度器。用规则词形匹配解决确定性丢失，替代放宽所有相似度或增大候选池。规则仅覆盖部分英语形式，字面接近仍可能误匹配。演示与轨迹见 demo.md 和 reports/upgrade-evaluation。未移动或删除实验脚本。CLI 默认配置由 tests/test_verified_turns.py 校验。
