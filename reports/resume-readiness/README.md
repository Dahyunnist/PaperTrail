# PaperTrail 投递前验收 · 2026-12-15

基线 38e841f，readiness/20261215。初始仅两个 P14 JSONL 换行差异，保留未提交。复用 Windows Python 虚拟环境，pytest 8.4.2、Flask 3.1.3、PyMuPDF 1.28.2、torch 2.15.0、sentence-transformers 5.7.0。未用容器。PT7 来源见 [CC BY 4.0 清单](../../evals/pt7-public-source-manifest-20261023.json)。三篇已揭盲论文，单 Agent 开发诊断，无独立保留集或人工评审。

## P0 运行与复现

复用已安装环境和已有 BGE 缓存。仓库根目录 PowerShell，先激活环境。新工作区不覆盖旧文件。

~~~powershell
$env:HF_HUB_OFFLINE = "1"
$run = "dev_" + [guid]::NewGuid().ToString("N")
foreach ($step in "prepare","predict","score") {
  python -B -m scripts.readiness_public $step --run $run
  if ($LASTEXITCODE) { throw $step }
}
Get-Content ".tmp/$run/retrieval.json"
python -B -m pytest -q -p no:cacheprovider --tb=short tests/test_pt15_request_cap.py tests/test_verified_turns.py tests/test_s1.py tests/test_s3.py tests/test_s5_web.py tests/test_pt2_qa_slots.py tests/test_incremental_acl_qa_e2e.py tests/test_parent_context_qa.py tests/test_page_content_migration.py tests/test_no_pdf_enterprise_e2e.py tests/test_pt3_reflect_strategy.py tests/test_pt3_citation_failure_paths.py tests/test_pt4_acl_retrieval_regressions.py tests/test_incremental_noop_index.py tests/test_readiness.py tests/test_reward.py --basetemp ".tmp/t-$([guid]::NewGuid())"
~~~

prepare 按 LF 校验清单和原始标签，PDF 按字节校验。清单 LF SHA-256 为 17a360878f723b4260f817c34c446a45dcf9b2b499519cc6c5c7f5d4b5cae819。首轮报告保留 Windows 原始清单哈希。原 6 题加 4 道已知答案的日期、跨页、跨论文、年份差开发题。预测只读问题与索引，评分单独读取标签。9 可答、1 拒答，14 个槽均有匹配块。页匹配要求版本 SHA 与物理页，块还须包含规范化短引。MRR@10 按可答题首个目标倒数排名计，未命中计零。全覆盖要求一题所有槽均命中。

[检索逐槽排名](retrieval.json)。各臂同库同题取前十，延迟含全部 10 题，P95 取最近秩。BGE 首次加载计入，顺序执行有热缓存偏差。

|方法|页 Recall@5/10|块 Recall@5/10|页/块 MRR|全页@5/10（题）|全块@5/10（题）|P50/P95 ms|
|---|---|---|---|---|---|---|
|BM25|50.0/64.3%|14.3/21.4%|.407/.152|4/5|1/2|38.31/133.14|
|BGE|57.1/71.4%|21.4/35.7%|.445/.215|4/5|2/3|33.54/23338.86|
|混合|57.1/78.6%|35.7/50.0%|.521/.246|4/6|3/5|36.45/46.68|
|混合加密集重排|71.4/71.4%|28.6/35.7%|.563/.316|5/5|2/3|52.88/59.78|

重排的页召回@5 提高，但必要片段召回下降。默认 BM25 保持不变。既往 PT15 跨版本汇总 60 格中 32 complete、22 partial、5 incomplete、1 budget_blocked。旧尾批有一行召回 31 页、筛选 7 页、证据 5 页、审查 0 条且 synthesis_error_present 为真。仅能定位到生成或审查，缺原始轨迹，不能推断具体原因。

## P1 首轮 · partial

[逐格脱敏报告](paired.json) 绑定本次工作区的输入与脚本哈希。产品版本 7980960。scripts/readiness_once.py 仅用于已授权冻结批次，绑定特定索引字节，拒绝重复执行。温度 0，DeepSeek deepseek-flash。PT7 原 6 题，5 可答、1 应拒。各臂相同权限、limit=5、每格最多 4 请求，禁重试。比较 BGE、混合、本地密集重排、重排加有限补检。无 LLM 重排。每次按最多 9600 输入和 800 输出 token 预留，96 次上限 $0.580608，折合 ¥4.35456。运行前检查项目累计上限 $1.50、剩余额、实时余额及模型列表。仅出站公开问题、必要摘录和任务中间判断。原始回答留本地。

|臂|生成完成|拒答|预算阻断|请求|合计 ms|费用上界 USD|
|---|---:|---:|---:|---:|---:|---:|
|BGE|2|2|2|18|28450|0.00677430|
|混合|3|1|2|19|31772|0.00681900|
|密集重排|3|1|2|19|29777|0.00710280|
|再加补检|3|1|2|23|37001|0.00831684|

合计 24 格，success 11、abstain 5、budget_blocked 8、partial/error/not_run 各 0。PT7-04/05 全部触顶，未补跑。79 次实际请求，41811 输入、4159 输出 token，按峰值单价估算增量 $0.02901294，约 ¥0.218，非账单。每臂均覆盖 5 道可答中的 2 道全部目标页。唯一拒答题四臂都拒答，BGE 还误拒 PT7-01。补检多耗 4 请求，相对密集重排未增加全页覆盖。

scripts/readiness_score.py 的 checks 只检查实际 claim 字面包含、数值与单位、引用版本页码和拒答。分母保留所有失败格，未完成的正确拒答判断为空。11 条已生成答案均未逐字包含完整参考答案，改写也会失配。无独立人工蕴含复核，答案准确率留空。初版评分器哈希 7b322faa078517f92312f7bb7073ed281d5ea59c047be847326ad623b9ca05e5。导出修正仅分开预检与实际请求、汇总花费和状态，24 条逐格记录对比一致。标签、逐字输出和账本均不随报告发布。

## 修后验证 · 仅离线

- 初始 smoke 缺临时父目录，创建后 verified_turns 3 通过。撤权后历史标题和追问仍暴露，修复后相关 78 通过。
- tests/test_s5_web.py 的 test_public_workbench_verified_followup_and_revocation 使用真实公开论文、Flask 本地开发身份、后台入库、页码摘录、追问、拒答和移除本次测试上传副本。首次仅因 where 误匹配，收紧非生成词项后 79 通过。生产认证不在范围内。
- 5 个拒答格均误标覆盖完整。PT7-01 的 BGE 臂已检出 8 页、选中 2 页、核验 3 页、审查 0 条。空生成的覆盖默认值误导诊断。另有提示压缩删掉引用 ID 后仍允许引用的风险。两条回归先失败，再修复空结果覆盖标识、可用 ID 范围与审查压缩。保留原报告，不据此称误拒答已解决。

- 修复后 83 项通过。扩展套件首次 138 通过、1 失败。干净工作区没有账本，旧 CLI 抢先报账本缺失，遮蔽缺失的续跑参数。先校验参数组合，执行前仍强制检查账本。以上 16 文件最终 139 通过、0 失败、0 跳过。全新工作区复跑 40 个检索格，题目和标签哈希、逐槽页与块排名全部一致。P0 done，P1 partial。未验证未见论文、真实生产身份、人工答案正确率或修后付费收益。
