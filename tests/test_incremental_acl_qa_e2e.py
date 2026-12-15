import hashlib
import json
import sqlite3

import fitz
import yaml

from papertrail import qa, s1_index
from papertrail.access import create_collection, grant_collection_access
from papertrail.audit import _hash
from papertrail.s1_index import index_selection


def _write_two_page_pdf(path, changed_page_text):
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((40, 45), "1 Results", fontsize=13)
    page.insert_text((40, 85), "ZEBRA_SUPER_TOKEN measured result equals 42 units.", fontsize=10)
    page.insert_text((40, 110), "PARENT_CONTEXT_MARKER describes the synthetic measurement condition.", fontsize=10)
    page = doc.new_page()
    page.insert_text((40, 55), changed_page_text, fontsize=11)
    page.insert_text((40, 85), "This synthetic second page has enough words for stable indexing.", fontsize=10)
    doc.set_metadata({"title": "Allowed Synthetic Study"})
    doc.save(path)
    doc.close()
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_foreign_pdf(path):
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((40, 45), "Foreign Synthetic Study", fontsize=13)
    page.insert_textbox(fitz.Rect(40, 80, 550, 700),
                        "ZEBRA_SUPER_TOKEN irrelevant foreign passage. " * 30, fontsize=10)
    page.insert_text((40, 110), "This foreign evidence must rank high before authorization filtering.", fontsize=10)
    doc.save(path)
    doc.close()
    return _hash(path)


def _write_selection(path, sources):
    path.write_text("".join(json.dumps({
        "root_id": "synthetic",
        "file_name": source.name,
        "relative_path": source.name,
        "sha256": digest,
        "kind": "pdf",
        "source_type": "original_pdf",
        "collection_id": collection_id,
    }) + "\n" for source, digest, collection_id in sources), encoding="utf-8")


def _content_by_page(database, version_sha):
    with sqlite3.connect(database) as conn:
        rows = conn.execute(
            "SELECT c.page_number,c.body,c.content_id FROM chunks c "
            "JOIN paper_versions v USING(version_id) WHERE v.sha256=?",
            (version_sha,),
        ).fetchall()
    pages = {}
    for page_number, body, content_id in rows:
        pages.setdefault(page_number, {})[body] = content_id
    return pages


