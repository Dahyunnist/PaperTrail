# PT 确定性检索评测运行器

## 本阶段问题

原有 `papertrail.evaluate` 可计算召回与证据覆盖，但缺少一个将冻结数据清单、gold 校验、运行元信息和报告输出绑定的公开 CLI。现在新增 `papertrail.evaluate_run`；它复用既有检索评测器，不引入第二套评分逻辑。

## 数据流

```text
source manifest + gold JSONL
        │  SHA-256、题数、gold schema 校验
        ▼
compare_modes(SQLite index, fixed k, named modes)
        │
        ├── evaluation：召回、MRR、nDCG、证据命中、逐题失败分类
        └── runtime：生成时间、Python/平台、耗时与按模式延迟
                    │
                    ▼
               JSON report
```

## 关键设计与取舍

- `--manifest` 必须声明数据来源类型、gold 路径和 SHA-256；gold 路径、字节哈希和可选 `question_count` 都与输入文件校验。题数始终来自通过 `load_gold` 的实际总题数，包含拒答题。
- `--minimum-questions` 默认 1，便于小型冻结诊断集；正式集应传项目要求的门槛。低门槛不代表样本足以支持泛化结论。
- 检索模式和 `k` 固定为命令参数。gold 指标与逐题 trace 放在 `evaluation`；壁钟耗时、执行时间、Python 和平台放在 `runtime`，避免把机器噪声混入检索质量指标。
- 报告只写数据集标签、哈希和聚合/逐题检索结果，不复制 source manifest 路径或文献全文。现阶段 source manifest 必须是公开、安全可提交的冻结清单。
- 入口不调用生成模型。它测检索，不测回答忠实度或端到端问答质量。
- 新报告附带 `run_manifest`，对齐四项目运行规范：绑定 Git、数据集/gold、split、评分器、运行/trace ID、预算、时间与状态。无模型评测使用 `model_id=none` 和零成本；不适用的 prompt/tool/runtime 哈希与 token 预算写 `null`。来源清单未声明 gold 来源时写 `unspecified`，不推断为人工或独立标注。
- 额外记录 source manifest/gold SHA、来源类型、检索模式、`k`、总题数和报告指纹。manifest 在报告写盘前校验；无效身份、哈希、时间或模型边界都会拒绝输出。
- 人工 CSV 先由 PT1 importer 校验并转换成带来源指针的 JSONL，确定性 runner 再消费 JSONL。合成端到端测试验证了 CSV 转换、PDF 引文检查、索引检索与报告生成；它不代表真实人工标注集已经完成。

## 失败路径

1. gold 被改动或清单哈希错误：在创建报告前失败，不留下看似有效的结果。
2. 清单题数与 gold 实际题数不同，或 gold schema 不合法：拒绝评测，避免运行结果与冻结集口径错位。
3. 数据库缺表、目标文档不在索引中或检索模式缺依赖：底层 evaluator 抛出错误；必须记录失败并修复环境，不能伪造零分报告。

## 复现命令

```powershell
.\.venv\Scripts\python.exe -m papertrail.evaluate_run `
  --db .local\papertrail.sqlite3 `
  --gold evals\pt17-heldout-gold-20261023.jsonl `
  --manifest evals\pt17-heldout-source-manifest-20261023.json `
  --report .local\pt17-retrieval-report.json `
  --k 5 --minimum-questions 5 --modes bm25 hybrid
