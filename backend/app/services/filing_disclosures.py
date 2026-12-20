"""Page-local evidence from prospectus disclosures and exchange snapshots."""

from dataclasses import dataclass
import re

from app.services.restated_table_parser import normalise_period


def exchange_status(text):
    """Require the exchange issue view, never a bare navigation label or a calendar inference."""
    page = " ".join(text.split())
    status = re.search(r"\bMarket Watch (Active|Closed|Upcoming)\b", page, re.I)
    url = re.search(r"/issue-information\?[^ ]*\btype=(Active|Closed|Upcoming)\b", page, re.I)
    if status and url and status[1].lower() == url[1].lower() and re.search(r"\bIssue Period\b", page, re.I):
        yield "issue_status", status[1], status[0], None, "IPO_OFFER"


def financial_headers(page):
    header = re.search(
        r"(?:Summary of )?restated (?:consolidated |standalone )?statement of profit and loss"
        r".{0,160}?\bParticulars (.{8,260}?) Revenue from Operations\b", page, re.I,
    )
    if header and re.search(r"(?:year ended|fiscal)", header[1], re.I) and len(set(re.findall(r"\b20\d\d\b", header[1]))) >= 2:
        yield "fiscal_period_labels", header[1], header[0], None, "IPO_OFFER"

    # A note reference in the interim column must never shift the annual columns.
    days = re.search(
        r"\bWorking Capital Days(?:\(\d+\))? No\.? of Days (?:Refer Note \d+#? |NA )?"
        r"((?:\d[\d,]* ){1,5}\d[\d,]*)(?= |$)", page, re.I,
    )
    if not days:
        return
    dates = re.findall(r"(?:period|year) ended (March 31,? 20\d\d)", page[:days.start()], re.I)
    values = days[1].split()
    if len(dates) == len(values) and len(set(dates)) == len(values):
        for label, raw in zip(dates, values):
            period = normalise_period("year ended " + label)
            if period:
                yield "working_capital_days", raw, days[0], raw.replace(",", ""), period


def legal_disclosures(page):
    # Preserve parties, negatives and qualifications. A company-level nil statement
    # is not evidence about directors, promoters or other parties.
    action = re.search(
        r"(?:As (?:of|on) the date of this (?:Red Herring Prospectus|Prospectus), )?"
        r"there (?:is|are) (?:no |\d+ )?outstanding actions? taken by statutory (?:and|or) "
        r"regulatory authorities involving our Company\.", page, re.I,
    )
    if action:
        yield "statutory_regulatory_flags", action[0], action[0], None, "IPO_OFFER"
    summary = re.search(
        r"summary of outstanding legal proceedings.{0,220}?(Criminal proceedings Tax proceedings "
        r"Statutory or regulatory actions .{0,200}?Material civil litigations.{0,130}?"
        r"Against our Company(?: (?:Nil|N\.?A\.?|[\d,.]+)[#*]?){6})(?= By our Company)", page, re.I,
    )
    if summary:
        yield "material_litigations", summary[1], summary[0], None, "COMPANY_SUMMARY"
    detail = re.search(
        r"Material civil litigation against our Company (.{0,235}?(?:except as (?:stated|disclosed) below|"
        r"the following).{0,140}?: .{1,760}?(?:court|tribunal|suit|petition).{0,100}?\.)"
        r"(?= [A-Z]|$)", page, re.I,
    )
    if detail:
        yield "material_litigations", detail[1], detail[0], None, "CIVIL_CASE"
    governance = re.search(
        r"Corporate Governance (Our Company (?:is|has been) .{1,370}?in respect of corporate governance.{0,150}?\.)",
        page, re.I,
    )
    if governance:
        yield "governance_notes", governance[1], governance[0], None, "IPO_OFFER"
    lock = re.search(
        r"Lock-in of (?:Equity )?Shares Allotted to Anchor Investors (.{1,430}?"
        r"(?:remaining|balance).{0,230}?\d+ days from the date of Allotment\.)", page, re.I,
    )
    if lock:
        yield "anchor_terms_summary", lock[1], lock[0], None, "IPO_OFFER"


