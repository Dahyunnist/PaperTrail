# PT-1 CSV 合成拒绝路径复核（2026-11-30）

检查发现 CSV 表头可含重复列名。`DictReader` 会静默覆盖重复字段，随后才以缺失单元格报错，诊断不指向输入问题。导入器现于读取行前拒绝重复列名；合成回归覆盖此路径。

验证命令：

```powershell
python -m pytest -p no:cacheprovider -q tests/test_pt1_human_csv_import.py
```

结果：13 passed。夹具仅在 pytest 临时目录生成 PDF、CSV、来源清单及运行时数据。没有读取或修改正式 gold、私人 PDF、既有索引或密钥，没有调用模型；`.tmp/` 与 `.codex-test-tmp/` 未触碰。

该检查只证明重复表头会被明确拒绝，不证明人工标注正确。PT-1 仍暂停，40 题双标进度仍为 0/40；需两位标注者独立复核及仲裁后才能生成正式 gold。