```

公开 PT17 仅 BM25 复现：

```powershell
.\.venv\Scripts\python.exe scripts\evaluate_pt17_public_bm25.py
```

该脚本只读校验已登记的 3 篇 CC BY 4.0 fixture PDF 与冻结 gold 哈希，在 `.tmp` 建索引，将聚合报告写入 `reports/pt17-public-bm25-20261113.json`；不读取私人目录、不调用模型。5 题中 4 题可答、1 题不可答。BM25 `page_recall@5=0.75`（3/4）、`gold_page_recall@5=0.571`（4/7）、`document_recall@5=1.00`（4/4）、`complete_evidence@5=0.50`（2/4）、`nDCG@5=0.616`。不可回答题仍有非空召回。来源清单没有声明 gold 产出者，因此 manifest 标为 `unspecified`；该 5 题只能作为小样本检索诊断，不能作为生成问答或私人文献语料成绩。

本轮定向 pytest 为 **25 passed**（CSV importer、运行入口、检索 evaluator 与 manifest 校验）；`git diff --check` 通过。pytest 使用临时合成 PDF fixture；单独的 PT17 评测使用仓库中已登记的 3 篇公开 CC BY 4.0 PDF。两者都没有读取 E 盘毕设论文或调用模型。PT17 的小样本只描述这 5 道冻结题，不外推为私人语料或生成问答成绩。本轮全量 pytest 为 173 passed、1 failed；失败项需要在 `127.0.0.1` 绑定 HTTP mock，测试宿主以 Windows `WinError 10013` 拒绝该 socket，属于宿主限制，未通过项不计入通过；该环境限制不是应用断言通过。

## 用户亲手实验（10–20 分钟）

1. 先用 PT1 流程从临时合成 PDF 建索引；不要把 `.local` 索引提交 Git。
2. 复制合成 gold 和 manifest 到临时目录，运行上述 CLI，并检查 `provenance`、`evaluation`、`runtime` 三段。
3. 改动 gold 一个字节后重跑，确认 CLI 因 SHA 不匹配而在写报告前退出。
4. 把 manifest 的 `question_count` 改为错误值，确认入口拒绝运行；恢复临时文件后再试 BM25 与 hybrid。

## 面试追问

1. **为什么把延迟从指标里拆开？** 延迟受机器、缓存和负载影响；质量比较需固定检索模式与语料，运行环境另行记录，避免把测量噪声解释为相关性提升。
2. **哈希能证明 gold 正确吗？** 不能。哈希只证明评测读取的是冻结字节；问题和证据的正确性仍需人工标注和原文核验。
3. **小合成集能支持什么结论？** 只能回归已知边界、验证入口和诊断检索行为；不能证明真实论文覆盖或泛化能力。

## 结果与未完成项

- 新增 manifest 绑定的确定性 CLI 与合成 fixture 测试；核心评测逻辑复用 `compare_modes`。
- 真实来源的 gold 仍需人工标注、双人复核和冻结；本阶段没有读取私人 PDF、调用模型或声称完成真实文献评测。

## 共享运行清单兼容视图

`papertrail.shared_manifest.to_shared_manifest` 将现有 PT run manifest 投影到共享字段名，不改写历史报告，也不构成新的评测证据。缺失或不适用字段保留 `null`；`runtime_digest` 仅在有合法 lock SHA 时由实际 runtime 对象计算。转换拒绝路径、prompt、全文、token/API key 等敏感字段。测试：`tests/test_shared_manifest.py`。

## Manifest 与 trace 隐私递归复核（2026-11-30）

对照 §8.1–8.3 字段投影、事件白名单、失败记录和隐私边界。共享 manifest v1/v2 已覆盖代码/数据 SHA、split、模型、prompt/tool/runtime、预算、评分器、gold source、费用、run/trace/span ID、时间、状态和字段状态；未观测与不适用值保留显式状态。Trace 用统一标识和事件名，白名单过滤属性；评测失败只记录阶段和异常类型，不写错误正文。尚未具备完整 OTel 父子 span 图，也不代表所有事件均有真实触发记录。

复核发现隐私扫描递归遍历对象字段但跳过 list 元素，可能漏掉数组中的嵌套路径或密钥字段。现在递归检查列表；合成回归验证 manifest 中嵌套 `api_key` 和 trace 中数组路径均被拒绝。`tests/test_run_manifest.py tests/test_shared_manifest.py tests/test_evaluate_run.py`：**36 passed**。未读取 PDF、gold 或索引，未调用模型。

边界：字段覆盖是 PaperTrail 单仓投影与校验，不是四仓公共框架；`evaluation.failed` 不保存敏感错误文本。PT-1 人工标注暂停，真实评测及真实运行事件覆盖仍未由本轮证明。


## Trace coverage 盘点

| 事件 | 实现 | 回归覆盖 | 本阶段实跑 |
|---|---|---|---|
| timeout | 本机/兼容 API 请求异常时发 `timeout` | `tests/test_local_llm.py::test_timeout_and_budget_guards_emit_trace_without_network` | 仅合成 transport timeout |
| retry | QA claim 生成、映射修复、schema 修复重试时发 `retry` | `tests/test_s3.py::test_empty_generation_gets_one_cited_retry` 及 P13 结构修复回归 | 仅 stubbed QA 响应 |
| budget_exceeded | 模型调用、成本、prompt 上限拒绝前发事件 | 同上 local_llm 测试 | 仅合成预算拒绝 |
| unsafe_action_blocked | not_applicable：当前没有可执行外部动作的 agent tool | 不适用；MCP 是检索/证据只读工具 | 不伪造事件 |
| cancel | not_applicable：当前没有任务取消接口 | 不适用；queued/running job 无 cancel 转换 | 不伪造事件 |
| checkpoint_resume | index job 从 running 恢复 queued 时发事件 | `tests/test_jobs.py::test_recover_jobs_emits_only_for_running_to_queued_transition` | 仅临时 SQLite 恢复 fixture |

检索、引用校验与人工比较审批分别由检索、QA、compare 路径发 `retrieval.completed`、`citation.validated`、`human.reviewed`；相关合成路径测试校验 JSONL 内容和共享 event schema。Trace 落盘仍须显式设置 `PAPERTRAIL_TRACE_JSONL`。本轮重跑相关组：13 passed；没有模型调用。

以上只证明代码路径可被合成夹具触发，不代表真实用户运行覆盖率。若未来新增取消或可执行危险动作，必须在实际状态转换/拒绝分支加入事件和回归；当前不填造事件。

