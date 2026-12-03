# 单人公开开发集核验与离线检索（2026-12-03）

## 范围

按用户授权，由一名 Agent 对冻结公开开发题做来源核验。选 PT7 全部 6 题、PT8 全部 4 题、PT10 全部 4 题、PT11-01，共 15 题：13 道有答案证据，2 道预期拒答。题集含已见开发题，不是盲测。

四组来源 manifest 均登记 CC BY 4.0，状态为 development；manifest、gold 与 PDF SHA 均按登记值核对。12 份来源 PDF 哈希匹配。15 题的拒答标记与证据槽数量一致；16 条证据短引均在所登记 PDF 页找到，页码有效，失败 0。核验范围是来源、页码、引文精确匹配和答案字段结构；**未重新裁决答案的语义正确性**。Gold 内容只由本机评测进程读取，不写入报告；报告保存题集 ID 哈希和本地 gold 指纹。

## 可复现命令

索引目录必须是新的 `.tmp/` 子目录；命令拒绝复用已有索引目录。下列历史目录保留，重跑时换新目录，报告也必须使用新文件名。

```powershell
$env:HF_HUB_OFFLINE='1'
$env:TRANSFORMERS_OFFLINE='1'
$work='.tmp\pt-single-review-20261203-43364bcbb21242eebe847ef552de7ad4'
.\.venv\Scripts\python.exe scripts\evaluate_pt_public_bge_ablation.py --work-dir $work --output evals\pt-single-person-public-dev-2026-12-03.json --prepare-index-only
D:\Anaconda3\envs\all-in-rag\python.exe -u scripts\evaluate_pt_public_bge_ablation.py --work-dir $work --output evals\pt-single-person-public-dev-2026-12-03.json --evaluate-existing-index --question-ids PT7-01 PT7-02 PT7-03 PT7-04 PT7-05 PT7-06 PT8-01 PT8-02 PT8-03 PT8-04 PT10-01 PT10-02 PT10-03 PT10-04 PT11-01
```

题集 ID SHA-256：`4debf4b1c353238f1babbe1e2dd156111ed52d1c31c223ae2dde9e4194ebd8af`。验证命令：`python -m pytest tests/test_public_bge_ablation_contract.py -q -p no:cacheprovider`。完整报告只含聚合和哈希：[`pt-single-person-public-dev-2026-12-03.json`](../../evals/pt-single-person-public-dev-2026-12-03.json)。

## 检索结果

13 道可答题、16 个证据页/短语槽。Recall 是槽级检索覆盖，不是答案准确率。

| 检索臂 | 页 Recall@5 / @10 | 短语块 Recall@5 / @10 | 平均 / P95 延迟（毫秒） |
|---|---:|---:|---:|
| BM25 | 56.25% / 62.50% | 37.50% / 50.00% | 90.203 / 155.737 |
| 本机 BGE | 62.50% / 68.75% | 31.25% / 43.75% | 192.154 / 531.566 |
| BM25+BGE/RRF | 62.50% / 62.50% | 50.00% / 56.25% | 250.479 / 294.749 |

这是已见的 15 题开发子集、单次本机 CPU 暖检索观测。延迟不含 PDF 解析、索引构建和模型加载；不支持泛化或稳定性能结论。不可答题未进入 Recall；拒答准确率未测。

本次仅实跑三个本机检索臂。真实 LLM rerank、生成与 Reflect 未运行；已有 fake-provider/合成四臂测试单独验证控制合同，不并入本报告。

## 预算与未完成项

最新可用 master 账本为 `blocked`，原因是历史请求无法归属；账本可支用余额为 `$0`，故当前可执行模型题数为 0。按当前峰值价，每次请求 reserve `$0.006048`；每题 4 臂、每臂 16 次请求，上界为 `$0.387072/题`。最低样本（一答一拒）需 `$0.774144`，已超过项目 `$0.50` 硬 cap；15 题上界 `$5.80608`。本轮 ¥5 cap、项目 cap、blocked 账本均不允许调用。未调用余额接口、生成模型或 LLM reranker；外部模型调用为 0。真实 rerank、Reflect、生成端到端准确率、拒答准确率、token 和端到端延迟均为 `not_measured`。

现有 fake-provider Reflect、citation gate 和 synthetic 四臂只验证离线合同，不并入这 15 题结果。两条 P14 bad-case 仍无产品策略修复后的同题端到端复测。
