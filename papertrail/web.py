"""Loopback-only Flask learning workspace for PaperTrail S5."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import secrets
from pathlib import Path
from typing import Any, Callable

from flask import Flask, abort, flash, g, jsonify, make_response, redirect, render_template, request, session, url_for
from werkzeug.utils import secure_filename

import yaml

from .access import LOCAL_PRINCIPAL, Principal, document_metadata, read_evidence, search_papers
from .audit import _hash
from .compare import add_gap_candidate, compare_papers, comparison_report, label_evidence
from .qa import ask, conversation_history, history_sources_visible
from .reward import rate_trajectory
from .s1_index import open_database
from .jobs import enqueue_index, get_job
from .workspace import (create_note, dashboard_stats, delete_note, ensure_workspace_schema,
                        library_documents, list_uploads, remove_upload, search_notes, study_report,
                        register_upload, update_upload)

WEB_RETRIEVAL_MODES = {"bm25", "vector", "hybrid", "bge", "hybrid_bge", "hybrid_bge_wide",
                       "hybrid_bge_dense_rerank", "hybrid_bge_rerank"}


def _safe_export_query_id(value: str | None) -> str | None:
    """Keep export correlation without echoing arbitrary caller-supplied text."""
    if not isinstance(value, str) or not value:
        return None
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def create_app(database: Path | str = Path(".local/papertrail.sqlite3"),
               upload_root: Path | str | None = None,
               sources_config: Path | str | None = None,
               selection_manifest: Path | str | None = None, *,
               principal_provider: Callable[[], Principal | None] | None = None,
               allow_local_dev_principal: bool = False) -> Flask:
    database = Path(database).resolve()
    upload_root = Path(upload_root).resolve() if upload_root else database.parent / "uploads"
    project_root = Path(__file__).resolve().parent.parent
    sources_config = Path(sources_config).resolve() if sources_config else project_root / "configs" / "sources.example.yaml"
    selection_manifest = Path(selection_manifest).resolve() if selection_manifest else project_root / "configs" / "s1-pilot.jsonl"
    schema_conn = open_database(database)
    schema_conn.close()
    try:
        qa_limit = min(8, max(1, int(os.environ.get("PAPERTRAIL_EVIDENCE_LIMIT", "5"))))
    except ValueError:
        qa_limit = 5
    app = Flask(__name__)
    app.config.update(SECRET_KEY=secrets.token_hex(32), MAX_CONTENT_LENGTH=100 * 1024 * 1024,
                      DATABASE=database, UPLOAD_ROOT=upload_root, CSRF_ENABLED=True,
                      PRINCIPAL_PROVIDER=principal_provider,
                      ALLOW_LOCAL_DEV_PRINCIPAL=allow_local_dev_principal,
                      QA_MODE=os.environ.get("PAPERTRAIL_RETRIEVAL_MODE", "bm25"),
                      QA_LIMIT=qa_limit)
    if app.config["QA_MODE"] not in WEB_RETRIEVAL_MODES:
        app.config["QA_MODE"] = "bm25"

    @app.before_request
    def csrf_guard() -> None:
        provider = app.config["PRINCIPAL_PROVIDER"]
        principal = provider() if provider is not None else None
        if principal is None:
            remote_addr = request.remote_addr or ""
            try:
                loopback = ipaddress.ip_address(remote_addr).is_loopback
            except ValueError:
                loopback = False
            if provider is None and app.config["ALLOW_LOCAL_DEV_PRINCIPAL"] and loopback:
                principal = LOCAL_PRINCIPAL
            else:
                abort(401, "请求未认证；服务端必须提供可信身份。")
        if not isinstance(principal, Principal):
            abort(401, "服务端未提供有效身份。")
        g.principal = principal
        if "_csrf" not in session:
            session["_csrf"] = secrets.token_urlsafe(32)
        if request.method == "POST" and app.config["CSRF_ENABLED"]:
            token = session.get("_csrf", "")
            if not token or not hmac.compare_digest(token, request.form.get("_csrf", "")):
                abort(400, "表单令牌无效，请刷新页面后重试。")

    @app.get("/")
    def home() -> str:
        conn = open_database(app.config["DATABASE"])
        try:
            ensure_workspace_schema(conn)
            recent = [dict(row) for row in conn.execute(
                "SELECT c.conversation_id,c.title,c.updated_at,COUNT(t.turn_id) AS turns "
                "FROM qa_conversations c LEFT JOIN qa_turns t ON t.conversation_id=c.conversation_id "
                "WHERE c.owner_id=? AND c.tenant_id IS ? GROUP BY c.conversation_id "
                "ORDER BY c.updated_at DESC LIMIT 8", (g.principal.user_id, g.principal.tenant_id))
                if history_sources_visible(conn, row["conversation_id"], g.principal.user_id, g.principal.tenant_id)]
        finally:
            conn.close()
        conversation_id = request.args.get("conversation_id", "")
        try:
            turns = (conversation_history(app.config["DATABASE"], conversation_id, g.principal.user_id, g.principal.tenant_id)
                     if conversation_id else [])
        except ValueError:
            abort(404)
        comparison_id = request.args.get("comparison_id", "")
        return render_template(
            "index.html", csrf_token=session["_csrf"], stats=dashboard_stats(app.config["DATABASE"]),
            documents=library_documents(app.config["DATABASE"], g.principal.user_id,
                                        g.principal.tenant_id),
            uploads=list_uploads(app.config["DATABASE"], g.principal.user_id),
            notes=search_notes(app.config["DATABASE"], request.args.get("note_q", "")),
            note_query=request.args.get("note_q", ""), recent_conversations=recent,
            conversation_id=conversation_id,
            turns=turns,
            comparison=comparison_report(app.config["DATABASE"], comparison_id) if comparison_id else None,
            can_load_config=sources_config.is_file() and selection_manifest.is_file(),
        )

    @app.post("/index-selected")
    def index_selected() -> Any:
        if not sources_config.is_file() or not selection_manifest.is_file():
            flash("没有找到已配置的来源清单。", "warning")
            return redirect(url_for("home") + "#library")
        try:
            job_id = enqueue_index(app.config["DATABASE"], sources_config, selection_manifest,
                                   reconcile=True, owner_id=g.principal.user_id)
            flash(f"索引任务已排队：{job_id}。可通过 /jobs/{job_id} 查看进度。", "success")
        except (ValueError, OSError) as exc:
            flash(f"读取配置文献失败：{exc}", "warning")
        return redirect(url_for("home") + "#library")

    @app.get("/jobs/<job_id>")
    def index_job(job_id: str) -> Any:
        job = get_job(app.config["DATABASE"], job_id, g.principal.user_id)
        if not job:
            return jsonify({"error": "job_not_found"}), 404
        # Internal exception text may contain local paths, provider details, or secrets.
        safe_job = {key: job[key] for key in
                    ("job_id", "state", "progress", "attempts", "created_at", "updated_at")}
        if job["state"] == "failed":
            safe_job["error"] = "index_job_failed"
        elif job["state"] == "succeeded_with_issues":
            safe_job["error"] = "index_job_completed_with_issues"
        else:
            safe_job["error"] = None
        return jsonify(safe_job), 200

    @app.get("/api/search")
    def search_api() -> Any:
        try:
            limit = min(20, max(1, int(request.args.get("limit", "5"))))
            results = search_papers(app.config["DATABASE"], request.args.get("q", ""),
                                   g.principal, limit=limit)
            safe = [{"title": row["title"], "sha256": row["sha256"], "page": row["pdf_page"],
                     "section": row["section"], "score": row["rank_score"], "chunk_id": row["chunk_id"]}
                    for row in results]
            return jsonify({"results": safe})
        except (TypeError, ValueError) as exc:
            return jsonify({"error": str(exc)}), 400

    @app.get("/api/search.jsonl")
    def search_jsonl_export() -> Any:
        query = request.args.get("q", "").strip()
        if not query:
            return jsonify({"error": "q is required"}), 400
        try:
            limit = min(20, max(1, int(request.args.get("limit", "5"))))
            results = search_papers(app.config["DATABASE"], query, g.principal, limit=limit)
            records = []
            for row in results:
                page = row.get("pdf_page")
                if not isinstance(page, int) or page < 1:
                    continue
                try:
                    metadata = document_metadata(app.config["DATABASE"], row["sha256"], g.principal)
                    if page > metadata["page_count"]:
                        continue
                except ValueError:
                    continue
                records.append({
                    "record_type": "retrieval_result",
                    "query_id": _safe_export_query_id(request.args.get("query_id")),
                    "source_sha256": metadata["sha256"], "pdf_page": page,
                    "chunk_id": row["chunk_id"], "rank_score": row["rank_score"],
                })
            body = "".join(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
                           for record in records)
            response = make_response(body)
            response.headers["Content-Type"] = "application/x-ndjson; charset=utf-8"
            response.headers["X-Export-Scope"] = "retrieval-only"
            response.headers["Cache-Control"] = "no-store"
            return response
        except (TypeError, ValueError) as exc:
            return jsonify({"error": str(exc)}), 400

    @app.get("/api/answer-eval/<conversation_id>.jsonl")
    def answer_eval_export(conversation_id: str) -> Any:
        try:
            turns = conversation_history(app.config["DATABASE"], conversation_id, g.principal.user_id, g.principal.tenant_id)
        except ValueError:
            abort(404)
        if not turns:
            abort(404)
        records = []
        for turn in turns:
            claims = []
            if len(turn["claims"]) > 20:
                return jsonify({"error": "answer evaluation claim limit exceeded"}), 413
            for claim in turn["claims"]:
                evidence_rows = claim["evidence"].get("support_evidence") or [claim["evidence"]]
                safe_evidence = []
                if len(evidence_rows) > 40:
                    return jsonify({"error": "answer evaluation evidence limit exceeded"}), 413
                for item in evidence_rows:
                    sha = item.get("sha256")
                    page = item.get("pdf_page")
                    if (not isinstance(sha, str) or not isinstance(page, int)
                            or isinstance(page, bool)):
                        return jsonify({"error": "invalid evidence reference"}), 409
                    try:
                        metadata = document_metadata(app.config["DATABASE"], sha, g.principal)
                    except ValueError:
                        return jsonify({"error": "evidence source unavailable or unauthorized"}), 404
                    if page < 1 or page > metadata["page_count"]:
                        return jsonify({"error": "evidence page is invalid"}), 409
                    quote = str(item.get("quote", ""))
                    try:
                        source_page = read_evidence(app.config["DATABASE"], sha, page, g.principal)["text"]
                    except ValueError:
                        return jsonify({"error": "evidence source unavailable or unauthorized"}), 404
                    if " ".join(quote.split()).casefold() not in " ".join(source_page.split()).casefold():
                        return jsonify({"error": "evidence snippet does not match source page"}), 409
                    snippet = quote[:500]
                    safe_evidence.append({"source_sha256": metadata["sha256"], "pdf_page": page,
                                          "snippet": snippet, "snippet_truncated": len(str(item.get("quote", ""))) > 500})
                claims.append({"text": str(claim["text"])[:1000], "evidence": safe_evidence})
            records.append({"record_type": "answer_eval", "turn_id": turn["turn_id"],
                            "question": turn["question"][:500], "answer": turn["answer"][:3000],
                            "subquestions": turn.get("subquestions", []),
                            "claims": claims, "status": turn["status"],
                            "coverage_complete": bool(turn["coverage_complete"]) if turn["coverage_complete"] is not None else None,
                            "human_score": turn.get("user_rating"),
                            "reviewer": turn.get("reviewer_id"),
                            "review_notes": turn.get("user_note")})
        response = make_response("".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"
                                               for row in records))
        response.headers["Content-Type"] = "application/x-ndjson; charset=utf-8"
        response.headers["X-Export-Scope"] = "answer-evaluation"
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.post("/qa/<conversation_id>/<turn_id>/review")
    def review_answer(conversation_id: str, turn_id: str) -> Any:
        if "workspace_id" in request.form:
            abort(403, "跨工作区审阅不受支持。")
        conn = open_database(app.config["DATABASE"], readonly=True)
        try:
            owned_turn = conn.execute(
                "SELECT t.turn_id FROM qa_turns t JOIN qa_conversations c "
                "ON c.conversation_id=t.conversation_id "
                "WHERE t.turn_id=? AND c.conversation_id=? AND c.owner_id=? AND c.tenant_id IS ?",
                (turn_id, conversation_id, g.principal.user_id, g.principal.tenant_id)).fetchone()
            if owned_turn and not history_sources_visible(conn, conversation_id, g.principal.user_id,
                                                        g.principal.tenant_id):
                abort(404)
        finally:
            conn.close()
        if not owned_turn:
            abort(404)
        try:
            rate_trajectory(app.config["DATABASE"], turn_id, request.form.get("rating", ""),
                            request.form.get("note", ""), reviewer_id=g.principal.user_id)
            flash("答案评分已保存。", "success")
        except ValueError as exc:
            flash(str(exc), "warning")
        return redirect(url_for("home", conversation_id=conversation_id) + "#assistant")

    @app.get("/api/evidence/<sha256>/<int:page_number>")
    def evidence_api(sha256: str, page_number: int) -> Any:
        try:
            return jsonify(read_evidence(app.config["DATABASE"], sha256, page_number, g.principal))
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 404

    @app.post("/ask")
    def ask_question() -> Any:
        try:
            result = ask(app.config["DATABASE"], request.form.get("question", ""),
                         request.form.get("conversation_id") or None,
                         limit=app.config["QA_LIMIT"], mode=app.config["QA_MODE"],
                         principal_id=g.principal.user_id,
                         principal_tenant_id=g.principal.tenant_id)
            flash("已保存本轮问题与逐条核验的原文摘录。" if result["claims"] else
                  "未找到通过文件版本和页码核验的证据，系统已拒答。", "success" if result["claims"] else "warning")
            return redirect(url_for("home", conversation_id=result["conversation_id"]) + "#assistant")
        except ValueError as exc:
            flash(str(exc), "warning")
            return redirect(url_for("home") + "#assistant")

    @app.post("/notes")
    def add_note() -> Any:
        try:
            create_note(app.config["DATABASE"], request.form.get("concept", ""),
                        request.form.get("body", ""))
            flash("个人笔记已保存，与论文原文证据分开存放。", "success")
        except ValueError as exc:
            flash(str(exc), "warning")
        return redirect(url_for("home") + "#notes")

    @app.post("/notes/<note_id>/delete")
    def remove_note(note_id: str) -> Any:
        flash("个人笔记已删除。" if delete_note(app.config["DATABASE"], note_id) else "没有找到该笔记。")
        return redirect(url_for("home") + "#notes")

    @app.post("/uploads")
    def upload_pdf() -> Any:
        file = request.files.get("pdf")
        if file is None or not file.filename:
            flash("请选择一个 PDF 文件。", "warning")
            return redirect(url_for("home") + "#library")
        original_name = secure_filename(Path(file.filename).name)
        if not original_name or Path(original_name).suffix.casefold() != ".pdf":
            flash("目前只接受 PDF 文件。", "warning")
            return redirect(url_for("home") + "#library")
        upload_root = app.config["UPLOAD_ROOT"]
        upload_root.mkdir(parents=True, exist_ok=True)
        upload_id = secrets.token_hex(16)
        stored_path = (upload_root / f"{upload_id}.pdf").resolve()
        if not stored_path.is_relative_to(upload_root):
            abort(400)
        file.save(stored_path)
        with stored_path.open("rb") as stream:
            if stream.read(5) != b"%PDF-":
                stored_path.unlink(missing_ok=True)
                flash("文件内容不像有效 PDF，未加入索引。", "warning")
                return redirect(url_for("home") + "#library")
        sha256 = _hash(stored_path)
        register_upload(app.config["DATABASE"], upload_id, sha256, original_name, stored_path,
                        owner_id=g.principal.user_id)
        root_config = upload_root.parent / f"upload-sources-{upload_id}.yaml"
        root_config.write_text(yaml.safe_dump({"roots": [{"id": "user_uploads", "path": str(upload_root)}]},
                                               allow_unicode=True), encoding="utf-8")
        manifest = upload_root.parent / f"upload-{upload_id}.jsonl"
        manifest.write_text(json.dumps({"root_id": "user_uploads", "file_name": stored_path.name,
            "relative_path": stored_path.name, "sha256": sha256, "kind": "pdf",
            "source_type": "original_pdf"}, ensure_ascii=False) + "\n", encoding="utf-8")
        try:
            update_upload(app.config["DATABASE"], upload_id, "queued", "")
            job_id = enqueue_index(app.config["DATABASE"], root_config, manifest, upload_id,
                                   owner_id=g.principal.user_id)
            flash(f"PDF 已安全保存，后台索引任务已排队：{job_id}。", "success")
        except Exception as exc:
            update_upload(app.config["DATABASE"], upload_id, "failed", f"{type(exc).__name__}: {exc}")
            flash("PDF 已保存，但索引失败；可以在下方删除后重试。", "warning")
        return redirect(url_for("home") + "#library")

    @app.post("/uploads/<upload_id>/delete")
    def delete_uploaded_pdf(upload_id: str) -> Any:
        try:
            removed = remove_upload(app.config["DATABASE"], upload_id, app.config["UPLOAD_ROOT"],
                                    owner_id=g.principal.user_id)
            flash("个人上传 PDF 已删除。" if removed else "没有找到该上传文件。", "success" if removed else "warning")
        except (ValueError, OSError) as exc:
            flash(f"无法删除上传文件：{exc}", "warning")
        return redirect(url_for("home") + "#library")

    @app.post("/compare")
    def run_comparison() -> Any:
        try:
            result = compare_papers(app.config["DATABASE"], request.form.get("topic", ""),
                                   request.form.get("claim", ""), 8,
                                   principal_id=g.principal.user_id,
                                   principal_tenant_id=g.principal.tenant_id)
            flash(f"已找到 {result['paper_count']} 篇论文的候选证据；立场尚未分类。", "success")
            return redirect(url_for("home", comparison_id=result["comparison_id"]) + "#compare")
        except ValueError as exc:
            flash(str(exc), "warning")
            return redirect(url_for("home") + "#compare")

    @app.post("/compare/evidence/<evidence_id>/label")
    def annotate_evidence(evidence_id: str) -> Any:
        if "workspace_id" in request.form:
            abort(403, "跨工作区审阅不受支持。")
        comparison_id = request.form.get("comparison_id", "")
        try:
            label_evidence(app.config["DATABASE"], evidence_id,
                           request.form.get("label", "unclear"), request.form.get("rationale", ""),
                           reviewer_id=g.principal.user_id)
            flash("证据标签和理由已保存为人工判断。", "success")
        except ValueError as exc:
            flash(str(exc), "warning")
        return redirect(url_for("home", comparison_id=comparison_id) + "#compare")

    @app.post("/compare/gaps")
    def save_gap() -> Any:
        comparison_id = request.form.get("comparison_id", "")
        ids = request.form.getlist("evidence_id")
        try:
            add_gap_candidate(app.config["DATABASE"], comparison_id,
                              request.form.get("note", ""), ids)
            flash("研究空白候选已保存，状态为待复核。", "success")
        except ValueError as exc:
            flash(str(exc), "warning")
        return redirect(url_for("home", comparison_id=comparison_id) + "#compare")

    @app.get("/reports/study.json")
    def export_report() -> Any:
        if "workspace_id" in request.args:
            abort(403, "跨工作区导出不受支持。")
        payload = json.dumps(study_report(app.config["DATABASE"]), ensure_ascii=False, indent=2)
        response = make_response(payload)
        response.headers["Content-Type"] = "application/json; charset=utf-8"
        response.headers["Content-Disposition"] = "attachment; filename=papertrail-study-report.json"
        return response

    @app.errorhandler(413)
    def too_large(_: Any) -> Any:
        flash("PDF 超过 100 MB 上传上限。", "warning")
        return redirect(url_for("home") + "#library")

    return app


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="在本机启动 PaperTrail 学习助手")
    parser.add_argument("--db", type=Path, default=Path(".local/papertrail.sqlite3"))
    parser.add_argument("--upload-root", type=Path)
    parser.add_argument("--sources", type=Path)
    parser.add_argument("--selection", type=Path)
    parser.add_argument("--port", type=int, default=5000)
    parser.add_argument("--allow-local-dev-principal", action="store_true",
                         help="仅用于 loopback 本机演示；所有请求共享 local-dev 身份")
    args = parser.parse_args()
    create_app(args.db, args.upload_root, args.sources, args.selection,
               allow_local_dev_principal=args.allow_local_dev_principal).run(host="127.0.0.1", port=args.port,
                                              debug=False, threaded=True)


if __name__ == "__main__":
    main()
