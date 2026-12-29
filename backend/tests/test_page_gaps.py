"""Missing-page warning on invented documents. Each control is a file that is complete and must stay quiet."""

from __future__ import annotations

import io

import openpyxl
import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.services.page_gaps import find_page_gaps, page_gap_warning
from tests.test_committee_metrics import Pack
from tests.test_decision_integrity import _seed, workspace  # noqa: F401


def labels(*parts):
    """Printed labels in file order: ranges, single labels, and None for a page without a number."""
    out = []
    for part in parts:
        out.extend(str(n) for n in part) if isinstance(part, range) else out.append(part)
    return list(enumerate(out, start=1))


def f_pages(first, last):
    return [f"F-{n}" for n in range(first, last + 1)]


@pytest.mark.parametrize("pages", [
    labels(range(1, 21)),
    labels(None, None, range(1, 21)),                                          # unnumbered cover
    labels("i", "ii", "iii", "iv", range(1, 21)),                              # roman front matter, then a restart
    labels("i", "ii", "iii", "iv", range(5, 21)),                              # roman front matter counted in the numbering
    labels(range(1, 21), range(1, 11)),                                        # second section restarts at 1
    labels(range(1, 21), *f_pages(1, 10), range(21, 31)),                      # F-pages inside, not counted
    labels(range(1, 21), *f_pages(1, 10), range(31, 41)),                      # F-pages inside, counted
    labels(range(1, 21), None, *f_pages(2, 10)),                               # first F-page has no number
    labels(range(1, 11), range(1, 6), range(11, 21)),                          # inserted report with its own numbers
    labels(range(1, 11), None, None, None, range(14, 21)),                     # unnumbered or unread pages, counted
    labels(range(1, 11), None, None, None, range(11, 21)),                     # unnumbered pages, not counted
    labels(range(1, 11), "127", range(12, 21)),                                # a table figure read as a page number
    labels(range(1, 11), "18", None, "19", range(14, 21)),
    labels(None, "2025", None, "2025", None, "2026", None),                    # years
    labels(range(1, 11), "90"), labels(range(1, 11), "12", None),               # a figure on, or just before, the last page
    labels("45"), labels("3", "90", "12"), labels(None, None), [],             # too little to judge
    labels(range(1, 11), range(10, 21)),                                       # a repeated page is not a missing one
])
def test_a_complete_file_gives_no_warning(pages):
    assert find_page_gaps(pages) == []


@pytest.mark.parametrize("pages, count, named", [
    (labels(range(1, 11), range(15, 21)), 4, "between printed pages 10 and 15, at PDF page 11 (printed 11 to 14)"),
    (labels(range(1, 11), range(12, 21)), 1, "between printed pages 10 and 12, at PDF page 11 (printed 11)"),
    (labels(range(1, 21), *f_pages(1, 5), *f_pages(8, 12)), 2, "between printed pages F-5 and F-8, at PDF page 26 (printed F-6 to F-7)"),
    # Two of the six skipped numbers belong to the unnumbered pages, so the missing ones are counted but not named.
    (labels(range(1, 11), None, None, range(17, 25)), 4, "between printed pages 10 and 17, at PDF page 13"),
    (labels(range(45, 61)), 44, "before printed page 45, at PDF page 1 (printed 1 to 44)"),
    (labels(range(1, 21), *f_pages(4, 9)), 3, "before printed page F-4, at PDF page 21 (printed F-1 to F-3)"),
    # The main numbering resumes after an inserted report, with pages 11 to 13 gone.
    (labels(range(1, 11), range(1, 6), range(14, 21)), 3, "between printed pages 10 and 14, at PDF page 16 (printed 11 to 13)"),
    # A gap inside a second section is not hidden by the first section having used the same numbers.
    (labels(range(1, 31), range(1, 6), range(9, 15)), 3, "between printed pages 5 and 9, at PDF page 36 (printed 6 to 8)"),
    # The last page has nothing after it to agree with, so the warning says how little it rests on.
    (labels("1", "2", "4"), 1, "between printed pages 2 and 4, at PDF page 3 (printed 3), judged from one page number only"),
    (labels("i", "ii", "iv", "v"), 1, "between printed pages ii and iv, at PDF page 3 (printed iii)"),
    (labels(range(1, 11), "127", range(15, 21)), 3, "between printed pages 10 and 15, at PDF page 12"),
])
def test_a_gap_is_counted_and_placed(pages, count, named):
    [gap] = find_page_gaps(pages)
    assert gap.count == count and gap.text().endswith(named), gap.text()


