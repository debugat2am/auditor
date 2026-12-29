"""Anchor allocation tables that run over several pages, on an invented letter. No row may be lost or invented quietly."""

from __future__ import annotations

from types import SimpleNamespace

import pymupdf
import pytest
from fastapi.testclient import TestClient

import app.services.extractor as extractor
from app.services.config_loader import get_field_catalog
from tests.test_committee_metrics import Pack, _correct, _metrics, close
from tests.test_decision_integrity import _seed, workspace  # noqa: F401

HEAD = ["Sr. No.", "Name of the Anchor Investor", "No. of Equity Shares Allocated", "%", "Bid price", "Total Amount"]
SCHEMES = ["Sr. No.", "Name of Mutual Fund Scheme", "No. of Equity Shares", "%", "Bid price", "Total Amount"]


def _row(n, shares, price=100):
    return [f"{n}.", f"INVENTED FUND {chr(64 + n)}", f"{shares:,}" if isinstance(shares, int) else shares, "1.00%", str(price),
            f"{shares * price:,}" if isinstance(shares, int) else "0"]


def _total(shares):
    return ["", "Total", f"{shares:,}", "100.00%", "", f"{shares * 100:,}"]


def _read(pages, monkeypatch, ocr=False):
    monkeypatch.setattr(extractor, "create_citation_crop", lambda *a, **k: (None, None))
    specs = {s.name: s for s in get_field_catalog()}
    doc = SimpleNamespace(deal_id="d", doc_id="doc", file_name="anchor.pdf", doc_type="ANCHOR_LETTER", source_tier=2, confidentiality="PUBLIC_FILING")
    state, rows = {}, []
    for n, tables in enumerate(pages, start=1):
        if ocr:
            tables = [[["[ocr-grid]", *t[0][1:]], *t[1:]] for t in tables]
        text = "\n".join(" | ".join(r) for t in tables for r in t)
        page = SimpleNamespace(page_id=f"p{n}", pdf_page_index=n, printed_page_label=None, ocr_used=False, ocr_conf=None)
        rows += [c for c in extractor._filing_terms(doc, page, text, specs, "Anchor", tables, None, state) if c.field_name == "anchor_per_investor_shares"]
    return [(c.pdf_page_index, int(c.period[-4:]), int(c.norm_dec)) for c in rows], state.get("stopped")


@pytest.mark.parametrize("ocr", [False, True])
def test_a_heading_repeated_on_every_page_continues_the_same_table(monkeypatch, ocr):
    pages = [[[HEAD, _row(1, 700), _row(2, 600)]], [[HEAD, _row(3, 500), _row(4, 400)]],
             [[HEAD, _row(5, 300), _total(2500)], [SCHEMES, _row(1, 700), _row(2, 600)]]]
    assert _read(pages, monkeypatch, ocr) == ([(1, 1, 700), (1, 2, 600), (2, 3, 500), (2, 4, 400), (3, 5, 300)], None)


@pytest.mark.parametrize("second,why", [
    ([HEAD, _row(1, 700), _row(2, 600)], "p.2: row 1 follows row 2"),                          # starts again
    ([HEAD, _row(4, 400)], "p.2: row 4 follows row 2"),                                        # a row is missing
    ([HEAD, _row(3, 0), _row(4, 400)], "p.2: the share count of row 3"),
    ([HEAD, _row(3, "50.5"), _row(4, 400)], "p.2: the share count of row 3"),
    ([HEAD, _row(3, "5OO"), _row(4, 400)], "p.2: the share count of row 3"),
    ([SCHEMES, _row(1, 700)], "p.2: another table starts before the Total row"),
])
def test_whatever_breaks_the_table_stops_it_and_names_the_page(monkeypatch, second, why):
    later = [HEAD, _row(5, 300), _total(2500)]
    rows, stopped = _read([[[HEAD, _row(1, 700), _row(2, 600)]], [second], [later]], monkeypatch)
    assert rows == [(1, 1, 700), (1, 2, 600)] and why in stopped


