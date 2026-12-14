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
