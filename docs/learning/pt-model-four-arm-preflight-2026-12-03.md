# 15 题真实四臂模型评测预检（2026-12-03）

## 数据出站许可

只在本机检查许可登记、公开集汇总和已提交诊断报告；未打开 PDF 或 gold 源文件，未外传题面、答案或引文，也未冻结题集。本地许可登记含 36 条记录，登记许可全部为 CC BY 4.0；拟选题须继续绑定来源记录。CC BY 4.0 允许在遵守署名等条件下分享和改编，但不授予许可人无权授予的其他权利。[许可条款](https://creativecommons.org/licenses/by/4.0/legalcode.en)

DeepSeek Open Platform 服务条款要求提交者拥有输入处理所需的权利和许可；其开放平台隐私政策说明，除另有书面约定外，输入和输出可能在加密及去标识化后用于模型开发、训练、评估和改进。[服务条款](https://cdn.deepseek.com/policies/en-US/deepseek-open-platform-terms-of-service.html)、[开放平台隐私政策](https://cdn.deepseek.com/policies/zh-CN/deepseek-open-platform-privacy-policy.html)

当前结论：登记的 CC BY 4.0 公开材料可作为候选，但具体 15 题来源、作者/标题/DOI/许可署名、模型实际收到的短摘录均须在冻结清单中核对。任何请求只可含题目与许可来源的必要短证据；PDF、gold、答案、密钥、本机路径均不得出站。不得把 API 输入视为保密或保证不用于服务改进。

## 预算闸

官方现行价格显示 `deepseek-flash` 峰值未缓存输入 `$0.30/M tokens`、输出 `$3.96/M tokens`。代码原按输出 `$1.32/M` 预留，现已修正为 `$3.96/M`。在单请求上限 2,400 字符、800 输出 token 下，最大预留为 `$0.006048`。

按 QA 单轮 16 次调用上限，15 题×4 臂最坏预留为 `15 × 4 × 16 × $0.006048 = $5.80608`，超过用户本轮 `¥5` 上限。它是硬上界，不是预期账单。现有项目调用闸另有 `$0.50` 上限；重建的 master 账本为 `blocked`，原因含 `unattributed_master_snapshot_requests`，可支用余额为 0。不能通过更换账本、改走其他 provider 或重置历史支出绕过闸门。

因此本轮没有请求供应商余额接口，也没有发推理请求；密钥只核对环境变量是否存在，未读取或打印。单人核对与问题/gold 的本地评分不受双标限制，但真实生成四臂仍被预算闸阻止。

## 实测与未测

预检阶段只更新峰值价格常量及其确定性测试。运行：

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_s3.py::test_flash_peak_budget_reserves_current_output_rate tests/test_synthetic_eval_safety.py -q -p no:cacheprovider
```

结果：**7 passed**。后续记录已冻结并单人核验 15 题 CC BY 4.0 开发子集；来源/页码/短引核验与离线检索结果见[单人核验记录](pt-single-person-public-dev-2026-12-03.md)。因 master 账本仍 blocked、可用额为 `$0`，且最低一答一拒四臂 reserve `$0.774144` 已超过项目 `$0.50` cap，真实模型四臂的端到端正确率、拒答准确率、token、耗时与坏例修复前后仍为 `not_measured`；费用为 **$0，本轮模型请求 0**。修正代码后的合成六题最坏预留为 `$2.322432`，仍超过原 `$0.75` 合成评测上限。官方价格：[DeepSeek Models & Pricing](https://api-docs.deepseek.com/quick_start/pricing/)。