@pytest.mark.parametrize("ocr", [False, True])
@pytest.mark.parametrize("bad", [
    ["3.", "INVENTED FUND C", "500"],                                # a column was lost
    ["X", "INVENTED FUND C", "500", "1.00%", "100", "50,000"],       # the serial was misread
    ["", "INVENTED FUND C", "500", "1.00%", "100", "50,000"],
    ["INVENTED FUND C", "500"],
    ["", "Sub total", "1,300", "", "", "130,000"],
])
def test_a_row_that_cannot_be_read_never_disappears_before_the_total(monkeypatch, bad, ocr):
    rows, stopped = _read([[[HEAD, _row(1, 700), _row(2, 600), bad, _total(1800)]]], monkeypatch, ocr)
    assert [r[1] for r in rows] == [1, 2] and "p.1: a row after row 2 has a name and a number" in stopped


def test_an_amount_or_count_without_digits_stops_the_table_without_an_error(monkeypatch):
    for cell, why in ((5, "the amount of row 2 could not be read"), (2, "the share count of row 2")):
        for text in (",", "", "—"):
            bad = _row(2, 600)
            bad[cell] = text
            rows, stopped = _read([[[HEAD, _row(1, 700), bad, _total(1300)]]], monkeypatch, ocr=True)
            assert [r[1] for r in rows] == [1] and why in stopped, (cell, text)


def test_a_wrapped_name_or_an_empty_row_is_no_investor_and_a_grand_total_ends_the_table(monkeypatch):
    end = ["", "Grand Total", "1,300", "100%", "", "130,000"]
    rows, stopped = _read([[[HEAD, ["", "", "", "(%)", "(Rs.)", "(Rs.)"], _row(1, 700), ["", "", "", "", "", ""], ["", "GROWTH SCHEME", "", "", "", ""], _row(2, 600), end]]], monkeypatch)
    assert len(rows) == 2 and stopped is None
    rows, stopped = _read([[[HEAD, _total(1300)]]], monkeypatch)
    assert rows == [] and "no investor row could be read" in stopped


def test_a_scanned_row_at_another_price_or_with_no_shares_stops_the_table(monkeypatch):
    first = [HEAD, _row(1, 700), _row(2, 600)]
    rows, stopped = _read([[first], [[HEAD, _row(3, 500, price=125), _row(4, 400)]]], monkeypatch, ocr=True)
    assert len(rows) == 2 and "do not give the allocation price" in stopped
    rows, stopped = _read([[[HEAD, _row(1, 700), _row(2, 0), _row(3, 500)]]], monkeypatch, ocr=True)
    assert len(rows) == 1 and "above zero" in stopped


def test_a_second_table_after_the_total_is_not_added(monkeypatch):
    rows, stopped = _read([[[HEAD, _row(1, 700), _total(700)]], [[HEAD, _row(1, 700), _row(2, 600)]]], monkeypatch)
    assert rows == [(1, 1, 700)] and "after the Total row" in stopped


def _letter(pages, total):
    pdf = pymupdf.open()
    for n, rows in enumerate(pages):
        page, y = pdf.new_page(width=700), 60
        if n == 0:
            page.insert_text((40, 40), f"The allocation of {total:,} Equity Shares, to Anchor Investors at Anchor Investor Allocation Price of Rs. 100 per "
                                       "Equity Share", fontsize=8)
        xs = [40, 80, 300, 400, 450, 520, 640]
        for row in rows:
            for x0, x1, cell in zip(xs[:-1], xs[1:], row, strict=True):
                page.draw_rect((x0, y, x1, y + 20))
                page.insert_text((x0 + 3, y + 13), cell, fontsize=7)
            y += 20
    return pdf.tobytes()