def test_incremental_acl_parent_and_verified_citation_reach_fake_generator(tmp_path, monkeypatch):
    source_root = tmp_path / "sources"
    source_root.mkdir()
    allowed = source_root / "allowed-synthetic.pdf"
    foreign = source_root / "foreign-synthetic.pdf"
    old_sha = _write_two_page_pdf(allowed, "OLD_CHANGED_PAGE_MARKER prior synthetic detail.")
    foreign_sha = _write_foreign_pdf(foreign)

    config = tmp_path / "sources.yaml"
    config.write_text(yaml.safe_dump({"roots": [{"id": "synthetic", "path": str(source_root)}]}),
                      encoding="utf-8")
    selection = tmp_path / "selection.jsonl"
    database = tmp_path / "synthetic.sqlite3"
    create_collection(database, "allowed-coll", "workspace-owner", "tenant-red")
    create_collection(database, "foreign-coll", "workspace-owner", "tenant-red")
    _write_selection(selection, [
        (allowed, old_sha, "allowed-coll"),
        (foreign, foreign_sha, "foreign-coll"),
    ])
    index_selection(database, config, selection)
    grant_collection_access(database, "allowed-coll", "tenant-red", "tenant-reader", "reader",
                            granted_by="workspace-owner")

    old_allowed_content = _content_by_page(database, old_sha)
    owner_hits = s1_index.search(database, "ZEBRA_SUPER_TOKEN", limit=2,
                                 principal_id="workspace-owner", principal_tenant_id="tenant-red")
    assert owner_hits[0]["path"].endswith("foreign-synthetic.pdf")

    new_sha = _write_two_page_pdf(allowed, "NEW_CHANGED_PAGE_MARKER revised synthetic detail.")
    _write_selection(selection, [
        (allowed, new_sha, "allowed-coll"),
        (foreign, foreign_sha, "foreign-coll"),
    ])
    split_texts = []
    layout_pages = []
    split_long = s1_index._split_long
    extract_layout = s1_index._extract_layout_page

    def count_split(text, limit=s1_index.MAX_CHUNK_CHARS):
        split_texts.append(text)
        return split_long(text, limit)

    def count_layout(page, page_no, current_section, origin, textpage, page_dict=None):
        layout_pages.append(page_no)
        return extract_layout(page, page_no, current_section, origin, textpage, page_dict)

    monkeypatch.setattr(s1_index, "_split_long", count_split)
    monkeypatch.setattr(s1_index, "_extract_layout_page", count_layout)
    indexed = index_selection(database, config, selection)

    assert indexed["reused_pages"] == 1
    assert indexed["reparsed_pages"] == 1
    assert indexed["layout_reused_pages"] == 1
    assert indexed["layout_parsed_pages"] == 1
    assert layout_pages == [2]
    assert any("NEW_CHANGED_PAGE_MARKER" in text for text in split_texts)
    assert not any("ZEBRA_SUPER_TOKEN measured result" in text for text in split_texts)
    new_allowed_content = _content_by_page(database, new_sha)
    assert new_allowed_content[1] == old_allowed_content[1]
    old_changed = next(body for body in old_allowed_content[2] if "OLD_CHANGED_PAGE_MARKER" in body)
    new_changed = next(body for body in new_allowed_content[2] if "NEW_CHANGED_PAGE_MARKER" in body)
    assert old_changed not in new_allowed_content[2]
    assert new_changed in new_allowed_content[2]
    assert old_allowed_content[2][old_changed] != new_allowed_content[2][new_changed]
    shared_second_page = "This synthetic second page has enough words for stable indexing."
    assert old_allowed_content[2][shared_second_page] == new_allowed_content[2][shared_second_page]

    reader_hits = s1_index.search(database, "ZEBRA_SUPER_TOKEN", limit=1,
                                  principal_id="tenant-reader", principal_tenant_id="tenant-red")
    assert len(reader_hits) == 1
    assert reader_hits[0]["path"].endswith("allowed-synthetic.pdf")

    monkeypatch.setattr(qa, "configured_model", lambda: "fake-provider")
    prompts = []
    responses = iter([
        {"relevant_ids": [0], "targeted_query": "", "sufficient": True},
        {"claims": [{"text": "The measured result is 42 units.", "evidence_ids": [0]}]},
        {"results": [{"claim_id": 0, "supported": True, "relevant": True}],
         "coverage_requirements": ["measured result"], "coverage_gaps": [],
         "coverage_complete": True},
    ])

    def fake_chat(_model, _system, prompt, **_kwargs):
        prompts.append(json.loads(prompt))
        return next(responses)

    monkeypatch.setattr(qa, "chat_json", fake_chat)
    result = qa.ask(database, "What measured result does ZEBRA_SUPER_TOKEN report?", limit=1,
                    mode="bm25", principal_id="tenant-reader", principal_tenant_id="tenant-red",
                    reflect_enabled=False)

    assert result["claims"]
    assert len(prompts) == 3
    evidence = prompts[1]["evidence"]
    assert len(evidence) == 1
    assert evidence[0]["title"] == "Allowed Synthetic Study"
    assert "PARENT_CONTEXT_MARKER" in evidence[0]["parent_context"]

    citation = result["claims"][0]["evidence"]
    assert citation["sha256"] == new_sha
    assert citation["path"].endswith("allowed-synthetic.pdf")
    assert citation["pdf_page"] == 1
    assert citation["chunk_id"]
    assert "PARENT_CONTEXT_MARKER" not in citation["quote"]
    assert citation["quote"] in "ZEBRA_SUPER_TOKEN measured result equals 42 units."
    assert qa._validate_quote(citation["path"], citation["sha256"], citation["pdf_page"],
                              citation["quote"], {})