def test_only_a_pdf_is_judged_and_a_long_list_is_cut_short():
    gappy = labels(*[range(n, n + 2) for n in range(1, 41, 5)])
    assert page_gap_warning("book.xlsx", gappy, "RHP") is None
    text = page_gap_warning("Offer.PDF", gappy, "RHP")
    assert text.count("appear to be missing") == 5 and "and 2 more gap(s)" in text


def _pdf(numbers):
    pdf = pymupdf.open()
    for n in numbers:
        page = pdf.new_page()
        page.insert_text((72, 100), f"Alpha Pumps Limited makes industrial pumps and valves.\nSection text on sheet {n} of the document.\n"
                                    "The company supplies customers in several states.")
        page.insert_text((290, 800), str(n))
    return pdf.tobytes()


def test_newspaper_page_numbers_do_not_mean_that_an_advertisement_starts_late(workspace, reviewer_headers):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    url = f"/api/cases/{deal_id}"
    before = "19 pages appear to be missing before printed page 20"
    with TestClient(app, headers=reviewer_headers) as client:
        for name, doc_type, numbers, expected in (
            ("ad.pdf", "PRICE_BAND_AD", [20, 21, 22, 23], None),
            ("torn.pdf", "PRICE_BAND_AD", [20, 21, 23, 24], "between printed pages 21 and 23"),
            ("offer.pdf", "RHP", [20, 21, 22, 23], before),
        ):
            r = client.post(f"{url}/documents", files={"file": (name, _pdf(numbers), "application/pdf")}, data={"doc_type": doc_type})
            assert r.status_code == 201, r.text
            said = " ".join(r.json()["warnings"])
            assert (expected in said) if expected else "missing" not in said
            assert doc_type == "RHP" or before not in said
        assert client.post(f"{url}/extract", json={}).status_code == 200
        raised = [e["trigger_detail"] for e in client.get(f"{url}/exceptions").json() if e["category"] == "MISSING_PAGES"]
        assert len(raised) == 2 and not any("'ad.pdf'" in d for d in raised) and sum(before in d for d in raised) == 1
        pack = Pack(client, deal_id)
        shown = [str(row[4]) for row in pack.values["09_Exceptions"].iter_rows(min_row=6, values_only=True)]
        assert not any("'ad.pdf'" in s for s in shown) and "'ad.pdf'" not in pack.note["Held"] and "'torn.pdf'" in pack.note["Held"]


def test_the_warning_reaches_upload_exceptions_workbook_and_note_and_clears_with_a_complete_file(workspace, reviewer_headers):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    url = f"/api/cases/{deal_id}"

    def upload(client, name, numbers, **data):
        r = client.post(f"{url}/documents", files={"file": (name, _pdf(numbers), "application/pdf")},
                        data={"doc_type": "RHP", **data})
        assert r.status_code == 201, r.text
        assert client.post(f"{url}/extract", json={}).status_code == 200
        raised = [e for e in client.get(f"{url}/exceptions").json() if e["category"] == "MISSING_PAGES"]
        return r.json(), raised

    with TestClient(app, headers=reviewer_headers) as client:
        res, raised = upload(client, "part.pdf", [1, 2, 3, 4, 8, 9, 10])
        expected = "3 pages appear to be missing between printed pages 4 and 8, at PDF page 5 (printed 5 to 7)"
        assert any(expected in w for w in res["warnings"])
        [exc] = raised
        assert expected in exc["trigger_detail"] and (exc["severity"], exc["resolution_status"]) == ("HIGH", "OPEN")
        assert exc["linked_entity_id"] == res["document"]["doc_id"]

        pack = Pack(client, deal_id)
        assert any(expected in str(row[4]) for row in pack.values["09_Exceptions"].iter_rows(min_row=6, values_only=True))
        report = next(a for a in pack.bundle["artifacts"] if a["file_name"].lower().endswith(".xlsx") and "xception" in a["file_name"])
        book = openpyxl.load_workbook(io.BytesIO(client.get(report["download_url"]).content))
        assert any(row[0] == "MISSING_PAGES" and row[1] == 1 for row in book.worksheets[0].iter_rows(values_only=True))
        assert expected in pack.tables

        res, raised = upload(client, "full.pdf", range(1, 11), supersedes_doc_id=res["document"]["doc_id"])
        assert raised == [] and not any("missing" in w for w in res["warnings"])
