# PT3 合成集模型评测预检

## 冻结输入

预检固定绑定 `evals/pt3-synthetic-manifest-20261023.json` 的 SHA-256，并核对 6 道 gold、两份合成 PDF 的哈希和题数。源 PDF 只从项目内 `evals/fixtures/pt3-synthetic/` 读取。发往模型的 payload 只允许问题文本与合成证据的文本、页码、SHA-256；gold、答案、题 ID 和本机路径不进入 payload。

## 预算门

项目批准上限为 `$0.75`。最坏预留按 6 题 × 4 臂 × 每轮最多 16 次调用 × 每次峰价 `$0.003936` 计算，共 `$1.511424`。完整评测超过项目上限，必须停止；不能用平均价或预期调用数替代峰值上界。现有重建账本也标记为 blocked，原因包含未归属请求，因此后续仍须先修复账本。

## 本次结果

运行 `python scripts/run_pt3_synthetic_model_eval.py --preflight-only`：冻结 manifest、gold 与两份合成 PDF 哈希通过；状态为 `blocked`，原因是全轮峰值预留超上限。余额请求 **0**，推理请求 **0**。CLI 只做预检，不能执行推理。

定向安全测试：6 passed。`py_compile` 与 `git diff --check` 通过。

## 失败路径与边界

- 输入哈希不匹配、账本损坏或账本禁止调用时 fail closed。
- 供应商余额接口只在账本和完整预留均通过后才可能访问；密钥只从环境变量读取，不打印。
- 两份合成论文、6 道题只适合诊断。当前没有模型生成结果，也没有 PT3 四臂质量结论。

## 复现

```powershell
D:\Anaconda3\envs\NN\python.exe -m pytest tests\test_synthetic_eval_safety.py -q -p no:cacheprovider
D:\Anaconda3\envs\NN\python.exe scripts\run_pt3_synthetic_model_eval.py --preflight-only
```
