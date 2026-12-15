# PaperTrail

一篇论文报告了样本量，另一篇只提到随访时间。把它们放进同一张比较表时，哪些格子可以填，哪些应该留空？PaperTrail 按论断记录文献版本、PDF 页码和原文片段，让读者能从结论回到证据。

[产品设计](docs/product-contract.md) · [五分钟演示](docs/demo-5-minutes.md) · [检索原理](docs/s1-retrieval-baseline.md)

## 本地运行

推荐 Windows x64 和 Python 3.12。仓库附带两份合成 PDF，下面的核验步骤无需模型密钥。 以下命令使用 PowerShell。

```powershell
git clone https://github.com/Dahyunnist/PaperTrail.git
cd PaperTrail
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.lock
```

## 复核一条引用

```powershell
python -m papertrail.gold --sources evals/fixtures/pt3-synthetic/sources.yaml --gold evals/pt3-synthetic-gold-20261023.jsonl --minimum-questions 1
python scripts/verify_pt3_report.py
```

打开[示例回答](reports/pt3-synthetic-model-20261023.json)，选一条样本量结论，按引用中的页码对照[研究 A](evals/fixtures/pt3-synthetic/study-alpha.pdf)或[研究 B](evals/fixtures/pt3-synthetic/study-beta.pdf)。脚本核对文件哈希、页码和引文。判断原文是否足以支持结论，仍需阅读上下文。

## 使用自己的文献

复制来源配置，把 `roots` 下的示例路径换成本机文献目录。先做文件盘点，再启动工作台。

```powershell
New-Item -ItemType Directory -Force .local | Out-Null
if (!(Test-Path .local/sources.yaml)) { Copy-Item configs/sources.example.yaml .local/sources.yaml }
notepad .local/sources.yaml
python -m papertrail.audit --sources .local/sources.yaml --out .local/corpus-audit.md
python -m papertrail web --db .local/papertrail.sqlite3 --sources .local/sources.yaml --selection configs/s1-pilot.jsonl --allow-local-dev-principal
```

打开 [本地工作台](http://127.0.0.1:5000)。自带的选集仅用于演示，换用自己的资料时需同步更新选集。演示身份仅限本机，不能用于共享部署。

默认使用 BM25 检索。扫描件可借助 Tesseract 提取文字，引用时应回看原页。需要本机生成答案时，启动 Ollama 并设置 `PAPERTRAIL_LLM_MODEL`。

---

[开发记录与评测说明](DEVELOPMENT.md)

## 验证文献换版后的追问

运行 `python -m scripts.demo_verified_turns`，默认 BM25。演示使用合成 PDF，核对换版后的页码、旧引用失效和证据不足时的拒答。

[演示指南](docs/demo.md) · [架构审计](docs/architecture-audit.md) · [评测记录](reports/upgrade-evaluation/)

### 公开论文小样本复现

使用 [投递前验收记录](reports/resume-readiness/README.md) 中的离线命令复现公开论文导入、带页码摘录、追问、拒答和撤权。检索报告覆盖 3 篇已揭盲论文、10 题。生成结果单列，未经独立人工核验，不报告答案准确率。代码和实验范围见 [证据表](docs/resume-evidence.md)。
