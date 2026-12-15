"""S1 text parsing and local SQLite FTS5 index."""

from __future__ import annotations

import hashlib
import inspect
import json
import re
import sqlite3
import statistics
import math
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import yaml

from .audit import _candidate_title, _hash, normalize_title
from .acl_sql import collection_read_params, collection_read_predicate

PARSER_VERSION = "papertrail-s1-4"
CONTENT_SCHEMA_VERSION = 6
MAX_CHUNK_CHARS = 1800
DOI_RE = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Z0-9]+", re.I)
WORD_RE = re.compile(r"[\w]+", re.UNICODE)
HEADING_RE = re.compile(r"^\s*(?:\d+(?:\.\d+)*\.?\s+|[A-Z]\.\s+).{2,160}$")
SENTENCE_END_RE = re.compile(r"[.!?。！？；;:]\s*$")


@dataclass
class ParsedBlock:
    section_title: str
    page_number: int | None
    block_index: int
    text: str
    text_origin: str = "native_text"


@dataclass
class ParsedDocument:
    title: str
    doi_candidates: list[str]
    page_count: int | None
    parseable_pages: int | None
    low_text_pages: list[int]
    parse_status: str
    source_type: str
    blocks: list[ParsedBlock]
    ocr_pages: list[int]
    ocr_errors: list[str]
    raw_page_blocks: dict[int, list[ParsedBlock]] | None = None
    page_source_sha256: dict[int, str] | None = None
    page_layout_sha256: dict[int, str] | None = None
    page_section_states: dict[int, tuple[str, str]] | None = None
    layout_parsed_pages: int = 0
    layout_reused_pages: int = 0


def _title_from_pdf(path: Path, metadata: dict[str, Any], first_page: str) -> str:
    return _candidate_title(path, metadata.get("title") or "", first_page)


def _looks_like_heading(text: str, sizes: list[float], bold_flags: list[bool], body_size: float) -> bool:
    clean = " ".join(text.split())
    if not clean or len(clean) > 200 or len(WORD_RE.findall(clean)) > 24:
        return False
    if re.search(r"@|https?://", clean) or SENTENCE_END_RE.search(clean):
        return False
    larger = bool(sizes) and max(sizes) >= body_size * 1.15
    bold = bool(bold_flags) and sum(bold_flags) / len(bold_flags) >= 0.6
    numbered = bool(HEADING_RE.match(clean))
    short_unpunctuated = (len(clean.splitlines()) <= 2 and len(clean) <= 100 and
                          len(clean.split()) <= 12 and not re.search(r"[=<>]{1,}|\|", clean))
    return numbered or larger or bold or short_unpunctuated


