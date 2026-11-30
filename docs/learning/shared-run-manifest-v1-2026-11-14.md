# Shared Run Manifest v1

## Purpose

PaperTrail keeps its existing project manifest for backward compatibility. `papertrail.shared_manifest.to_shared_manifest_v1` projects that record into the common top-level fields defined in the four-project upgrade plan. The JSON Schema and Python validator reject missing fields, unsupported fields, malformed hashes, invalid budgets, private paths, and inconsistent null provenance.

## Mapping rules

- `dataset_id` uses the source value. Legacy records without one use `sha256:<dataset_sha256>`, which identifies the frozen dataset without inventing a label.
- A missing model ID becomes `none` for an offline run. If that run has no recorded model cost, estimated model cost is `0`.
- Prompt, tool-schema, step, and token values remain `null` when not applicable. `field_status` records `not_applicable`; unknown values use `not_recorded`.
- `runtime_digest` is SHA-256 over canonical JSON for the recorded runtime descriptor. It is a descriptor digest, not a container image digest.
- Missing `span_id` remains `null` with `field_status=not_recorded`.
- The legacy `to_shared_manifest` name remains as an alias.

## Privacy and limits

Projection validates source and output against private-field and local-path patterns. It does not read documents or send data to a model. This common projection does not rewrite historical run records or claim that all four repositories already emit the same schema.

## Verification

```powershell
python -m pytest tests/test_shared_manifest.py -q
```

The tests cover legacy mapping, deterministic dataset identity, explicit null provenance, schema-to-projection field parity, invalid field values, and private data rejection. These are schema and fixture checks, not a live model evaluation.

## 隐私路径扫描补充（2026-11-30）

审计发现运行 manifest、共享 manifest 与 trace 的扫描漏掉 UNC 网络路径，路径可藏在普通字符串字段中。三处现在拒绝 `\\server\share` 与 `//server/share` 形式；纯内存回归覆盖共享 manifest、运行 manifest 和 trace。定向运行 `tests/test_runtime_trace.py tests/test_shared_manifest.py`：**23 passed**；额外隔离回归 `tests/test_run_manifest.py::test_manifest_and_trace_reject_unc_network_paths_in_values`：**1 passed**。未读文献或索引，未运行评测，未调用模型。此项是路径模式合成检查，不证明所有平台路径格式均已穷尽。
