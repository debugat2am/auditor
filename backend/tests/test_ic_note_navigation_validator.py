"""Office-free tests for the IC Note PDF navigation validator (validate_ic_note_pdf_navigation).

Moved verbatim from test_phase4_exports.py. They use synthetic page texts and bookmarks only, so they run on any
host without Microsoft Office or LibreOffice: stale TOC placeholder, wrong bookmark page, TOC entry missing its
page number, unevaluated or wrong "Page i of N" footer, and missing running header.
"""

from __future__ import annotations


def test_ic_note_navigation_validator_never_passes_stale_or_wrong_pdf() -> None:
    """Office-free unit test: the measured validator must report failure for stale/incorrect PDFs."""
    from app.services.docx_note_exporter import (
        SECTION_TITLES,
        TOC_FIELD_PLACEHOLDER,
        validate_ic_note_pdf_navigation,
    )

    hdr = "AUditor IC Note Draft · Synthetic (deal-x) · v1.0"
    pages_n = 4
    good_bookmarks = [[1, title, 3 if i < 5 else 4] for i, title in enumerate(SECTION_TITLES)]
    toc_lines = " ".join(f"{t}{'.' * 20}{3 if i < 5 else 4}" for i, t in enumerate(SECTION_TITLES))
    good_pages = [
        f"{hdr} cover Page 1 of {pages_n}",
        f"{hdr} TABLE OF CONTENTS {toc_lines} Page 2 of {pages_n}",
        f"{hdr} body Page 3 of {pages_n}",
        f"{hdr} body Page 4 of {pages_n}",
    ]
    ok = validate_ic_note_pdf_navigation(good_pages, good_bookmarks)
    assert ok["toc_updated"] is True and ok["headers_footers_updated"] is True and ok["issues"] == []
    assert ok["toc_entries_verified"] == 10

    # Stale TOC: cached placeholder instead of entries (plain `soffice --convert-to` output).
    stale = list(good_pages)
    stale[1] = f"{hdr} TABLE OF CONTENTS {TOC_FIELD_PLACEHOLDER} Page 2 of {pages_n}"
    res = validate_ic_note_pdf_navigation(stale, good_bookmarks)
    assert res["toc_updated"] is False and res["toc_entries_verified"] == 0 and res["issues"]

    # Wrong page number for one entry vs. its bookmark.
    wrong_bm = [list(b) for b in good_bookmarks]
    wrong_bm[9][2] = 3
    res = validate_ic_note_pdf_navigation(good_pages, wrong_bm)
    assert res["toc_updated"] is False and res["toc_entries_verified"] == 9
    assert any("mismatch" in i for i in res["issues"])

    # Unevaluated footer field (cached '1 of 1') on one page.
    bad_footer = list(good_pages)
    bad_footer[2] = f"{hdr} body Page 1 of 1"
    res = validate_ic_note_pdf_navigation(bad_footer, good_bookmarks)
    assert res["headers_footers_updated"] is False and res["toc_updated"] is True
    assert any("Header/footer" in i for i in res["issues"])

    # Missing running header on one page.
    no_hdr = list(good_pages)
    no_hdr[3] = f"body Page 4 of {pages_n}"
    assert validate_ic_note_pdf_navigation(no_hdr, good_bookmarks)["headers_footers_updated"] is False


def test_ic_note_validator_rejects_toc_entry_missing_its_page_number() -> None:
    """Regression (review finding): entry 2 printed WITHOUT a page number, immediately followed by entry 3.

    The old pattern `(\\d+)(?!\\d)` captured the "3" of "3. ..." as entry 2's page number; because entry 2's
    bookmark is on page 3 the check passed falsely (toc_updated=True, 10/10). It must now fail.
    """
    from app.services.docx_note_exporter import SECTION_TITLES, validate_ic_note_pdf_navigation

    assert SECTION_TITLES[2].startswith("3.")  # precondition: entry 3 begins with its section number "3."
    hdr = "AUditor IC Note Draft · Synthetic (deal-x) · v1.0"
    bookmarks = [[1, title, 3 if i < 5 else 4] for i, title in enumerate(SECTION_TITLES)]
    toc_lines = " ".join(
        t + ("" if i == 1 else "." * 20 + str(3 if i < 5 else 4)) for i, t in enumerate(SECTION_TITLES)
    )
    pages = [
        f"{hdr} cover Page 1 of 4",
        f"{hdr} TABLE OF CONTENTS {toc_lines} Page 2 of 4",
        f"{hdr} body Page 3 of 4",
        f"{hdr} body Page 4 of 4",
    ]
    res = validate_ic_note_pdf_navigation(pages, bookmarks)
    assert res["toc_updated"] is False
    assert res["toc_entries_verified"] == 9
    assert any(SECTION_TITLES[1] in issue for issue in res["issues"]), res["issues"]


def test_ic_note_validator_footer_page_count_must_end_at_real_count() -> None:
    """Regression (review finding): 'Page 1 of 8' must not be accepted inside 'Page 1 of 80' (8-page PDF)."""
    from app.services.docx_note_exporter import SECTION_TITLES, validate_ic_note_pdf_navigation

    hdr = "AUditor IC Note Draft · Synthetic (deal-x) · v1.0"
    n = 8
    bookmarks = [[1, title, 3 if i < 5 else 4] for i, title in enumerate(SECTION_TITLES)]
    toc_lines = " ".join(f"{t}{'.' * 20}{3 if i < 5 else 4}" for i, t in enumerate(SECTION_TITLES))
    pages = [f"{hdr} body Page {i + 1} of {n}" for i in range(n)]
    pages[1] = f"{hdr} TABLE OF CONTENTS {toc_lines} Page 2 of {n}"
    good = validate_ic_note_pdf_navigation(pages, bookmarks)
    assert good["headers_footers_updated"] is True and good["issues"] == []

    for bad_footer in (f"Page 1 of {n}0", f"Page 11 of {n}"):  # wrong total / wrong page number
        bad = list(pages)
        bad[0] = f"{hdr} body {bad_footer}"
        res = validate_ic_note_pdf_navigation(bad, bookmarks)
        assert res["headers_footers_updated"] is False, bad_footer
        assert any("Header/footer" in issue and "[1]" in issue for issue in res["issues"]), res["issues"]