def test_a_three_page_letter_is_ranked_in_the_workbook_and_note_and_a_lost_row_holds_it(workspace, reviewer_headers):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    url, shares = f"/api/cases/{deal_id}", [1200, 1100, 1000, 900, 800, 700, 600, 500, 400, 300, 200, 100]  # 7,800 in all
    rows = [_row(i, s) for i, s in enumerate(shares, 1)]
    with TestClient(app, headers=reviewer_headers) as client:
        def upload(name, pages, **data):
            r = client.post(f"{url}/documents", files={"file": (name, _letter(pages, 7800), "application/pdf")}, data={"doc_type": "ANCHOR_LETTER", **data})
            assert r.status_code == 201, r.text
            assert client.post(f"{url}/extract", json={}).status_code == 200
            return r.json()["document"]["doc_id"]

        first = upload("letter.pdf", [[HEAD, *rows[:5]], [HEAD, *rows[5:10]], [HEAD, *rows[10:], _total(7800)]])
        fields = {f["period"]: f for f in client.get(f"{url}/fields").json()["fields"] if f["field_name"] == "anchor_per_investor_shares"}
        assert [(int(f["norm_dec"]), f["pdf_page_index"]) for _k, f in sorted(fields.items()) if _k.startswith("ALLOC")] == [
            (s, 1 if i < 5 else 2 if i < 10 else 3) for i, s in enumerate(shares)]
        m = _metrics(client, deal_id)
        assert close(m["anchor_top_five_pct"]["unrounded_dec_str"], "64.1025641026")  # 5,000 / 7,800
        assert close(m["anchor_top_ten_pct"]["unrounded_dec_str"], "96.1538461538")   # 7,500 / 7,800
        pack = Pack(client, deal_id)
        assert close(pack.cell("anchor_top_five_pct"), "64.1025641026") and "12 investors add up" in pack.paragraphs
        m = _correct(client, deal_id, fields["ALLOCATION_0012"]["field_id"], "90", "SHARES")
        assert m["anchor_top_ten_pct"]["exc_status"] == "INCOMPLETE_BOOK"  # a corrected row must still add up

        lost = upload("letter2.pdf", [[HEAD, *rows[:5]], [HEAD, *rows[6:10]], [HEAD, *rows[10:], _total(7800)]], supersedes_doc_id=first)
        assert lost and _metrics(client, deal_id)["anchor_top_five_pct"]["unrounded_dec_str"] is None
        assert any("PDF p.2: row 7 follows row 5" in e["trigger_detail"] for e in client.get(f"{url}/exceptions").json())


def test_a_table_without_a_total_row_is_held_until_a_reviewer_confirms_its_last_row(workspace, reviewer_headers):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    url, rows = f"/api/cases/{deal_id}", [_row(i, 100 * i) for i in range(1, 11)]  # 5,500 in all
    with TestClient(app, headers=reviewer_headers) as client:
        r = client.post(f"{url}/documents", files={"file": ("open.pdf", _letter([[HEAD, *rows[:6]], [HEAD, *rows[6:]]], 5500), "application/pdf")},
                        data={"doc_type": "ANCHOR_LETTER"})
        assert r.status_code == 201 and client.post(f"{url}/extract", json={"confidence_threshold": 0.0}).status_code == 200
        held = _metrics(client, deal_id)["anchor_top_five_pct"]  # the rows add up to the total in the text, and that is not enough
        assert held["exc_status"] == "PROVISIONAL_INPUT" and held["unrounded_dec_str"] is None
        pack = Pack(client, deal_id)
        assert str(pack.cell("anchor_top_five_pct")).startswith("N/A") and "no Total row after row 10" in str(list(pack.values["09_Exceptions"].values))
        last = next(f for f in client.get(f"{url}/fields").json()["fields"] if f["field_name"] == "anchor_per_investor_shares" and f["period"] == "ALLOCATION_0010")
        assert last["val_status"] == "NEEDS_REVIEW"
        m = _correct(client, deal_id, last["field_id"], "1000", "SHARES")
        assert close(m["anchor_top_five_pct"]["unrounded_dec_str"], "72.7272727273")  # 4,000 / 5,500


