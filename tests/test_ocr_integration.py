"""Real engine integration on a raster-only synthetic page."""
import hashlib
import os
from pathlib import Path

import pymupdf
import pytest

from papertrail.qa import _validate_chunk_quote
from papertrail.s1_index import parse_pdf


@pytest.mark.parametrize("long_page", [False, True])
def test_raster_page_ocr_recovers_words_without_native_citation(tmp_path, long_page):
    if not (Path(os.environ.get("TESSDATA_PREFIX", "")) / "eng.traineddata").is_file():
        pytest.skip("set TESSDATA_PREFIX to a directory with eng.traineddata")
    source = tmp_path / "synthetic-scan.pdf"
    with pymupdf.open() as text_doc:
        page = text_doc.new_page()
        page.insert_text((60, 140), "The calibration score was 73 units.", fontsize=22)
        page.insert_text((60, 190), "Synthetic optical measurement.", fontsize=22)
        if long_page:
            page.insert_text((60, 240), "The independent reading confirms stable output.", fontsize=18)
        png = page.get_pixmap(matrix=pymupdf.Matrix(2, 2)).tobytes("png")
    with pymupdf.open() as scan:
        page = scan.new_page()
        page.insert_image(page.rect, stream=png)
        scan.save(source)
    native = parse_pdf(source, "original_pdf")
    assert not native.blocks
    result = parse_pdf(source, "original_pdf", ocr_fallback=True)
    if not long_page:
        assert not result.ocr_pages and not result.ocr_errors and not result.blocks
        return
    assert result.ocr_pages == [1] and not result.ocr_errors, result.ocr_errors
    assert result.blocks and all(b.text_origin == "ocr_derived" for b in result.blocks)
    assert "73 units" in " ".join(b.text for b in result.blocks)
    assert not _validate_chunk_quote({"text_origin": "ocr_derived", "text": "73 units",
                                      "path": str(source), "pdf_page": 1, "sha256": hashlib.sha256(source.read_bytes()).hexdigest()},
                                     "73 units", {})