@dataclass
class ProspectusDisclosures:
    """Keep numbered lists local to one document, retaining the page of each item."""

    next_product: int = 0
    risk_number: int = 0
    risk_count: int = 0
    last_page: int = 0
    last_risk: int = 0

    def scan(self, text, index):
        page = " ".join(text.split())
        if index != self.last_page + 1:
            self.next_product = self.risk_number = 0
        self.last_page = index
        yield from financial_headers(page)
        yield from legal_disclosures(page)

        if re.search(r"our (?:products|product lines) are (?:classified|categorised|grouped) into (?:the )?following categories", page, re.I):
            self.next_product = 1
        if self.next_product:
            found = False
            for m in re.finditer(r"^[ \t]*(\d{1,2})[.)]\s+([^\n:]{2,80}?)\s+[-–—]\s", text, re.M):
                if int(m[1]) == self.next_product:
                    yield "product_lines", m[2], m[0].strip(), None, f"PRODUCT_{self.next_product:02}"
                    self.next_product += 1
                    found = True
            if not found and not re.search(r"following categories", page, re.I):
                self.next_product = 0

        if re.search(r"\bInternal Risk Factors\b", page, re.I):
            self.risk_number = 1
        if not self.risk_number or self.risk_count >= 3:
            return
        headings = list(re.finditer(r"^[ \t]*(\d{1,2})\.\s+(?=[A-Z])", text, re.M))
        for i, heading in enumerate(headings):
            number = int(heading[1])
            if number != self.risk_number:
                continue
            self.risk_number += 1
            end = headings[i + 1].start() if i + 1 < len(headings) else len(text)
            body = " ".join(text[heading.end():end].split())
            measure = re.search(
                r"(?:^|(?<=\. ))([^|]{0,270}?(?:₹\s?[\d,.]+ million|\d+(?:\.\d+)?\s?%)"
                r".{0,230}?\.(?= |$))", body, re.I,
            )
            if measure:
                snippet = re.sub(r"^.*?\b(?=Our (?:revenue|sales|income)\b)", "", measure[1])
                yield from self._risk(number, snippet)
                if self.risk_count == 3:
                    return
        # Some concentration tables continue on the next page. Keep the row with
        # its own period and unit headings rather than attaching another page's quote.
        if self.risk_count < 3 and self.risk_number > 1 and self.last_risk != self.risk_number - 1:
            table = re.search(
                r"(Particulars\*? Three months ended .{0,160}?Fiscal 20\d\d .{0,330}?percentage of revenue "
                r"from operations \(%\).{0,270}?Largest customer#?(?: [\d,.]+){4,12})(?= Top \d+ customers)",
                page, re.I,
            )
            if table:
                yield from self._risk(self.risk_number - 1, table[1])

    def _risk(self, number, evidence):
        self.last_risk = number
        self.risk_count += 1
        yield "top_quantified_risks", evidence, evidence, None, f"RISK_{number:03}"


def basic_cap_multiple(text):
    """The valuation engine compares basic EPS with the basic cap multiple only."""
    page = " ".join(text.split())
    header = re.search(r"(?:P/?E|PIE)\s*at.{0,16}Floor\s*Price.{0,50}?P/?E\s*at.{0,14}Cap\s*Price", page, re.I)
    if not header:
        return
    row = re.search(r"Based\s*on\s*basic\s*EPS\s*for\s*Fiscal\s*(20\d\d)\s+(\d+\.\d+)\s+(\d+\.\d+)\b",
                    page[header.end():header.end()+500], re.I)
    if row:
        yield "pe_ratio_at_cap_printed", row[3], row[0], row[3], "FY" + row[1][-2:]