@pytest.mark.parametrize("amount,why", [
    ("60,000.00", None), ("60000", None), ("Rs. 60,000.00", None), ("₹60,000", None),
    ("75,000.00", "do not give the allocation price"), ("75,000", "do not give the allocation price"),
    ("6O,000.00", "amount of row 2 could not be read"), ("60.000.00", "amount of row 2 could not be read"), ("60,00", "amount of row 2 could not be read"),
    ("0.00", "amount of row 2 could not be read"), ("0", "amount of row 2 could not be read"), ("1.00%", "amount of row 2 could not be read"),
])
@pytest.mark.parametrize("first", ["70,000", "70,000.00"])
def test_a_scanned_amount_is_checked_however_it_is_printed(monkeypatch, first, amount, why):
    one, two = _row(1, 700), _row(2, 600)
    one[5], two[5] = first, amount
    for pages in ([[[HEAD, one, two, _total(1300)]]], [[[HEAD, one]], [[HEAD, two, _total(1300)]]]):  # the price is kept over the page break
        rows, stopped = _read(pages, monkeypatch, ocr=True)
        assert (len(rows), stopped) == (2, None) if why is None else len(rows) == 1 and why in stopped


def test_a_scanned_row_without_its_amount_column_is_not_accepted_unchecked(monkeypatch):
    rows, stopped = _read([[[HEAD, _row(1, 700)]], [[HEAD, _row(2, 600)[:4], _total(1300)]]], monkeypatch, ocr=True)
    assert len(rows) == 1 and "amount of row 2 could not be read" in stopped


BARE = ["Sr. No.", "Name of the Anchor Investor", "No. of Equity Shares Allocated"]


@pytest.mark.parametrize("cells,extra", [
    (lambda s, a: [a], ["Total Amount"]), (lambda s, a: [a], []),                          # shares, amount; the heading may be lost
    (lambda s, a: [a, "50.00%"], ["Total Amount", "%"]), (lambda s, a: [a, "50.00"], ["Total Amount", "%"]),
    (lambda s, a: ["100.00", a, "50.00 %"], ["Bid price", "Total Amount", "%"]),
    (lambda s, a: ["50.00%", "100", a], ["%", "Bid price", "Total Amount"]),
])
@pytest.mark.parametrize("second_page", [False, True])
def test_the_amount_column_is_found_wherever_it_stands(monkeypatch, cells, extra, second_page):
    def read(third):
        rows = [[f"{n}.", f"INVENTED FUND {n}", f"{s:,}", *cells(s, a)] for n, s, a in ((1, 700, "70,000.00"), (2, 600, "60,000.00"), (3, 500, third))]
        head = [*BARE, *extra]
        pages = [[[head, *rows[:2]]], [[BARE, rows[2], _total(1800)]]] if second_page else [[[head, *rows, _total(1800)]]]
        got, stopped = _read(pages, monkeypatch, ocr=True)
        return len(got), stopped

    assert read("50,000.00") == (3, None)
    for bad, why in (("62,500.00", "do not give the allocation price"), ("5O,000.00", "amount of row 3 could not be read"), ("", "amount of row 3 could not be read")):
        count, stopped = read(bad)
        assert count == 2 and why in stopped


@pytest.mark.parametrize("cells", [["50.00%"], ["50.00"], ["100", "50.00%"], ["50.00", "100.00"]])
def test_a_scan_that_prints_no_amount_is_read_unless_its_heading_names_one(monkeypatch, cells):
    rows = [[*_row(n, s)[:3], *cells] for n, s in ((1, 700), (2, 600))]
    assert _read([[[[*BARE, "%"], *rows, _total(1300)]]], monkeypatch, ocr=True) == ([(1, 1, 700), (1, 2, 600)], None)
    got, stopped = _read([[[[*BARE, "Total Amount"], *rows, _total(1300)]]], monkeypatch, ocr=True)
    assert got == [] and "amount of row 1 could not be read" in stopped
    got, stopped = _read([[[[*BARE, "%"], rows[0]]], [[BARE, _row(2, 600), _total(1300)]]], monkeypatch, ocr=True)
    assert len(got) == 1 and "an amount is printed from row 2" in stopped