def _reading_order_blocks(blocks: list[dict[str, Any]], page_width: float) -> list[dict[str, Any]]:
    """Read stable two-column text by column while preserving full-width anchors."""
    text_blocks = [block for block in blocks if block.get("type") == 0 and block.get("bbox")]
    if len(text_blocks) < 6 or page_width <= 0:
        return blocks

    midpoint = page_width / 2
    left: list[dict[str, Any]] = []
    right: list[dict[str, Any]] = []
    anchors: list[dict[str, Any]] = []
    ambiguous = 0
    for block in text_blocks:
        x0, y0, x1, y1 = block["bbox"]
        if x1 <= midpoint - page_width * 0.015:
            left.append(block)
        elif x0 >= midpoint + page_width * 0.015:
            right.append(block)
        elif x1 - x0 >= page_width * 0.68:
            anchors.append(block)
        else:
            ambiguous += 1
    if (min(len(left), len(right)) < 2 or ambiguous > max(1, int(len(text_blocks) * 0.15))
            or len(left) + len(right) < int(len(text_blocks) * 0.7)):
        return blocks

    def y_mid(block: dict[str, Any]) -> float:
        return (float(block["bbox"][1]) + float(block["bbox"][3])) / 2

    def order_band(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        band_left = [row for row in rows if row["bbox"][2] <= midpoint]
        band_right = [row for row in rows if row["bbox"][0] >= midpoint]
        if band_left and band_right:
            return sorted(band_left, key=y_mid) + sorted(band_right, key=y_mid)
        return sorted(rows, key=y_mid)

    ordered: list[dict[str, Any]] = []
    remaining = [*left, *right]
    for anchor in sorted(anchors, key=y_mid):
        before = [block for block in remaining if y_mid(block) < y_mid(anchor)]
        ordered.extend(order_band(before))
        remaining = [block for block in remaining if y_mid(block) >= y_mid(anchor)]
        ordered.append(anchor)
    ordered.extend(order_band(remaining))
    if len(ordered) != len(text_blocks):
        return blocks

    text_iter = iter(ordered)
    return [next(text_iter) if block.get("type") == 0 else block for block in blocks]


def _raw_page_fingerprint(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text).replace("\r\n", "\n").replace("\r", "\n")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _stable_layout_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return round(value, 3)
    if isinstance(value, dict):
        return {str(key): _stable_layout_value(item) for key, item in sorted(value.items(), key=lambda row: str(row[0]))
                if key not in {"number", "xref"}}
    if isinstance(value, (list, tuple)):
        return [_stable_layout_value(item) for item in value]
    if all(hasattr(value, attr) for attr in ("x0", "y0", "x1", "y1")):
        return [round(float(getattr(value, attr)), 3) for attr in ("x0", "y0", "x1", "y1")]
    if all(hasattr(value, attr) for attr in ("x", "y")):
        return [round(float(value.x), 3), round(float(value.y), 3)]
    try:
        return [_stable_layout_value(item) for item in value]
    except TypeError:
        return str(value)


def _layout_page_fingerprint(page: Any, page_dict: dict[str, Any]) -> str:
    """Hash text block geometry/style and vector drawing geometry, including table rules."""
    blocks = []
    for block in page_dict.get("blocks", []):
        projected = {key: block.get(key) for key in ("type", "bbox", "width", "height", "ext") if key in block}
        if block.get("type") == 0:
            projected["lines"] = [{
                "bbox": line.get("bbox"),
                "spans": [{key: span.get(key) for key in
                           ("text", "bbox", "font", "size", "flags", "color", "char_flags") if key in span}
                          for span in line.get("spans", [])],
            } for line in block.get("lines", [])]
        image = block.get("image")
        if isinstance(image, bytes):
            projected["image_sha256"] = hashlib.sha256(image).hexdigest()
        blocks.append(projected)
    try:
        drawings = page.get_drawings()
    except Exception:
        drawings = []
    payload = {
        "page_rect": _stable_layout_value(page.rect),
        "cropbox": _stable_layout_value(page.cropbox),
        "rotation": int(page.rotation),
        "blocks": _stable_layout_value(blocks),
        "drawings": _stable_layout_value([
            {key: drawing.get(key) for key in ("type", "rect", "items", "color", "fill", "width", "closePath")
             if key in drawing}
            for drawing in drawings
        ]),
    }
    serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _extract_layout_page(page: Any, page_no: int, current_section: str,
                         origin: str, textpage: Any | None,
                         page_dict: dict[str, Any] | None = None) -> tuple[list[ParsedBlock], str]:
    page_dict = page_dict if page_dict is not None else page.get_text("dict", textpage=textpage, sort=True)
    page_blocks = _reading_order_blocks(page_dict.get("blocks", []), page.rect.width)
    spans = [span for block in page_dict.get("blocks", []) if block.get("type") == 0
             for line in block.get("lines", []) for span in line.get("spans", []) if span.get("text", "").strip()]
    font_sizes = [float(span.get("size", 10.0)) for span in spans]
    body_size = statistics.median(font_sizes) if font_sizes else 10.0
    extracted: list[ParsedBlock] = []
    for block in page_blocks:
        if block.get("type") != 0:
            continue
        lines: list[str] = []
        sizes: list[float] = []
        bold_flags: list[bool] = []
        for line in block.get("lines", []):
            line_spans = line.get("spans", [])
            line_text = "".join(span.get("text", "") for span in line_spans).strip()
            if line_text:
                lines.append(line_text)
                sizes.extend(float(span.get("size", 10.0)) for span in line_spans if span.get("text", "").strip())
                bold_flags.extend(bool(int(span.get("flags", 0)) & 16) for span in line_spans if span.get("text", "").strip())
        text = "\n".join(lines).strip()
        if not text:
            continue
        if _looks_like_heading(text, sizes, bold_flags, body_size):
            current_section = " ".join(text.split())[:200]
            # Keep the heading searchable as a short child block.
        extracted.append(ParsedBlock(current_section, page_no, len(extracted), text, origin))
    return extracted, current_section


def parse_pdf(path: Path, source_type: str, ocr_fallback: bool = False,
              page_layout_cache: dict[int, dict[str, Any]] | None = None) -> ParsedDocument:
    import fitz

    with fitz.open(path) as doc:
        page_count = doc.page_count
        page_texts = [page.get_text("text") for page in doc]
        first_page = page_texts[0] if page_texts else ""
        metadata = doc.metadata or {}
        title = _title_from_pdf(path, metadata, first_page)
        doi_candidates = sorted({m.rstrip(".,;)").casefold() for m in DOI_RE.findall("\n".join(page_texts[:2]))})
        ocr_pages: list[int] = []
        ocr_errors: list[str] = []
        ocr_layouts: dict[int, dict[str, Any]] = {}
        if ocr_fallback:
            for page_no, page in enumerate(doc, 1):
                if len(WORD_RE.findall(page_texts[page_no - 1])) >= 12:
                    continue
                try:
                    textpage = page.get_textpage_ocr(language="eng", dpi=200, full=True)
                    recognized = page.get_text("text", textpage=textpage)
                    if len(WORD_RE.findall(recognized)) >= 12:
                        # TextPage holds a weak reference to this page. Materialize before iterating again.
                        ocr_layouts[page_no] = page.get_text("dict", textpage=textpage, sort=True)
                        page_texts[page_no - 1] = recognized
                        ocr_pages.append(page_no)
                except Exception as exc:
                    ocr_errors.append(f"PDF 第 {page_no} 页：{type(exc).__name__}: {exc}")
        layout_cache = page_layout_cache or {}
        raw_page_blocks: dict[int, list[ParsedBlock]] = {}
        page_source_sha256: dict[int, str] = {}
        page_section_states: dict[int, tuple[str, str]] = {}
        page_layout_sha256: dict[int, str] = {}
        layout_parsed_pages = 0
        layout_reused_pages = 0
        current_section = "Document"
        for page_no, page in enumerate(doc, 1):
            origin = "ocr_derived" if page_no in ocr_layouts else "native_text"
            source_sha = _raw_page_fingerprint(page_texts[page_no - 1])
            page_source_sha256[page_no] = source_sha
            section_before = current_section
            cached = layout_cache.get(page_no)
            layout_dict = ocr_layouts.pop(page_no, None)
            if layout_dict is None:
                layout_dict = page.get_text("dict", textpage=None, sort=True)
            layout_sha = _layout_page_fingerprint(page, layout_dict)
            page_layout_sha256[page_no] = layout_sha
            if (cached and cached.get("source_text_sha256") == source_sha
                    and cached.get("layout_sha256") == layout_sha
                    and cached.get("section_before") == current_section
                    and cached.get("parser_version") == PARSER_VERSION):
                page_blocks = [ParsedBlock(row["section_title"], page_no, index,
                                           row["text"], row["text_origin"])
                               for index, row in enumerate(cached["blocks"])]
                current_section = cached["section_after"]
                layout_reused_pages += 1
            else:
                page_blocks, current_section = _extract_layout_page(
                    page, page_no, current_section, origin, None, layout_dict)
                layout_parsed_pages += 1
            raw_page_blocks[page_no] = page_blocks
            page_section_states[page_no] = (section_before, current_section)
        # Reassign document-global block indexes after mixing cached and parsed pages.
        unfiltered_blocks: list[ParsedBlock] = []
        for page_no in range(1, page_count + 1):
            for cached_block in raw_page_blocks.get(page_no, []):
                unfiltered_blocks.append(ParsedBlock(cached_block.section_title, page_no,
                                                     len(unfiltered_blocks), cached_block.text,
                                                     cached_block.text_origin))
        # Repeated running heads/footers pollute lexical ranking. Re-evaluate them
        # across current text and cached raw page blocks on every version.
        repeated_pages: dict[str, set[int]] = {}
        for block in unfiltered_blocks:
            key = normalize_title(block.text)
            if block.page_number is not None and len(key) >= 12:
                repeated_pages.setdefault(key, set()).add(block.page_number)
        repetition_threshold = max(2, math.ceil(page_count * 0.25))
        running_matter = {key for key, pages in repeated_pages.items() if len(pages) >= repetition_threshold}
        blocks = [block for block in unfiltered_blocks if normalize_title(block.text) not in running_matter]
        parseable_pages = [i for i, text in enumerate(page_texts, 1) if len(WORD_RE.findall(text)) >= 12]
        low_text_pages = [i for i, text in enumerate(page_texts, 1) if len(WORD_RE.findall(text)) < 12]
    if page_count == 0:
        status = "empty_pdf"
    elif not parseable_pages:
        status = "low_text"
    elif low_text_pages:
        status = "partial_text"
    else:
        status = "text"
    if ocr_pages:
        status = "ocr_text" if not low_text_pages else "partial_ocr_text"
    return ParsedDocument(title, doi_candidates, page_count, len(parseable_pages), low_text_pages,
                          status, source_type, blocks, ocr_pages, ocr_errors,
                          raw_page_blocks, page_source_sha256, page_layout_sha256, page_section_states,
                          layout_parsed_pages, layout_reused_pages)


def _parse_pdf_with_cache(path: Path, source_type: str, ocr_fallback: bool,
                          page_layout_cache: dict[int, dict[str, Any]]) -> ParsedDocument:
    # Keep older monkeypatched/test parser adapters working during the transition.
    if "page_layout_cache" in inspect.signature(parse_pdf).parameters:
        return parse_pdf(path, source_type, ocr_fallback, page_layout_cache)
    return parse_pdf(path, source_type, ocr_fallback)


def _split_long(text: str, limit: int = MAX_CHUNK_CHARS) -> list[tuple[str, int, int]]:
    if len(text) <= limit:
        return [(text.strip(), 0, len(text))] if text.strip() else []
    out: list[tuple[str, int, int]] = []
    start = 0
    while start < len(text):
        end = min(start + limit, len(text))
        if end < len(text):
            boundary = max(text.rfind("\n", start + limit // 2, end), text.rfind(" ", start + limit // 2, end))
            if boundary > start:
                end = boundary
        raw = text[start:end]
        left_trim = len(raw) - len(raw.lstrip())
        right_trimmed = raw.rstrip()
        segment = right_trimmed.lstrip()
        actual_start = start + left_trim
        actual_end = start + len(right_trimmed)
        if segment:
            out.append((segment, actual_start, actual_end))
        start = max(end, start + 1)
    return out


def parse_markdown(path: Path, source_type: str) -> ParsedDocument:
    text = path.read_text(encoding="utf-8", errors="replace")
    title = path.stem
    sections: list[tuple[str, str]] = []
    current_section = "Document"
    paragraph_lines: list[str] = []

    def flush() -> None:
        nonlocal paragraph_lines
        value = "\n".join(paragraph_lines).strip()
        if value:
            sections.append((current_section, value))
        paragraph_lines = []

    for line in text.splitlines():
        if line.startswith("#"):
            flush()
            heading = line.lstrip("# ").strip()
            if heading and title == path.stem:
                title = heading
            current_section = heading or current_section
        elif not line.strip():
            flush()
        else:
            paragraph_lines.append(line)
    flush()
    blocks = [ParsedBlock(section, None, i, value) for i, (section, value) in enumerate(sections)]
    doi_candidates = sorted({m.rstrip(".,;)").casefold() for m in DOI_RE.findall(text[:250_000])})
    return ParsedDocument(title, doi_candidates, None, None, [], "text", source_type, blocks, [], [])


def _identity(title: str, doi_candidates: list[str]) -> tuple[str, str, str]:
    # DOI is a stronger provisional key only when the front matter yielded exactly one.
    if len(doi_candidates) == 1:
        basis = "doi"
        value = doi_candidates[0]
    else:
        basis = "title_candidate"
        value = normalize_title(title) or title.casefold()
    paper_id = "p_" + hashlib.sha256(f"{basis}:{value}".encode("utf-8")).hexdigest()[:24]
    return paper_id, basis, value


def _ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS collections (
            collection_id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            tenant_id TEXT NOT NULL DEFAULT 'legacy'
        );
        INSERT OR IGNORE INTO collections(collection_id,owner_id) VALUES('local-dev-default','local-dev');
        CREATE TABLE IF NOT EXISTS papers (
            paper_id TEXT PRIMARY KEY,
            title_candidate TEXT NOT NULL,
            identity_basis TEXT NOT NULL,
            identity_value TEXT NOT NULL,
            identity_status TEXT NOT NULL DEFAULT 'provisional'
        );
        CREATE TABLE IF NOT EXISTS paper_versions (
            version_id TEXT PRIMARY KEY,
            paper_id TEXT NOT NULL REFERENCES papers(paper_id),
            collection_id TEXT NOT NULL DEFAULT 'local-dev-default' REFERENCES collections(collection_id),
            sha256 TEXT NOT NULL UNIQUE,
            source_type TEXT NOT NULL,
            file_name TEXT NOT NULL,
            file_size INTEGER NOT NULL,
            page_count INTEGER,
            parseable_pages INTEGER,
            low_text_pages_json TEXT NOT NULL,
            parse_status TEXT NOT NULL,
            doi_candidates_json TEXT NOT NULL,
            ocr_pages_json TEXT NOT NULL DEFAULT '[]',
            ocr_errors_json TEXT NOT NULL DEFAULT '[]',
            parser_version TEXT NOT NULL,
            indexed_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS source_locations (
            location_id INTEGER PRIMARY KEY,
            version_id TEXT NOT NULL REFERENCES paper_versions(version_id) ON DELETE CASCADE,
            root_id TEXT NOT NULL,
            absolute_path TEXT NOT NULL,
            UNIQUE(version_id, absolute_path)
        );
        CREATE TABLE IF NOT EXISTS version_dois (
            version_id TEXT NOT NULL REFERENCES paper_versions(version_id) ON DELETE CASCADE,
            doi TEXT NOT NULL,
            PRIMARY KEY(version_id, doi)
        );
        CREATE TABLE IF NOT EXISTS sections (
            section_id TEXT PRIMARY KEY,
            version_id TEXT NOT NULL REFERENCES paper_versions(version_id) ON DELETE CASCADE,
            title TEXT NOT NULL,
            page_start INTEGER,
            page_end INTEGER,
            ordinal INTEGER NOT NULL,
            parent_text TEXT NOT NULL,
            UNIQUE(version_id, ordinal)
        );
        CREATE TABLE IF NOT EXISTS chunks (
            chunk_id TEXT PRIMARY KEY,
            version_id TEXT NOT NULL REFERENCES paper_versions(version_id) ON DELETE CASCADE,
            section_id TEXT NOT NULL REFERENCES sections(section_id) ON DELETE CASCADE,
            source_type TEXT NOT NULL,
            title TEXT NOT NULL,
            section_title TEXT NOT NULL,
            page_number INTEGER,
            block_index INTEGER NOT NULL,
            piece_index INTEGER NOT NULL,
            char_start INTEGER NOT NULL,
            char_end INTEGER NOT NULL,
            parent_chunk_id TEXT NOT NULL,
            text_origin TEXT NOT NULL DEFAULT 'native_text',
            body TEXT NOT NULL,
            UNIQUE(version_id, page_number, block_index, piece_index)
        );
        CREATE INDEX IF NOT EXISTS idx_versions_paper ON paper_versions(paper_id);
        CREATE INDEX IF NOT EXISTS idx_chunks_version_page ON chunks(version_id, page_number);
        CREATE TABLE IF NOT EXISTS app_metadata (key TEXT PRIMARY KEY,value TEXT NOT NULL);
        INSERT OR IGNORE INTO app_metadata(key,value) VALUES('index_revision','0');
        CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
            chunk_id UNINDEXED, title, section_title, body,
            tokenize='unicode61 remove_diacritics 2'
        );
        """
    )
    collection_columns = {row[1] for row in conn.execute("PRAGMA table_info(collections)")}
    if "tenant_id" not in collection_columns:
        conn.execute("ALTER TABLE collections ADD COLUMN tenant_id TEXT NOT NULL DEFAULT 'legacy'")
    # Expand migration once; keep legacy ownership and seed equivalent owner membership.
    conn.execute("""CREATE TABLE IF NOT EXISTS collection_memberships (
        collection_id TEXT NOT NULL REFERENCES collections(collection_id) ON DELETE CASCADE,
        tenant_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        access_level TEXT NOT NULL CHECK(access_level IN ('owner','editor','reader')),
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY(collection_id,user_id)
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_collection_memberships_tenant_user "
                 "ON collection_memberships(tenant_id,user_id,access_level)")
    acl_version = conn.execute("SELECT value FROM app_metadata WHERE key='acl_schema_version'").fetchone()
    if not acl_version:
        conn.execute("UPDATE collections SET tenant_id=owner_id")
        conn.execute("INSERT INTO app_metadata(key,value) VALUES('acl_schema_version','1')")
    conn.execute("""INSERT OR IGNORE INTO collection_memberships
        (collection_id,tenant_id,user_id,access_level)
        SELECT collection_id,tenant_id,owner_id,'owner' FROM collections""")
    conn.executescript("""
        CREATE TRIGGER IF NOT EXISTS trg_collections_owner_membership_update
        AFTER UPDATE OF owner_id ON collections
        WHEN OLD.owner_id <> NEW.owner_id
        BEGIN
            DELETE FROM collection_memberships
            WHERE collection_id=NEW.collection_id AND user_id=OLD.owner_id AND access_level='owner';
            INSERT INTO collection_memberships(collection_id,tenant_id,user_id,access_level)
            VALUES(NEW.collection_id,NEW.tenant_id,NEW.owner_id,'owner')
            ON CONFLICT(collection_id,user_id) DO UPDATE SET
                tenant_id=excluded.tenant_id,access_level='owner';
        END;
    """)
    version_columns = {row[1] for row in conn.execute("PRAGMA table_info(paper_versions)")}
    if "collection_id" not in version_columns:
        conn.execute("ALTER TABLE paper_versions ADD COLUMN collection_id TEXT NOT NULL DEFAULT 'local-dev-default'")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_versions_collection ON paper_versions(collection_id)")
    if "ocr_pages_json" not in version_columns:
        conn.execute("ALTER TABLE paper_versions ADD COLUMN ocr_pages_json TEXT NOT NULL DEFAULT '[]'")
    if "ocr_errors_json" not in version_columns:
        conn.execute("ALTER TABLE paper_versions ADD COLUMN ocr_errors_json TEXT NOT NULL DEFAULT '[]'")
    if conn.execute("PRAGMA user_version").fetchone()[0] < 2:
        conn.execute("PRAGMA user_version=2")
    chunk_columns = {row[1] for row in conn.execute("PRAGMA table_info(chunks)")}
    if "text_origin" not in chunk_columns:
        conn.execute("ALTER TABLE chunks ADD COLUMN text_origin TEXT NOT NULL DEFAULT 'native_text'")


def _normalized_page_text(blocks: list[ParsedBlock]) -> str:
    return "\n\n".join(unicodedata.normalize("NFKC", block.text).replace("\r\n", "\n").strip()
                      for block in blocks if block.text.strip())


def _content_id(body: str, text_origin: str) -> str:
    digest = hashlib.sha256((text_origin + "\0" + unicodedata.normalize("NFKC", body)).encode("utf-8")).hexdigest()
    return "cc_" + digest


def _migrate_content_schema(conn: sqlite3.Connection) -> None:
    """Add shared content and version mappings atomically; legacy FTS stays authoritative."""
    if conn.execute("PRAGMA user_version").fetchone()[0] >= CONTENT_SCHEMA_VERSION:
        return
    conn.execute("SAVEPOINT pt_content_schema_v5")
    try:
        conn.execute("""CREATE TABLE IF NOT EXISTS chunk_contents (
            content_id TEXT PRIMARY KEY, body_sha256 TEXT NOT NULL, body TEXT NOT NULL,
            text_origin TEXT NOT NULL
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS version_pages (
            version_id TEXT NOT NULL REFERENCES paper_versions(version_id) ON DELETE CASCADE,
            physical_page INTEGER NOT NULL, normalized_text_sha256 TEXT NOT NULL,
            parser_version TEXT NOT NULL, fingerprint_kind TEXT NOT NULL DEFAULT 'parsed_page',
            source_text_sha256 TEXT, layout_sha256 TEXT, section_before TEXT, section_after TEXT, raw_block_count INTEGER,
            PRIMARY KEY(version_id, physical_page)
        )""")
        page_columns = {row[1] for row in conn.execute("PRAGMA table_info(version_pages)")}
        for name in ("source_text_sha256", "layout_sha256", "section_before", "section_after", "raw_block_count"):
            if name not in page_columns:
                conn.execute(f"ALTER TABLE version_pages ADD COLUMN {name} TEXT")
        conn.execute("""CREATE TABLE IF NOT EXISTS version_page_blocks (
            version_id TEXT NOT NULL, physical_page INTEGER NOT NULL, block_ordinal INTEGER NOT NULL,
            section_title TEXT NOT NULL, text TEXT NOT NULL, text_origin TEXT NOT NULL,
            PRIMARY KEY(version_id,physical_page,block_ordinal),
            FOREIGN KEY(version_id,physical_page) REFERENCES version_pages(version_id,physical_page) ON DELETE CASCADE
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS version_chunk_map (
            version_id TEXT NOT NULL REFERENCES paper_versions(version_id) ON DELETE CASCADE,
            chunk_id TEXT NOT NULL REFERENCES chunks(chunk_id) ON DELETE CASCADE,
            physical_page INTEGER, content_id TEXT NOT NULL REFERENCES chunk_contents(content_id),
            PRIMARY KEY(version_id, chunk_id)
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_version_chunk_map_page ON version_chunk_map(version_id,physical_page)")
        columns = {row[1] for row in conn.execute("PRAGMA table_info(chunks)")}
        if "content_id" not in columns:
            conn.execute("ALTER TABLE chunks ADD COLUMN content_id TEXT")
        conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS content_fts USING fts5(content_id UNINDEXED, body, tokenize='unicode61 remove_diacritics 2')")

        for row in conn.execute("SELECT chunk_id,version_id,page_number,body,text_origin FROM chunks ORDER BY chunk_id").fetchall():
            content_id = _content_id(row["body"], row["text_origin"])
            body_sha = hashlib.sha256(unicodedata.normalize("NFKC", row["body"]).encode("utf-8")).hexdigest()
            conn.execute("INSERT OR IGNORE INTO chunk_contents(content_id,body_sha256,body,text_origin) VALUES(?,?,?,?)",
                         (content_id, body_sha, row["body"], row["text_origin"]))
            conn.execute("UPDATE chunks SET content_id=? WHERE chunk_id=?", (content_id, row["chunk_id"]))
            conn.execute("INSERT OR IGNORE INTO version_chunk_map(version_id,chunk_id,physical_page,content_id) VALUES(?,?,?,?)",
                         (row["version_id"], row["chunk_id"], row["page_number"], content_id))
        for row in conn.execute("SELECT content_id,body FROM chunk_contents").fetchall():
            if not conn.execute("SELECT 1 FROM content_fts WHERE content_id=? LIMIT 1", (row["content_id"],)).fetchone():
                conn.execute("INSERT INTO content_fts(content_id,body) VALUES(?,?)", (row["content_id"], row["body"]))

        # Legacy chunks cannot reconstruct discarded PDF text or empty pages. Mark
        # their fingerprints as reconstructed so they never qualify for page reuse.
        versions = conn.execute("SELECT version_id,page_count,parser_version FROM paper_versions").fetchall()
        for version in versions:
            for page in range(1, (version["page_count"] or 0) + 1):
                bodies = [r[0] for r in conn.execute(
                    "SELECT body FROM chunks WHERE version_id=? AND page_number=? ORDER BY block_index,piece_index",
                    (version["version_id"], page))]
                material = "\n\n".join(bodies)
                digest = hashlib.sha256(unicodedata.normalize("NFKC", material).encode("utf-8")).hexdigest()
                conn.execute("INSERT OR IGNORE INTO version_pages(version_id,physical_page,normalized_text_sha256,parser_version,fingerprint_kind) VALUES(?,?,?,?,?)",
                             (version["version_id"], page, digest, version["parser_version"], "legacy_reconstructed"))
        conn.execute(f"PRAGMA user_version={CONTENT_SCHEMA_VERSION}")
        conn.execute("RELEASE SAVEPOINT pt_content_schema_v5")
    except Exception:
        conn.execute("ROLLBACK TO SAVEPOINT pt_content_schema_v5")
        conn.execute("RELEASE SAVEPOINT pt_content_schema_v5")
        raise


def _collect_unreferenced_chunk_contents(conn: sqlite3.Connection) -> None:
    orphan_ids = [row[0] for row in conn.execute(
        "SELECT content_id FROM chunk_contents WHERE NOT EXISTS "
        "(SELECT 1 FROM version_chunk_map m WHERE m.content_id=chunk_contents.content_id)")]
    conn.executemany("DELETE FROM content_fts WHERE content_id=?", ((item,) for item in orphan_ids))
    conn.executemany("DELETE FROM chunk_contents WHERE content_id=?", ((item,) for item in orphan_ids))


def open_database(path: Path, readonly: bool = False) -> sqlite3.Connection:
    if readonly:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    if not readonly:
        _ensure_schema(conn)
        _migrate_content_schema(conn)
    return conn


def _selection_rows(selection_path: Path, source_config_path: Path,
                    allow_stale: bool = False) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    config = yaml.safe_load(source_config_path.read_text(encoding="utf-8"))
    roots = {root["id"]: Path(root["path"]) for root in config.get("roots", [])}
    selected: list[dict[str, Any]] = []
    stale: list[dict[str, str]] = []
    for line_no, line in enumerate(selection_path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        item = json.loads(line)
        if item.get("root_id") not in roots:
            raise ValueError(f"selection 第 {line_no} 行来源目录不存在：{item.get('root_id')}")
        base = roots[item["root_id"]].resolve()
        if item.get("relative_path"):
            candidate = (base / item["relative_path"]).resolve()
            if not candidate.is_relative_to(base):
                raise ValueError(f"selection 第 {line_no} 行路径越出授权源目录")
            candidates = [candidate] if candidate.is_file() and candidate.name == item["file_name"] else []
        else:
            candidates = [p for p in base.rglob(item["file_name"]) if p.is_file()]
        path = next((p for p in candidates if _hash(p) == item["sha256"]), None)
        if path is None:
            if allow_stale:
                stale.append({"file_name": item["file_name"], "issue": "source_missing_or_changed",
                              "details": "来源已删除或哈希变化；请重新生成来源清单"})
                continue
            raise ValueError(f"selection 第 {line_no} 行没有匹配哈希的源文件：{item['file_name']}")
        item["path"] = path.resolve()
        selected.append(item)
    return selected, stale


def _load_page_layout_cache(conn: sqlite3.Connection, item: dict[str, Any]) -> dict[int, dict[str, Any]]:
    previous = conn.execute(
        "SELECT DISTINCT v.version_id,v.parser_version FROM paper_versions v "
        "LEFT JOIN source_locations l ON l.version_id=v.version_id "
        "WHERE v.parser_version=? AND (v.sha256=? OR (l.root_id=? AND l.absolute_path=?)) "
        "ORDER BY CASE WHEN v.sha256=? THEN 0 ELSE 1 END,v.indexed_at DESC LIMIT 1",
        (PARSER_VERSION, item["sha256"], item["root_id"], str(item["path"]), item["sha256"]),
    ).fetchone()
    if not previous:
        return {}
    pages: dict[int, dict[str, Any]] = {}
    for row in conn.execute(
        "SELECT physical_page,source_text_sha256,layout_sha256,section_before,section_after,parser_version,raw_block_count "
        "FROM version_pages WHERE version_id=? AND source_text_sha256 IS NOT NULL AND layout_sha256 IS NOT NULL "
        "AND section_before IS NOT NULL AND section_after IS NOT NULL AND raw_block_count IS NOT NULL",
        (previous["version_id"],),
    ):
        blocks = [dict(block) for block in conn.execute(
            "SELECT section_title,text,text_origin FROM version_page_blocks "
            "WHERE version_id=? AND physical_page=? ORDER BY block_ordinal",
            (previous["version_id"], row["physical_page"]))]
        if len(blocks) != row["raw_block_count"]:
            continue
        pages[row["physical_page"]] = {
            "source_text_sha256": row["source_text_sha256"],
            "layout_sha256": row["layout_sha256"],
            "section_before": row["section_before"], "section_after": row["section_after"],
            "parser_version": row["parser_version"], "raw_block_count": row["raw_block_count"], "blocks": blocks,
        }
    return pages


def _remove_version_content(conn: sqlite3.Connection, version_id: str, *, collect_contents: bool = True) -> None:
    ids = [row[0] for row in conn.execute("SELECT chunk_id FROM chunks WHERE version_id=?", (version_id,))]
    conn.executemany("DELETE FROM chunks_fts WHERE chunk_id=?", ((chunk_id,) for chunk_id in ids))
    conn.execute("DELETE FROM paper_versions WHERE version_id=?", (version_id,))
    if collect_contents:
        _collect_unreferenced_chunk_contents(conn)


def _detach_location(conn: sqlite3.Connection, root_id: str, path: str,
                     keep_sha256: str | None = None, *, defer_content_gc: bool = False) -> bool:
    sql = ("SELECT v.version_id FROM source_locations l JOIN paper_versions v ON v.version_id=l.version_id "
           "WHERE l.root_id=? AND l.absolute_path=?")
    params: tuple[Any, ...] = (root_id, path)
    if keep_sha256 is not None:
        sql += " AND v.sha256<>?"
        params += (keep_sha256,)
    rows = conn.execute(sql, params).fetchall()
    changed = bool(rows)
    for row in rows:
        version_id = row["version_id"]
        conn.execute("DELETE FROM source_locations WHERE version_id=? AND root_id=? AND absolute_path=?",
                     (version_id, root_id, path))
        if not conn.execute("SELECT 1 FROM source_locations WHERE version_id=?", (version_id,)).fetchone():
            paper = conn.execute("SELECT paper_id FROM paper_versions WHERE version_id=?", (version_id,)).fetchone()
            _remove_version_content(conn, version_id, collect_contents=not defer_content_gc)
            if paper and not conn.execute("SELECT 1 FROM paper_versions WHERE paper_id=?", (paper[0],)).fetchone():
                conn.execute("DELETE FROM papers WHERE paper_id=?", (paper[0],))
    return changed


def _snapshot_reusable_pages(conn: sqlite3.Connection, item: dict[str, Any],
                             parsed: ParsedDocument) -> dict[int, list[list[dict[str, Any]]]]:
    """Capture validated old page pieces before version detach; never trust reconstructed fingerprints."""
    old = conn.execute(
        "SELECT v.version_id,v.parser_version FROM source_locations l "
        "JOIN paper_versions v ON v.version_id=l.version_id "
        "WHERE l.root_id=? AND l.absolute_path=? AND v.sha256<>? "
        "ORDER BY v.indexed_at DESC LIMIT 1",
        (item["root_id"], str(item["path"]), item["sha256"]),
    ).fetchone()
    if not old or old["parser_version"] != PARSER_VERSION:
        return {}
    old_fingerprints = {row["physical_page"]: (row["normalized_text_sha256"], row["layout_sha256"])
                        for row in conn.execute(
        "SELECT physical_page,normalized_text_sha256,layout_sha256 FROM version_pages "
        "WHERE version_id=? AND parser_version=? AND fingerprint_kind='parsed_page'",
        (old["version_id"], PARSER_VERSION))}
    current_blocks: dict[int, list[ParsedBlock]] = {}
    for block in parsed.blocks:
        if block.page_number is not None:
            current_blocks.setdefault(block.page_number, []).append(block)
    reusable: dict[int, list[list[dict[str, Any]]]] = {}
    for page_number in range(1, (parsed.page_count or 0) + 1):
        blocks = current_blocks.get(page_number, [])
        page_text = _normalized_page_text(blocks)
        page_sha = hashlib.sha256(page_text.encode("utf-8")).hexdigest()
        old_page_fingerprint = old_fingerprints.get(page_number)
        layout_sha = (parsed.page_layout_sha256 or {}).get(page_number)
        if old_page_fingerprint != (page_sha, layout_sha):
            continue
        old_rows = conn.execute(
            "SELECT block_index,piece_index,char_start,char_end,body,text_origin FROM chunks "
            "WHERE version_id=? AND page_number=? ORDER BY block_index,piece_index",
            (old["version_id"], page_number)).fetchall()
        groups: list[list[dict[str, Any]]] = []
        last_block = None
        for row in old_rows:
            if row["block_index"] != last_block:
                groups.append([])
                last_block = row["block_index"]
            groups[-1].append({key: row[key] for key in
                               ("piece_index", "char_start", "char_end", "body", "text_origin")})
        if len(groups) != len(blocks):
            continue
        valid = True
        for block, pieces in zip(blocks, groups):
            if not pieces or any(
                piece["piece_index"] != index or piece["text_origin"] != block.text_origin
                or piece["char_start"] < 0 or piece["char_end"] > len(block.text)
                or block.text[piece["char_start"]:piece["char_end"]] != piece["body"]
                for index, piece in enumerate(pieces)
            ):
                valid = False
                break
        if valid:
            reusable[page_number] = groups
    return reusable


def _insert_document(conn: sqlite3.Connection, item: dict[str, Any], parsed: ParsedDocument,
                     reusable_pages: dict[int, list[list[dict[str, Any]]]] | None = None) -> dict[str, int]:
    path: Path = item["path"]
    sha256 = item["sha256"]
    version_id = "v_" + sha256
    paper_id, identity_basis, identity_value = _identity(parsed.title, parsed.doi_candidates)
    conn.execute(
        "INSERT INTO papers(paper_id,title_candidate,identity_basis,identity_value,identity_status) VALUES(?,?,?,?,?) "
        "ON CONFLICT(paper_id) DO UPDATE SET title_candidate=excluded.title_candidate",
        (paper_id, parsed.title, identity_basis, identity_value, "provisional"),
    )
    existing = conn.execute("SELECT parser_version,collection_id FROM paper_versions WHERE sha256=?",
                             (sha256,)).fetchone()
    if existing and existing["parser_version"] == PARSER_VERSION:
        conn.execute("INSERT OR IGNORE INTO source_locations(version_id,root_id,absolute_path) VALUES(?,?,?)",
                     (version_id, item["root_id"], str(path)))
        return {"added": 0, "duplicate": 1, "sections": 0, "chunks": 0,
                "reused_pages": 0, "reparsed_pages": 0}
    if existing:
        _remove_version_content(conn, version_id)
    collection_id = (existing["collection_id"] if existing else
                     item.get("collection_id", "local-dev-default"))
    stat = path.stat()
    conn.execute(
        "INSERT OR REPLACE INTO paper_versions(version_id,paper_id,collection_id,sha256,source_type,file_name,file_size,page_count,parseable_pages,low_text_pages_json,parse_status,doi_candidates_json,ocr_pages_json,ocr_errors_json,parser_version,indexed_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (version_id, paper_id, collection_id, sha256, item["source_type"], path.name, stat.st_size,
         parsed.page_count, parsed.parseable_pages, json.dumps(parsed.low_text_pages), parsed.parse_status,
         json.dumps(parsed.doi_candidates), json.dumps(parsed.ocr_pages), json.dumps(parsed.ocr_errors),
         PARSER_VERSION, datetime.now(timezone.utc).isoformat()),
    )
    conn.execute("INSERT OR IGNORE INTO source_locations(version_id,root_id,absolute_path) VALUES(?,?,?)",
                 (version_id, item["root_id"], str(path)))
    conn.executemany("INSERT OR IGNORE INTO version_dois(version_id,doi) VALUES(?,?)",
                     ((version_id, doi) for doi in parsed.doi_candidates))
    blocks_by_page: dict[int, list[ParsedBlock]] = {}
    for block in parsed.blocks:
        if block.page_number is not None:
            blocks_by_page.setdefault(block.page_number, []).append(block)
    for page_number in range(1, (parsed.page_count or 0) + 1):
        page_text = _normalized_page_text(blocks_by_page.get(page_number, []))
        page_sha = hashlib.sha256(page_text.encode("utf-8")).hexdigest()
        section_before, section_after = (parsed.page_section_states or {}).get(
            page_number, (None, None))
        source_sha = (parsed.page_source_sha256 or {}).get(page_number)
        conn.execute("INSERT INTO version_pages(version_id,physical_page,normalized_text_sha256,parser_version,fingerprint_kind,source_text_sha256,layout_sha256,section_before,section_after,raw_block_count) "
                     "VALUES(?,?,?,?,?,?,?,?,?,?)",
                     (version_id, page_number, page_sha, PARSER_VERSION, "parsed_page",
                      source_sha, (parsed.page_layout_sha256 or {}).get(page_number), section_before, section_after,
                      len((parsed.raw_page_blocks or {}).get(page_number, []))))
        page_blocks = (parsed.raw_page_blocks or {}).get(page_number, [])
        conn.executemany(
            "INSERT INTO version_page_blocks(version_id,physical_page,block_ordinal,section_title,text,text_origin) "
            "VALUES(?,?,?,?,?,?)",
            ((version_id, page_number, ordinal, block.section_title, block.text, block.text_origin)
             for ordinal, block in enumerate(page_blocks)))
    section_groups: list[dict[str, Any]] = []
    by_key: dict[str, dict[str, Any]] = {}
    for block in parsed.blocks:
        group = by_key.get(block.section_title)
        if group is None:
            group = {"title": block.section_title, "pages": [], "texts": [], "blocks": []}
            by_key[block.section_title] = group
            section_groups.append(group)
        if block.page_number is not None:
            group["pages"].append(block.page_number)
        group["texts"].append(block.text)
        group["blocks"].append(block)
    section_id_by_title: dict[str, str] = {}
    for ordinal, section in enumerate(section_groups):
        section_id = hashlib.sha256(f"{version_id}|{PARSER_VERSION}|section|{ordinal}|{section['title']}".encode("utf-8")).hexdigest()
        section_id_by_title[section["title"]] = section_id
        pages = section["pages"]
        conn.execute("INSERT INTO sections(section_id,version_id,title,page_start,page_end,ordinal,parent_text) VALUES(?,?,?,?,?,?,?)",
                     (section_id, version_id, section["title"], min(pages) if pages else None,
                      max(pages) if pages else None, ordinal, "\n\n".join(section["texts"])))
    child_count = 0
    page_block_ordinals: dict[int, int] = {}
    reusable_pages = reusable_pages if reusable_pages is not None else item.get("reusable_pages", {})
    for block in parsed.blocks:
        section_id = section_id_by_title[block.section_title]
        page_ordinal = page_block_ordinals.get(block.page_number, 0)
        page_block_ordinals[block.page_number] = page_ordinal + 1
        page_groups = reusable_pages.get(block.page_number, [])
        if page_ordinal < len(page_groups):
            pieces = [(part["body"], part["char_start"], part["char_end"]) for part in page_groups[page_ordinal]]
        else:
            pieces = _split_long(block.text)
        parent_id = hashlib.sha256(f"{version_id}|{PARSER_VERSION}|parent|{block.page_number}|{block.block_index}".encode("utf-8")).hexdigest()
        for piece_index, (body, start, end) in enumerate(pieces):
            chunk_id = hashlib.sha256(f"{version_id}|{PARSER_VERSION}|chunk|{block.page_number}|{block.block_index}|{piece_index}".encode("utf-8")).hexdigest()
            content_id = _content_id(body, block.text_origin)
            body_sha = hashlib.sha256(unicodedata.normalize("NFKC", body).encode("utf-8")).hexdigest()
            is_new_content = conn.execute("SELECT 1 FROM chunk_contents WHERE content_id=?", (content_id,)).fetchone() is None
            conn.execute("INSERT OR IGNORE INTO chunk_contents(content_id,body_sha256,body,text_origin) VALUES(?,?,?,?)",
                         (content_id, body_sha, body, block.text_origin))
            if is_new_content:
                conn.execute("INSERT INTO content_fts(content_id,body) VALUES(?,?)", (content_id, body))
            conn.execute(
                "INSERT INTO chunks(chunk_id,version_id,section_id,source_type,title,section_title,page_number,block_index,piece_index,char_start,char_end,parent_chunk_id,text_origin,body,content_id) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (chunk_id, version_id, section_id, item["source_type"], parsed.title, block.section_title,
                 block.page_number, block.block_index, piece_index, start, end, parent_id, block.text_origin, body, content_id),
            )
            conn.execute("INSERT INTO version_chunk_map(version_id,chunk_id,physical_page,content_id) VALUES(?,?,?,?)",
                         (version_id, chunk_id, block.page_number, content_id))
            conn.execute("INSERT INTO chunks_fts(chunk_id,title,section_title,body) VALUES(?,?,?,?)",
                         (chunk_id, parsed.title, block.section_title, body))
            child_count += 1
    reused_page_count = len(reusable_pages)
    return {"added": 1, "duplicate": 0, "sections": len(section_groups), "chunks": child_count,
            "reused_pages": reused_page_count,
            "reparsed_pages": max(0, (parsed.page_count or 0) - reused_page_count)}


def _current_version_for_sha(conn: sqlite3.Connection, sha256: str) -> sqlite3.Row | None:
    row = conn.execute("SELECT version_id,parser_version FROM paper_versions WHERE sha256=?",
                       (sha256,)).fetchone()
    return row if row and row["parser_version"] == PARSER_VERSION else None


def _attach_existing_location(conn: sqlite3.Connection, item: dict[str, Any]) -> bool | None:
    version = _current_version_for_sha(conn, item["sha256"])
    if not version:
        return None
    cursor = conn.execute(
        "INSERT OR IGNORE INTO source_locations(version_id,root_id,absolute_path) VALUES(?,?,?)",
        (version["version_id"], item["root_id"], str(item["path"])))
    return cursor.rowcount > 0


def index_selection(database: Path, sources: Path, selection: Path, ocr_fallback: bool = False,
                    progress_callback: Any | None = None, reconcile: bool = False) -> dict[str, Any]:
    started = time.perf_counter()
    selected, stale_issues = _selection_rows(selection, sources, allow_stale=reconcile)
    conn = open_database(database)
    totals = {"selected": len(selected), "added": 0, "duplicates": 0, "sections": 0, "chunks": 0,
              "low_text_documents": 0, "reused_pages": 0, "reparsed_pages": 0,
              "extracted_pages": 0, "layout_parsed_pages": 0, "layout_reused_pages": 0}
    issues: list[dict[str, str]] = list(stale_issues)
    seen_sha: set[str] = set()
    locations_changed = False
    deferred_progress: list[tuple[int, int, str]] = []
    try:
        parsed_batch: dict[str, ParsedDocument] = {}
        if reconcile:
            # Parse the full batch before detaching any prior source locations.
            # A parse failure must leave the published index untouched.
            for item in selected:
                if item["sha256"] in parsed_batch:
                    continue
                if _current_version_for_sha(conn, item["sha256"]):
                    continue
                page_layout_cache = _load_page_layout_cache(conn, item) if item["kind"] == "pdf" else None
                parsed_batch[item["sha256"]] = (
                        _parse_pdf_with_cache(item["path"], item["source_type"], ocr_fallback, page_layout_cache)
                    if item["kind"] == "pdf" else parse_markdown(item["path"], item["source_type"]))
        if reconcile:
            config = yaml.safe_load(sources.read_text(encoding="utf-8"))
            root_ids = [root["id"] for root in config.get("roots", [])]
            selected_paths = {(item["root_id"], str(item["path"])) for item in selected}
            # Reconciliation publishes one consistent corpus snapshot. Keep source
            # detachment, document/FTS writes, and revision update in one transaction.
            conn.execute("BEGIN")
            for item in selected:
                locations = conn.execute(
                    "SELECT DISTINCT v.collection_id FROM source_locations l "
                    "JOIN paper_versions v ON v.version_id=l.version_id "
                    "WHERE l.root_id=? AND l.absolute_path=?",
                    (item["root_id"], str(item["path"])),
                ).fetchall()
                collection_ids = {row[0] for row in locations}
                if len(collection_ids) > 1:
                    raise ValueError("cannot reconcile source path with conflicting collection ACLs")
                if collection_ids:
                    item["collection_id"] = next(iter(collection_ids))
                if item["sha256"] in parsed_batch:
                    item["reusable_pages"] = _snapshot_reusable_pages(
                        conn, item, parsed_batch[item["sha256"]])
            totals["extracted_pages"] = sum(parsed.page_count or 0 for parsed in parsed_batch.values())
            totals["layout_parsed_pages"] = sum(parsed.layout_parsed_pages for parsed in parsed_batch.values())
            totals["layout_reused_pages"] = sum(parsed.layout_reused_pages for parsed in parsed_batch.values())
            for root_id in root_ids:
                existing_paths = [row[0] for row in conn.execute(
                    "SELECT absolute_path FROM source_locations WHERE root_id=?", (root_id,))]
                for old_path in existing_paths:
                    if (root_id, old_path) not in selected_paths:
                        locations_changed |= _detach_location(conn, root_id, old_path)
        for item_number, item in enumerate(selected, 1):
            if item["sha256"] in seen_sha:
                attached = _attach_existing_location(conn, item)
                totals["duplicates"] += 1
                locations_changed |= bool(attached)
                if progress_callback:
                    if reconcile:
                        deferred_progress.append((item_number, len(selected), item["file_name"]))
                    else:
                        progress_callback(item_number, len(selected), item["file_name"])
                continue
            seen_sha.add(item["sha256"])
            try:
                if reconcile and item["sha256"] not in parsed_batch:
                    with conn:
                        attached = _attach_existing_location(conn, item)
                    locations_changed |= bool(attached)
                    totals["duplicates"] += 1
                    if progress_callback:
                        deferred_progress.append((item_number, len(selected), item["file_name"]))
                    continue
                if not reconcile:
                    with conn:
                        attached = _attach_existing_location(conn, item)
                    if attached is not None:
                        locations_changed |= attached
                        totals["duplicates"] += 1
                        if progress_callback:
                            progress_callback(item_number, len(selected), item["file_name"])
                        continue
                if reconcile:
                    parsed = parsed_batch[item["sha256"]]
                else:
                    page_layout_cache = _load_page_layout_cache(conn, item) if item["kind"] == "pdf" else None
                    parsed = (_parse_pdf_with_cache(item["path"], item["source_type"], ocr_fallback, page_layout_cache)
                              if item["kind"] == "pdf" else parse_markdown(item["path"], item["source_type"]))
                if reconcile:
                    locations_changed |= _detach_location(conn, item["root_id"], str(item["path"]),
                                                          item["sha256"], defer_content_gc=True)
                    counts = _insert_document(conn, item, parsed)
                else:
                    with conn:
                        reusable_pages = _snapshot_reusable_pages(conn, item, parsed)
                        item["reusable_pages"] = reusable_pages
                        document_locations_changed = _detach_location(
                            conn, item["root_id"], str(item["path"]),
                            item["sha256"], defer_content_gc=True)
                        counts = _insert_document(conn, item, parsed)
                        _collect_unreferenced_chunk_contents(conn)
                    locations_changed |= document_locations_changed
                totals["extracted_pages"] += 0 if reconcile else (parsed.page_count or 0)
                if not reconcile:
                    totals["layout_parsed_pages"] += parsed.layout_parsed_pages
                    totals["layout_reused_pages"] += parsed.layout_reused_pages
                totals["reused_pages"] += counts["reused_pages"]
                totals["reparsed_pages"] += counts["reparsed_pages"]
                totals["added"] += counts["added"]
                totals["duplicates"] += counts["duplicate"]
                totals["sections"] += counts["sections"]
                totals["chunks"] += counts["chunks"]
                if parsed.low_text_pages:
                    totals["low_text_documents"] += 1
                    issues.append({"file_name": item["file_name"], "issue": "low_text_pages", "pages": ",".join(map(str, parsed.low_text_pages))})
                if parsed.ocr_errors:
                    issues.append({"file_name": item["file_name"], "issue": "ocr_errors", "details": " | ".join(parsed.ocr_errors)})
                if parsed.ocr_pages:
                    issues.append({"file_name": item["file_name"], "issue": "ocr_derived_pages", "pages": ",".join(map(str, parsed.ocr_pages))})
            except Exception as exc:
                if reconcile:
                    raise
                issues.append({"file_name": item["file_name"], "issue": f"{type(exc).__name__}: {exc}"})
            if progress_callback:
                if reconcile:
                    deferred_progress.append((item_number, len(selected), item["file_name"]))
                else:
                    progress_callback(item_number, len(selected), item["file_name"])
        if reconcile:
            _collect_unreferenced_chunk_contents(conn)
            if totals["added"] or locations_changed:
                conn.execute("UPDATE app_metadata SET value=CAST(value AS INTEGER)+1 WHERE key='index_revision'")
            conn.commit()
        else:
            conn.commit()
            if totals["added"] or locations_changed:
                conn.execute("UPDATE app_metadata SET value=CAST(value AS INTEGER)+1 WHERE key='index_revision'")
                conn.commit()
        # The job callback writes progress through a second SQLite connection.
        # Defer it until the corpus transaction releases its write lock.
        if reconcile and progress_callback:
            for progress in deferred_progress:
                progress_callback(*progress)
    finally:
        conn.close()
    totals["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 3)
    totals["issues"] = issues
    return totals


def _query_terms(query: str) -> list[str]:
    terms = WORD_RE.findall(unicodedata.normalize("NFKC", query).casefold())
    seen: set[str] = set()
    return [term for term in terms if term not in seen and not seen.add(term)]


def search_or(database: Path, query: str, limit: int = 5, source_type: str | None = None,
              readonly: bool = True, principal_id: str = "local-dev",
              principal_tenant_id: str | None = None) -> list[dict[str, Any]]:
    """Return lexical candidates matching any query token, ordered by FTS5 BM25."""
    if limit <= 0:
        return []
    terms = _query_terms(query)
    if not terms:
        return []
    fallback_terms = [('"' + term.replace('"', '""') + '"*'
                       if term.isascii() and term.isalpha() and len(term) >= 4 else
                       '"' + term.replace('"', '""') + '"') for term in terms]
    or_query = "body : (" + " OR ".join(fallback_terms) + ")"
    conn = open_database(database, readonly=readonly)
    try:
        sql = (
            "SELECT c.chunk_id,c.version_id,c.source_type,c.title,c.section_title,c.page_number,c.text_origin,c.body,"
            "p.paper_id,v.sha256,v.parse_status,l.absolute_path,"
            "bm25(chunks_fts,0,4.0,2.0,1.0) AS bm25_score "
            "FROM chunks_fts JOIN chunks c ON c.chunk_id=chunks_fts.chunk_id "
            "JOIN paper_versions v ON v.version_id=c.version_id JOIN collections col ON col.collection_id=v.collection_id "
            "JOIN papers p ON p.paper_id=v.paper_id "
            "JOIN source_locations l ON l.version_id=v.version_id "
            "WHERE chunks_fts MATCH ? AND " + collection_read_predicate("col"))
        params: list[Any] = [or_query, *collection_read_params(principal_id, principal_tenant_id)]
        if source_type:
            sql += " AND c.source_type=?"
            params.append(source_type)
        sql += " ORDER BY bm25_score LIMIT ?"
        params.append(max(1, limit) * 4)
        rows = conn.execute(sql, params).fetchall()
        results = []
        seen: set[tuple[str, int | None, str]] = set()
        for row in rows:
            identity = (row["sha256"], row["page_number"], row["body"])
            if identity in seen:
                continue
            seen.add(identity)
            results.append({
                "paper_id": row["paper_id"], "version_id": row["version_id"],
                "sha256": row["sha256"], "source_type": row["source_type"],
                "title": row["title"], "section": row["section_title"],
                "pdf_page": row["page_number"], "path": row["absolute_path"],
                "parse_status": row["parse_status"], "text_origin": row["text_origin"],
                "rank_score": -float(row["bm25_score"]), "text": row["body"],
                "chunk_id": row["chunk_id"],
            })
            if len(results) >= limit:
                break
        return results
    finally:
        conn.close()


def search_content_shadow(database: Path, query: str, limit: int = 5,
                          source_type: str | None = None,
                          principal_id: str = "local-dev",
                          principal_tenant_id: str | None = None) -> list[dict[str, Any]]:
    """Read additive content FTS through version mappings; legacy search remains active."""
    if limit <= 0:
        return []
    terms = _query_terms(query)
    if not terms:
        return []
    fts_terms = [('"' + term.replace('"', '""') + '"*'
                  if term.isascii() and term.isalpha() and len(term) >= 4 else
                  '"' + term.replace('"', '""') + '"') for term in terms]
    match_query = "body : (" + " OR ".join(fts_terms) + ")"
    conn = open_database(database, readonly=True)
    try:
        sql = (
            "SELECT c.chunk_id,c.version_id,c.source_type,c.title,c.section_title,c.page_number,c.text_origin,c.body,"
            "p.paper_id,v.sha256,v.parse_status,l.absolute_path,bm25(content_fts,0,1.0) AS shadow_score "
            "FROM content_fts JOIN chunk_contents cc ON cc.content_id=content_fts.content_id "
            "JOIN version_chunk_map m ON m.content_id=cc.content_id "
            "JOIN chunks c ON c.chunk_id=m.chunk_id AND c.version_id=m.version_id "
            "JOIN paper_versions v ON v.version_id=m.version_id JOIN collections col ON col.collection_id=v.collection_id "
            "JOIN papers p ON p.paper_id=v.paper_id "
            "JOIN source_locations l ON l.version_id=v.version_id "
            "WHERE content_fts MATCH ? AND " + collection_read_predicate("col"))
        params: list[Any] = [match_query, *collection_read_params(principal_id, principal_tenant_id)]
        if source_type:
            sql += " AND c.source_type=?"
            params.append(source_type)
        sql += " ORDER BY shadow_score,c.chunk_id LIMIT ?"
        params.append(max(1, limit) * 4)
        rows = conn.execute(sql, params).fetchall()
        results: list[dict[str, Any]] = []
        seen: set[tuple[str, int | None, str]] = set()
        for row in rows:
            identity = (row["sha256"], row["page_number"], row["body"])
            if identity in seen:
                continue
            seen.add(identity)
            results.append({
                "paper_id": row["paper_id"], "version_id": row["version_id"], "sha256": row["sha256"],
                "source_type": row["source_type"], "title": row["title"], "section": row["section_title"],
                "pdf_page": row["page_number"], "path": row["absolute_path"],
                "parse_status": row["parse_status"], "text_origin": row["text_origin"],
                "rank_score": -float(row["shadow_score"]), "text": row["body"], "chunk_id": row["chunk_id"],
            })
            if len(results) >= limit:
                break
        return results
    finally:
        conn.close()


def search(database: Path, query: str, limit: int = 5, source_type: str | None = None,
           readonly: bool = True, principal_id: str = "local-dev",
           principal_tenant_id: str | None = None) -> list[dict[str, Any]]:
    if limit <= 0:
        return []
    terms = _query_terms(query)
    if not terms:
        return []
    doi_match = DOI_RE.search(query)
    if doi_match:
        exact_doi = doi_match.group(0).rstrip(".,;)").casefold()
        conn = open_database(database, readonly=readonly)
        try:
            sql = (
                "SELECT c.chunk_id,c.version_id,c.source_type,c.title,c.section_title,c.page_number,c.text_origin,c.body,"
                "p.paper_id,v.sha256,v.parse_status,l.absolute_path FROM version_dois d "
                "JOIN paper_versions v ON v.version_id=d.version_id JOIN collections col ON col.collection_id=v.collection_id "
                "JOIN papers p ON p.paper_id=v.paper_id "
                "JOIN chunks c ON c.version_id=v.version_id JOIN source_locations l ON l.version_id=v.version_id "
                "WHERE d.doi=? AND " + collection_read_predicate("col")
            )
            params: list[Any] = [exact_doi, *collection_read_params(principal_id, principal_tenant_id)]
            if source_type:
                sql += " AND c.source_type=?"
                params.append(source_type)
            sql += " ORDER BY COALESCE(c.page_number,0),c.block_index,c.piece_index LIMIT ?"
            params.append(max(1, limit) * 4)
            rows = conn.execute(sql, params).fetchall()
            return [{
                "paper_id": row["paper_id"], "version_id": row["version_id"], "sha256": row["sha256"],
                "source_type": row["source_type"], "title": row["title"], "section": row["section_title"],
                "pdf_page": row["page_number"], "path": row["absolute_path"], "parse_status": row["parse_status"], "text_origin": row["text_origin"],
                "rank_score": 1.0, "text": row["body"], "chunk_id": row["chunk_id"],
            } for row in rows[:limit]]
        finally:
            conn.close()
    quoted_terms = ['"' + term.replace('"', '""') + '"' for term in terms]
    and_query = "body : (" + " AND ".join(quoted_terms) + ")"
    fallback_terms = [('"' + term.replace('"', '""') + '"*'
                       if term.isascii() and term.isalpha() and len(term) >= 4 else
                       '"' + term.replace('"', '""') + '"') for term in terms]
    or_query = "body : (" + " OR ".join(fallback_terms) + ")"
    conn = open_database(database, readonly=readonly)
    try:
        sql = (
            "SELECT c.chunk_id,c.version_id,c.source_type,c.title,c.section_title,c.page_number,c.text_origin,c.body,"
            "p.paper_id,p.title_candidate,v.sha256,v.parse_status,l.absolute_path,"
            "bm25(chunks_fts,0,4.0,2.0,1.0) AS bm25_score "
            "FROM chunks_fts JOIN chunks c ON c.chunk_id=chunks_fts.chunk_id "
            "JOIN paper_versions v ON v.version_id=c.version_id JOIN collections col ON col.collection_id=v.collection_id "
            "JOIN papers p ON p.paper_id=v.paper_id "
            "JOIN source_locations l ON l.version_id=v.version_id "
            "WHERE chunks_fts MATCH ? AND " + collection_read_predicate("col")
        )
        params: list[Any] = [and_query, *collection_read_params(principal_id, principal_tenant_id)]
        filtered_sql = sql
        if source_type:
            filtered_sql += " AND c.source_type=?"
            params.append(source_type)
        filtered_sql += " ORDER BY bm25_score LIMIT ?"
        params.append(max(1, limit) * 4)
        rows = conn.execute(filtered_sql, params).fetchall()
        if not rows and len(terms) > 1:
            fallback_params: list[Any] = [or_query, *collection_read_params(principal_id, principal_tenant_id)]
            if source_type:
                fallback_params.append(source_type)
            fallback_params.append(max(1, limit) * 4)
            rows = conn.execute(filtered_sql, fallback_params).fetchall()
        # A query containing only a document title should still find its first pages.
        if not rows:
            title_terms = [f"%{term}%" for term in terms]
            title_filter = " AND ".join("lower(p.title_candidate) LIKE ?" for _ in title_terms)
            title_sql = (
                "SELECT c.chunk_id,c.version_id,c.source_type,c.title,c.section_title,c.page_number,c.text_origin,c.body,"
                "p.paper_id,p.title_candidate,v.sha256,v.parse_status,l.absolute_path "
                "FROM paper_versions v JOIN collections col ON col.collection_id=v.collection_id "
                "JOIN papers p ON p.paper_id=v.paper_id "
                "JOIN chunks c ON c.version_id=v.version_id JOIN source_locations l ON l.version_id=v.version_id "
                f"WHERE {title_filter} AND " + collection_read_predicate("col")
            )
            title_params: list[Any] = [*title_terms, *collection_read_params(principal_id, principal_tenant_id)]
            if source_type:
                title_sql += " AND c.source_type=?"
                title_params.append(source_type)
            title_sql += " ORDER BY COALESCE(c.page_number,0),c.block_index,c.piece_index LIMIT ?"
            title_params.append(max(1, limit) * 4)
            title_rows = conn.execute(title_sql, title_params).fetchall()
            title_results = [{
                "paper_id": row["paper_id"], "version_id": row["version_id"], "sha256": row["sha256"],
                "source_type": row["source_type"], "title": row["title"], "section": row["section_title"],
                "pdf_page": row["page_number"], "path": row["absolute_path"], "parse_status": row["parse_status"], "text_origin": row["text_origin"],
                "rank_score": 1.0, "text": row["body"], "chunk_id": row["chunk_id"],
            } for row in title_rows]
            return title_results[:limit]
        results: list[dict[str, Any]] = []
        seen: set[tuple[str, int | None, str]] = set()
        for row in rows:
            identity = (row["sha256"], row["page_number"], row["body"])
            if identity in seen:
                continue
            seen.add(identity)
            results.append({
                "paper_id": row["paper_id"], "version_id": row["version_id"], "sha256": row["sha256"],
                "source_type": row["source_type"], "title": row["title"], "section": row["section_title"],
                "pdf_page": row["page_number"], "path": row["absolute_path"], "parse_status": row["parse_status"],
                "text_origin": row["text_origin"], "rank_score": -float(row["bm25_score"]), "text": row["body"], "chunk_id": row["chunk_id"],
            })
            if len(results) >= limit:
                break
        return results
    finally:
        conn.close()


def inspect_document(database: Path, identifier: str) -> dict[str, Any] | None:
    conn = open_database(database)
    try:
        row = conn.execute(
            "SELECT v.*,p.paper_id,p.title_candidate,p.identity_basis,p.identity_status "
            "FROM paper_versions v JOIN papers p ON p.paper_id=v.paper_id "
            "WHERE v.sha256 LIKE ? OR v.version_id LIKE ? OR p.paper_id LIKE ? LIMIT 1",
            (identifier + "%", identifier + "%", identifier + "%"),
        ).fetchone()
        if row is None:
            return None
        locations = [dict(r) for r in conn.execute("SELECT root_id,absolute_path FROM source_locations WHERE version_id=? ORDER BY root_id,absolute_path", (row["version_id"],))]
        sections = [dict(r) for r in conn.execute("SELECT title,page_start,page_end,ordinal FROM sections WHERE version_id=? ORDER BY ordinal", (row["version_id"],))]
        counts = conn.execute("SELECT COUNT(*) AS chunks FROM chunks WHERE version_id=?", (row["version_id"],)).fetchone()
        result = dict(row)
        result["low_text_pages"] = json.loads(result.pop("low_text_pages_json"))
        result["doi_candidates"] = json.loads(result.pop("doi_candidates_json"))
        result["ocr_pages"] = json.loads(result.pop("ocr_pages_json"))
        result["ocr_errors"] = json.loads(result.pop("ocr_errors_json"))
        result["locations"] = locations
        result["sections"] = sections
        result["chunk_count"] = counts["chunks"]
        return result
    finally:
        conn.close()


def database_summary(database: Path) -> dict[str, Any]:
    conn = open_database(database)
    try:
        docs = conn.execute("SELECT COUNT(*) FROM paper_versions").fetchone()[0]
        chunks = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        notes = conn.execute("SELECT COUNT(*) FROM paper_versions WHERE source_type='reading_note'").fetchone()[0]
        locations = conn.execute("SELECT COUNT(*) FROM source_locations").fetchone()[0]
        return {"documents": docs, "chunks": chunks, "reading_notes": notes, "source_locations": locations}
    finally:
        conn.close()
