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

## 2026-12-03 峰值价格校准

复核 DeepSeek 官方当前价格页，`deepseek-flash` 峰值未缓存输入为 `$0.30/M tokens`，输出为 `$3.96/M tokens`。预算闸此前仍用 `$1.32/M` 计算输出峰值，低估三倍。现更新 `_FLASH_PEAK_OUTPUT_PER_M`；单次零输入、800 输出 token 的峰值预留从 `$0.001056` 调为 `$0.003168`。6 题×4 臂×每轮最多 16 次调用的总峰值从 `$1.511424` 调为 `$2.322432`，仍超过 `$0.75` 项目上限。

校验：`tests/test_s3.py::test_flash_peak_budget_reserves_current_output_rate` 与 `tests/test_synthetic_eval_safety.py::test_full_four_arm_peak_reserve_uses_all_per_turn_calls`。本次只校准预算公式；未请求余额、未发推理请求。官方价格：[DeepSeek Models & Pricing](https://api-docs.deepseek.com/quick_start/pricing/)。
