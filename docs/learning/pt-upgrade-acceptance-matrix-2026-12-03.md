# PaperTrail 升级验收矩阵（2026-12-03）

首轮矩阵审计只读阶段记录、README、脱敏 JSON 和合成回归说明；后续单人核验只读取登记为 CC BY 4.0 的 15 题公开开发 gold 和 12 份公开 PDF，用于本地页码/短引校验与检索评分。未读取私人 PDF/gold；未调用真实模型。`not_measured` 表示没有可复算的真实模型证据，不以模拟值补齐。

## 四臂是否同题

| 证据集 | 固定题集 | 实跑臂 | 是否满足方案四臂 | 边界 |
|---|---|---|---|---|
| PT-3 synthetic contract | 同一 3 题；manifest SHA `1b8c878cc8353f1a57b64d2a736348029862572985395f213ef5dd191afe9cad` | BM25、TF-IDF+BM25/RRF、确定性词项 rerank、fake Reflect | 否。四臂都跑同题，但 rerank/Reflect 是 fake/deterministic；不是方案要求的真实模型臂与完整 QA 消融 | 2 道可答合同题、1 道不可答题；不外推 |
| PT7/PT8/PT10/PT11 public dev | 同一 16 题、20 个页槽及 20 个短语槽 | BM25、BGE、BM25+BGE/RRF | 否。仅三种检索臂 | 已见开发集；无生成、拒答或模型 rerank |
| PT5–PT14 public dev | 同一 50 题；45 道可答、5 道不可答；召回仅按 45 道可答题/59 个证据槽计 | BM25、BGE、BM25+BGE/RRF | 否。仅三种检索臂 | 含已揭盲题；不测拒答 |
| 单人公开开发子集 | 同一 15 题；13 道可答、2 道预期拒答；16 个证据槽 | BM25、BGE、BM25+BGE/RRF | 否。只实跑三种检索臂 | 一名 Agent 核对 12 份 PDF 的哈希、页码和短引；不重新裁决答案语义；已见开发题 |

结论：同一数据集的配对比较已在上述各自范围内固定；但没有一份真实/公开题集完成计划要求的完整四臂比较。只有 3 题 synthetic contract 报告有四臂结构，且臂定义与真实模型计划不同。新增 15 题单人来源核验和本机三臂检索，不构成双人独立标注或端到端四臂验收。

## 四项指标证据

| 数据集 / 臂 | Recall@5/10 | 可答端到端准确率 | 拒答准确率 | Token / 延迟 |
|---|---|---|---|---|
| PT-3 synthetic 四臂 | 有；报告值 BM25 0.5/0.5、hybrid 1.0/1.0、确定性 rerank 0.5/0.5、fake Reflect 1.0/1.0 | `null`；答案准确率未评 | 仅 1 道不可答合同题，四臂均 1/1；不是质量估计 | Token `not_measured`；报告均值延迟为单次本机观测，hybrid 含向量初始化，不作性能结论 |
| 16 题 public dev 三臂 | 页 Recall 和短语 chunk Recall 均有 @5/10，按报告原值 | `not_measured` | 全为可答题，不适用 | Token `not_measured`；报告有均值/P95 检索延迟，不含建索引及模型启动 |
| 50 题 public dev 三臂 | 页 Recall 和短语 chunk Recall 均有 @5/10，按报告原值 | `not_measured` | 五道不可答题未参与拒答评估，故 `not_measured` | Token `not_measured`；报告有均值/P95 检索延迟，不含端到端模型调用 |

公开检索报告具体数值见 README 与各自机器报告：16 题报告为 `evals/pt7-pt8-pt10-pt11-bge-ablation-20261202.json`；50 题报告为 `evals/pt5-pt14-public-50-bge-ablation-20261202.json`。这些是检索指标，不是回答或拒答指标。三题 synthetic 数值见 `evals/pt-synthetic-four-arm-2026-12-03.json`。

## 两条坏例闭环

| 坏例 | 初始失败证据 | 改动与复测 | 验收状态 |
|---|---|---|---|
| P14-01 可答题误拒答 | 先修同源引文上限后，首次 live 测试仍发现 dense rerank 将同页不同 chunk 压成一条；Rerank/Reflect 只见 1/3 必需引文并误拒 | dense rerank 改按 chunk 去重；定向检索测试 6 项通过，模型关闭四臂均找回 3/3；修复后 Rerank/Reflect live 同题均回答且 claim 支持通过，Reflect coverage 为 sufficient | **拒答回归修复通过**；两个 live 臂仍为 partial / model-reported incomplete；答案算术正确性未独立评分，不能声称端到端准确率已验收 |
| P14-07 漏一条预期引文 | 原问题 top-5/top-10 均为 2/3；人工改写曾诊断为 3/3 | 加入不依赖题号/gold 的计数/中位数通用扩展；12 题同题检索复核将 P14-07 top-5 提升到 3/3，全集 Recall@5 从 84.21% 到 89.47%，完整证据题从 6/9 到 7/9 | **检索层闭环**；回答正确性和拒答质量未复测 |
| synthetic 引用故障合同（补充证据） | 注入错页和伪造短引文，两者均被 SHA/page/quote verifier 拒绝 | 更正来源记录后通过；篡改 SHA 仍拒绝。测试：`test_synthetic_badcase_wrong_page_and_fabricated_quote_recover_after_correction` | 两条合成验证器边界通过；不是 P14 答案坏例，也未证明检索/生成策略修复 |

2026-12-03 后续增加通用计数/中位数词汇扩展，并在冻结 12 题上复核：P14-07 top-5 从 2/3 到 3/3；扩展 BM25 全集 Recall@5 从 84.21% 到 89.47%，完整证据题从 6/9 到 7/9。该结果关闭 P14-07 的检索覆盖缺口，但未重跑生成回答。P14-01 先修同源引文上限；真实四臂复测随后定位 dense rerank 同页 chunk 去重过度。修复后四臂离线证据均为 3/3；Rerank/Reflect live 同题不再拒答，但回答仍为 partial 且未独立评分语义/算术正确性。没有新增或改写 gold。详见[P14-01 证据路径与 live 复测](p14-01-evidence-path-repair-2026-12-03.md)。

## 后续门槛

- 真实四臂：同一冻结题集接入 vector、BM25+BGE/RRF、真实 rerank、验证/拒答流程；当前真实 rerank 与生成/Reflect 未运行。
- 端到端指标：在有许可、冻结标注的同一数据集上报告可答准确率、拒答准确率、真实 token 与延迟；当前这些项目 `not_measured`。
- 两条 P14 坏例：P14-01/P14-07 的证据选择改动已同题复测通过；剩余验收是用真实生成复测答案、claim 审核和引用，不把无模型证据覆盖当作端到端准确率。
- PT-1 全集双人标注门槛未满足。用户取消等待第二标注者后，本轮只完成 15 题单人 Agent 来源/页码/短引核验，没有重新裁决答案语义，也没有修改 gold。
