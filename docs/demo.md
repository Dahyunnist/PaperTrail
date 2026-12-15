# PaperTrail 可复现实验

仓库根目录，Windows PowerShell。新环境安装需要已批准的软件源或本机 wheel，本轮复用已有 .venv。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.lock
.\.venv\Scripts\python.exe -B -m scripts.demo_verified_turns
.\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider tests/test_pt15_request_cap.py tests/test_verified_turns.py tests/test_s1.py tests/test_s3.py tests/test_s5_web.py tests/test_pt2_qa_slots.py tests/test_incremental_acl_qa_e2e.py tests/test_parent_context_qa.py tests/test_page_content_migration.py tests/test_no_pdf_enterprise_e2e.py tests/test_pt3_reflect_strategy.py tests/test_pt3_citation_failure_paths.py tests/test_pt4_acl_retrieval_regressions.py tests/test_incremental_noop_index.py --basetemp ".tmp\u-$([guid]::NewGuid())"
```

演示在新临时目录构造一个两版单页样本。publish 用 SHA、YAML 和 JSONL 调用 index_selection(reconcile=True)，再调用 ask(generate=False)。第二轮应返回 verified_excerpts 并通过旧 SHA 失效检查。阴性对照 refused=true。测试中的跨租户访问应返回 404。失败恢复可单跑以下注入，检查事务回滚后旧索引仍可用、重试换版成功。

```powershell
.\.venv\Scripts\python.exe -B -m pytest -q tests/test_s1.py::test_reconcile_write_failure_rolls_back_entire_batch_then_retry_succeeds
```

## 获批后的公开模型演示（pending）

以下命令只供获批公开环境。runner 会加载本地配置与公开评分材料。本轮未运行。需当前公开来源许可、可用的 PyMuPDF、BGE 缓存及 requirements-rag.txt、有效账本和实时余额。仅问题、必要公开片段及模型中间判断可供复核，答案标签仅本地。先核当前价格和计划摘要。历史配置 deepseek-flash，15 题四臂共享 100 次上限，禁重试，每次最多 2400 输入字符（保守 9600 token）和 800 输出 token，历史峰值估算 $0.6048。额度不足、来源变化、未知费用或依赖缺失即停。100 次不保证完成全部 60 个题臂。仅在确认新计划后执行最后一行。

```powershell
$runner = 'scripts/evaluate_pt15_public_four_arm_once.py'
$out = "reports/pt15-$([guid]::NewGuid()).json"
.\.venv\Scripts\python.exe $runner --plan-only --max-provider-requests 100 --disable-retries --output $out
.\.venv\Scripts\python.exe $runner --preflight-only --max-provider-requests 100 --disable-retries --output $out
.\.venv\Scripts\python.exe $runner --execute --max-provider-requests 100 --disable-retries --output $out
```
