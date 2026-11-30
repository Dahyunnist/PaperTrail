# PT-2/PT-3 与 Manifest/Trace 差距表（2026-11-30）

本表只核对已提交的阶段文档、代码与合成测试记录；不读取 PDF、gold、索引、账单或密钥，不调用模型。当前本地 `HEAD` 为 `2a4cb0ef685dec853b807d198caadb2753f79a7c`，包含 PT-4 矩阵数据契约提交 `31f27fe`。工作树仅保留既有未跟踪目录 `.tmp/`、`.codex-test-tmp/`。

| 关口 | 已有可核验证据 | 尚缺 / 限制 | 状态 |
|---|---|---|---|
| PT-1 双人标注 | 40 题任务模板与导入校验路径；合成拒绝测试 | 双人独立标注与仲裁仍为 0/40；正式 gold 未生成 | 按用户要求暂停 |
| PT-2 确定性检索 | 3 个合成 query、3 份临时 PDF；BM25、字符向量、RRF 共 9 组；9/9 合成证据完整；冻结 runner 重跑一致 | 独立真实论文的最小完整证据覆盖与真实检索质量依赖 PT-1 gold | 合成通过；真实质量未验收 |
| PT-3 引文/拒答边界 | 2026-11-30 运行引用失败、QA 证据平衡、QA evaluator 测试：12 passed；覆盖错来源/页/span、过期 SHA、无证据拒答及评测计分边界 | 真实 20 题逐 claim 的支持/矛盾/不足语义判断、正确拒答率与错误作答率待人工标注 | 合成通过；真实质量未验收 |
| Manifest 字段投影 | v1/v2 覆盖提交、数据 SHA、split、模型、prompt/tool/runtime、预算、评分器、gold 来源、费用、run/trace/span ID、时间、状态和 field status；不适用/未知值保留显式状态 | 单仓投影与校验，不是四仓公共框架；历史自定义 runner 无统一关联 | 字段契约覆盖；历史运行不完整 |
| Trace 事件与失败 | 统一 run/trace/span ID；事件白名单含检索、重排、生成、引用、访问、人工审阅、评测失败、usage、timeout、retry、budget、resume、tool selected/executed；失败仅存 stage 和 error type | 非完整 OTel 父子 span 图；cancel、unsafe_action_blocked 无统一事件；静态样例不证明运行中实际触发覆盖；历史模型报告不回填 | schema/合成覆盖；真实触发覆盖未验收 |
| Trace 隐私 | `2a4cb0e` 修复数组嵌套字段漏扫；`tests/test_run_manifest.py tests/test_shared_manifest.py tests/test_evaluate_run.py` 36 passed | 不能据校验器测试推断所有自定义遥测写入点均接入该校验器 | 回归通过；接入范围有限 |

## 推送状态

PT-4 与隐私修复保留在本地提交中。此前 `git fetch origin master` 因 SSH 权限失败，无法确认远端头；本次未重试推送。认证恢复后需先 fetch 并确认快进关系，再推送。

## 保护边界

本轮没有读取私人 PDF、全文、gold、索引、账单或密钥，没有调用模型，也未更改 `.tmp/` 或 `.codex-test-tmp/`。所有质量门槛状态均按已有合成与阶段记录区分，不把合成通过写成真实质量通过。
