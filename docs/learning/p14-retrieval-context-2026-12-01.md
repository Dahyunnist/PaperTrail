# P14 检索与上下文回归

## 范围

此回归只测 P14-01、P14-07 的本地检索。输入限定为 P14 manifest 哈希绑定的 `evals/p13-synthetic/study-a.pdf` 至 `study-d.pdf` 四份合成 PDF。测试只保留题号和问题，不加载答案、证据摘录或拒答标签。

## 方法与结果

运行器先核对四份 PDF 哈希，再把它们索引到唯一临时目录；随后以 BM25 和扩展 BM25 执行 top-5 检索。两题在两种模式下均将对应文档排第 1，目标页为第 1 页；P14-01 的 `80`、`2.5`、`6.25` 上下文词项齐全，P14-07 的 `urban`、`rural`、`median` 词项齐全。逐项排名、上下文哈希和本机耗时见 [`p14-retrieval-context-2026-12-01.json`](../../reports/p14-retrieval-context-2026-12-01.json)。

复现：

```powershell
python -m pytest tests/test_p14_retrieval_context.py -q
python scripts/evaluate_p14_retrieval_context.py
```

测试结果：1 项通过。无模型调用，临时索引在运行结束时删除；输入 PDF 保持不变。

## 边界和失败路径

样本只有两道诊断题和四份一页合成 PDF。该组用于检索上下文回归，不是独立测试集。目标文档命中不等于必要引文完整；上下文词项命中不等于答案计算正确。BGE embedding、RRF 组件消融、LLM rerank/Reflect 和答案正确性本轮均未评估，不能从本结果外推。

如任一输入哈希不符，运行器在建索引前失败；如检索没有目标上下文，测试失败并保留该失败结果，不将它记为答案错误或正确。

## 亲手实验与追问

1. 在 `CONTEXT_TERMS` 中删去一个词，再运行定向测试，观察上下文完整性门槛。
2. 把 `top_k` 从 5 改为 1，观察目标文档排名是否仍能复现。
3. 解释为什么 top-k 文档召回和生成答案正确性必须分开评估。

面试追问：为什么报告只存上下文哈希？如何把当前检索测试扩成不泄漏 gold 的答案验证？如何冻结 split、索引配置和 scorer，避免在诊断集上反复调参？
