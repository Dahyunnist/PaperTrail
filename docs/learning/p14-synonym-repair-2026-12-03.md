# P14-07 通用检索扩展修复（2026-12-03）

## 范围

只使用冻结 P14 的 12 道开发题及四份 manifest 哈希绑定的一页合成 PDF。Gold 仅在本机用于检索证据计分；不发送问题答案、gold、原文或短引。模型调用为 0。

## 改动

扩展 BM25 对同时询问计数/样本量与中位数的比较问题增加通用词汇扩展：计数扩为 number/sample/size，对账扩为 match/sum，配送扩为 parcel/shipment，中位数扩为 middle，对比关系扩为 difference/gap。触发条件只检查问题词项，不检查题号或 gold。

## 同题结果

| 指标 | 修改前 | 修改后 |
|---|---:|---:|
| P14-07 top-5 预期证据 | 2/3 | 3/3 |
| P14 全集扩展 BM25 Recall@5 | 84.21% | 89.47% |
| P14 全集 top-5 完整证据题 | 6/9 | 7/9 |

复核命令：

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_p14_full_retrieval_context.py tests\test_pt2_synthetic_retrieval.py -q -p no:cacheprovider
```

结果为 11 项通过。逐题机器报告见 [报告](../../reports/p14-full-retrieval-context-synonym-repair-2026-12-03.json)。

## 边界

这是已见 P14 开发题上的检索修复，不是盲测或端到端 QA 证明。它只证明三条预期引文进入 top-5；没有重跑真实生成来判断回答正确性或拒答质量。P14-01 的同源证据上限随后单独修复，详见[P14-01 证据路径记录](p14-01-evidence-path-repair-2026-12-03.md)；两个题目的生成/审查质量仍未复测。
