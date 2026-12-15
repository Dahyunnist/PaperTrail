# PaperTrail 简历证据

|候选表述|源码与提交|可核实范围|
|---|---|---|
|历史问答读取时重新核验来源版本与集合权限|papertrail/qa.py、web.py、reward.py，39edb3e|相关 8 文件 78 项回归，包括同租户撤权、跨租户访问与换版，未接生产身份系统|
|Web 上传公开论文并验证可追溯摘录、追问、拒答及撤权|tests/test_s5_web.py、papertrail/qa.py，7980960|一篇真实公开论文，测试客户端，非生成模式|
|按证据槽对照四种本地检索方法|scripts/readiness_public.py，7980960、de6500d|[10 道开发题](../reports/resume-readiness/retrieval.json)，3 篇论文，9 可答、14 个槽，复跑逐槽一致|
|执行有预算上限的配对生成实验，分离本地评分和模型输入|scripts/readiness_once.py、readiness_score.py，de6500d|[6 题 24 格](../reports/resume-readiness/paired.json)，79 请求，8 格预算阻断，未完成人工答案核验|
|限制生成与审查引用范围，纠正拒答覆盖标记|papertrail/qa.py、tests/test_s3.py、tests/test_readiness.py，29f8165、de6500d|5 个真实拒答格出现错误覆盖诊断。修后仅做离线断言，未复跑付费实验|

上述为已实现和已测试的开发范围。未验证独立论文集泛化、人工语义准确率、真实用户使用收益、线上延迟与生产认证。后续计划为独立出题和人工核验，复杂问题需另行评估预算。不要将 Agent 运行记录陈述成个人使用经历。