@pytest.mark.parametrize("percentage", [True, False])
@pytest.mark.parametrize("misread", ["", "amounts", "shares"])
def test_a_scanned_letter_with_decimal_amounts_reaches_the_workbook_only_when_the_price_agrees(workspace, reviewer_headers, monkeypatch, misread, percentage):  # noqa: F811
    from app.services.ocr_provider import OCRResult, RapidOCRProvider

    shares = [12000, 11000, 10000, 9000, 8000, 7000, 6000, 5000, 4000, 3000, 2000, 1000]  # 78,000 in all
    amounts = [s * 100 for s in shares]
    if misread == "shares":  # the printed totals still agree: only the price of two rows is wrong
        shares[4], shares[5] = 9000, 6000
    if misread == "amounts":
        amounts[4], amounts[5] = amounts[4] + 50000, amounts[5] - 50000
    lines = []

    def put(x, y, text, width=60):
        if x == 350 and not percentage:
            return
        lines.append({"text": text, "bbox": [[x, y], [x + width, y], [x + width, y + 10], [x, y + 10]]})

    put(20, 10, "The allocation of 78,000 Equity Shares, to Anchor Investors at Anchor Investor Allocation Price of Rs. 100 per Equity Share", 600)
    for x, text in ((50, "Name of Anchor Investor"), (250, "Shares"), (350, "Percentage"), (450, "Total Amount")):
        put(x, 60, text)
    for n, (s, a) in enumerate(zip(shares, amounts, strict=True), 1):
        y = 70 + 30 * n
        put(0, y, str(n), 10)
        for x, text in ((50, f"Invented Fund {chr(64 + n)}"), (250, f"{s:,}"), (350, f"{s / 780:.2f}%"), (450, f"{a:,}.00")):
            put(x, y, text)
    for x, text in ((50, "Total"), (250, "78,000"), (350, "100.00%"), (450, f"{sum(amounts):,}.00")):
        put(x, 460, text)
    monkeypatch.setattr(RapidOCRProvider, "is_available", lambda self: True)
    monkeypatch.setattr(RapidOCRProvider, "extract_text", lambda self, _b: OCRResult(text="\n".join(ln["text"] for ln in lines), confidence=0.99, lines=lines, provider="test"))
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    url, pdf = f"/api/cases/{deal_id}", pymupdf.open()
    pdf.new_page().draw_rect((20, 20, 200, 200))
    with TestClient(app, headers=reviewer_headers) as client:
        r = client.post(f"{url}/documents", files={"file": ("scan.pdf", pdf.tobytes(), "application/pdf")}, data={"doc_type": "ANCHOR_LETTER"})
        assert r.status_code == 201 and client.post(f"{url}/extract", json={"confidence_threshold": 0.0}).status_code == 200
        m = _metrics(client, deal_id)
        pack = Pack(client, deal_id)
        for metric, value in (("anchor_top_five_pct", "64.1025641026"), ("anchor_top_ten_pct", "96.1538461538")):
            if misread:
                assert m[metric]["unrounded_dec_str"] is None and str(pack.cell(metric)).startswith("N/A")
            else:
                assert close(m[metric]["unrounded_dec_str"], value) and close(pack.cell(metric), value)
        assert ("12 investors add up" in pack.paragraphs) is (not misread)
        assert any("share count of row 5 do not give the allocation price" in e["trigger_detail"] for e in client.get(f"{url}/exceptions").json()) is bool(misread)
