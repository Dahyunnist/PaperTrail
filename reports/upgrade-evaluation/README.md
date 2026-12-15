# 2026-12-14 离线验收

|任务|状态|证据 / 命令|实际结果|边界|
|---|---|---|---|---|
|G0|done|88ae869，[审计](../../docs/architecture-audit.md) 基线命令|44 passed|开发分支 36354c8，未拉取远端|
|权限|done|f7ce481，tests/test_s3.py、test_s5_web.py|同名用户跨租户追问修前 DID NOT RAISE，修后两项通过|依赖可信身份，历史集合撤权见 ADR|
|OCR、页复用、更新删除、前置 ACL、补检|done|[演示和测试命令](../../docs/demo.md)，s1_index、qa、acl_sql|最终 14 文件 130 passed，0 failed/跳过|合成、mock；OCR 测不可用回退，未测真识别质量|
|换版追问|done|a48b4bb，python -m scripts.demo_verified_turns|两轮命中及新旧引用验证见下|非独立开发样本|
|语义支持|partial|scripts/demo_verified_turns.py 的 run|只核原句事实|自由推论和人工独立评审未测|
|付费四臂|blocked|docs/demo.md|本轮 0 次，$0|本轮不允许付费|

baseline.json 为 f7ce481 上运行同一演示的原始摘要。after.json 名称容易误解，首次编辑因 GBK 解码失败，此文件为旧版重复运行，已核与 baseline 完全相同。verified.json 才是修后结果，提交后再跑逐字段一致。manifest.json 固定评分代码、配置、锁文件和轨迹。复现旧行为可在独立副本检出 f7ce481，使用 a48b4bb 的 scripts/demo_verified_turns.py。Windows 文件哈希按工作树字节计算。

一篇合成文档两版，查询真实 QA 候选前五条，目标是当前 SHA 的物理页 1。两轮 rank 均为 1，页 Recall@5 和 MRR@5 均 1.0，单页任务无排序区分力。首条摘录 SHA/页/引文通过并包含源数据指定的数值从 1/2 到 2/2；无摘录按失败计。第二轮旧摘要失效，第一轮无旧版不计。另一个新会话无证据拒答 1/1，修前修后相同。未计生成准确率，无盲测、无真实模型增益结论。

扩展套件首轮 106 passed / 3 failed，Web 上传两项和显式索引一项在 Windows 长临时路径报错。改用唯一短路径并加入 Web 隔离测试后 110 passed，再加换版两项后 112 passed。加入 README 合同后首次收集因 GBK 编码失败，转 UTF-8 后最终 130 passed。各次分母不同，不相加。旧 fitz 导入仍有弃用警告。

## 2026-12-15 真实付费续跑（partial）

在 7b73f38 上按用户授权续接 12 月 11 日 public-four-arm-resume-local-answers，未拼接另一份 vector-hybrid-answer-capture。公开已揭盲 PT7/8/10/11 共 12 篇 CC BY 4.0，15 题中 13 可答、2 预期拒答。只向 deepseek-flash 提交问题、必要公开片段与生成的中间判断。标准答案与答案工件仅本机。四臂分别为 LSA vector、BM25+BGE+RRF、增加 dense 重排、再开启有限 Reflect。Rerank 不是 LLM 重排。不同批次与代码版本，不能据此作同版本因果对照。

计划、来源和报告摘要见 pt15-summary-20261215.json。预检 UTC 02:01:26，余额 $6.02533333，模型可用。禁重试，上限 64 请求，每次 2400 字符和 800 输出 token，预留 $0.387072，按 7.5 计 ¥2.90304。只补 4 个从未尝试的 Reflect 行，新增 17 请求均 settled，9429 输入和 739 输出 token，按仓库峰值估算 $0.00575514（约 ¥0.0432），非供应商账单。项目累计 $0.86643354 / $1.50。本次 3 完成、1 不完整。失败项检索 31 页，筛选 7 页，核验证据 5 页，生成或审查报错，0 条进入审查，不计有效拒答。未重试。

|臂|完成/部分/不完整/预算阻断|模型报告完整可答/已完成可答|目标页命中/已完成可答|预期拒答正确|
|---|---|---|---|---|
|vector|3/11/1/0|0/1|0/1|2/2|
|混合|6/7/2/0|1/4|1/4|2/2|
|重排|12/2/1/0|8/10|8/10|2/2|
|Reflect|11/2/1/1|7/9|7/9|2/2|

累计 217 请求，60 行中 32 completed，22 partial，5 incomplete，1 历史 budget_blocked（先前已发两请求，未重放）。总状态沿用 budget_blocked，本批未触顶。目标页命中只需一页；模型自报完整不代表独立语义正确。2 个拒答题在各臂重复，不能当作 8 道独立题。原始报告留本机。仓库根目录运行 `python -m scripts.score_pt15_tail` 验证历史前缀、题序与用量，需要本机两份脱敏报告。禁止把此命令替换为重新付费运行。
