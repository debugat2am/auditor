"""Cited "not applicable" decisions for fields an offer document shows cannot exist.

A field is only ever marked NOT_APPLICABLE when an offer document (tier 1: RHP, Prospectus pages or their
addendum) states or arithmetically implies that the item cannot exist for this offer, and the record keeps
the page and quote that show it. Nothing is inferred from silence: a field with no such evidence stays
MISSING and keeps its exception. A NOT_APPLICABLE field carries no value, so it is never read as zero.

Rules (none depends on a particular issuer):
  * OFS fields, when the cited offer type is a fresh issue only (the cover's Offer for Sale cell reads
    NA / Nil / Not applicable).
  * Anchor-book fields, when the document states there is no anchor portion, or when the largest anchor
    portion the document allows (its stated share of the QIB portion, valued as printed) is smaller than the
    minimum anchor bid it defines, so no anchor investor could be allotted.
  * Peer fields, when the document states that no listed company does a similar business. A statement limited to
    size, scale or the exact same mix is not enough.
  * The use of proceeds (schedule, general corporate purposes), when the cover says there is no fresh issue.
  * The equity-issue credit rating, when the document says no rating is required for the issue. The
    issuer's own long-term or bank-loan rating (credit_rating_grade, used by PC-01) is a different fact and
    is never marked not applicable by this rule.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from app.services.citation_validator import verify_quote_and_value_on_page

OFFER_DOC_TYPES = frozenset({"RHP", "RHP_ADDENDUM"})

OFS_FIELDS = ("ofs_shares", "ofs_amount_cr", "promoter_selling_rationale")
ANCHOR_FIELDS = (
    "anchor_total_shares", "anchor_amount_inr", "anchor_issue_price", "anchor_investor_names",
    "anchor_per_investor_shares", "anchor_category_split", "anchor_terms_summary", "anchor_scheme_count",
)
ISSUE_RATING_FIELDS = ("issue_credit_rating",)
PEER_FIELDS = ("peer_company_names", "peer_pe_ratio", "peer_ronw_pct", "peer_ev_ebitda", "peer_market_cap",
               "peer_snapshot_timestamp", "peer_pe_basis")
PROCEEDS_FIELDS = ("deployment_schedule", "general_corporate_purpose_pct")

_RUPEE = r"(?:₹|Rs\.?|INR)\s*"
_NUM = r"\d[\d,]*(?:\.\d+)?"
_UNIT_TO_LAKH = {"lakh": Decimal(1), "lakhs": Decimal(1), "crore": Decimal(100), "crores": Decimal(100)}


@dataclass(slots=True)
class Citation:
    doc_id: str
    doc_name: str
    page_id: str
    pdf_page_index: int
    printed_page_label: str | None
    quote: str
    key: str  # the part of the quote the decision rests on; re-checked against the page


@dataclass(slots=True)
class NotApplicableBasis:
    reason: str
    citation: Citation
    supporting: list[Citation] = field(default_factory=list)


def _dec(s: str) -> Decimal | None:
    try:
        return Decimal(s.replace(",", ""))
    except (InvalidOperation, AttributeError):
        return None


class ApplicabilityScanner:
    """Collects the page-level statements the rules need, then decides per field."""

    def __init__(self) -> None:
        self.qib: tuple[Decimal, Citation] | None = None          # QIB portion value in lakh
        self.anchor_pct: tuple[Decimal, Citation] | None = None    # max anchor share of QIB portion, %
        self.anchor_min: tuple[Decimal, Citation] | None = None    # minimum anchor bid, lakh
        self.no_anchor: Citation | None = None
        self.no_issue_rating: Citation | None = None
        self.no_peers: Citation | None = None

    def scan(self, doc, page, text: str) -> None:
        if doc.doc_type not in OFFER_DOC_TYPES or not text:
            return
        t = " ".join(text.split())

        def cite(m: re.Match, key: str) -> Citation | None:
            quote = m.group(0)
            if not verify_quote_and_value_on_page(text, key, quote).passed:
                return None
            return Citation(doc.doc_id, doc.file_name, page.page_id, page.pdf_page_index,
                            page.printed_page_label, quote, key)

        if self.qib is None and (m := re.search(
                rf"Allocation to Qualified\s*Institutional Buyers\S{{0,4}} Not more than ({_NUM}) Equity Shares"
                rf".{{0,200}}?aggregating (?:to|up to) {_RUPEE}({_NUM}) ?(lakhs?|crores?)", t, re.I)):
            amount = _dec(m[2])
            if amount is not None and (c := cite(m, m[2])):
                self.qib = (amount * _UNIT_TO_LAKH[m[3].lower()], c)
        if self.anchor_pct is None and (m := re.search(
                r"allocate up to (\d{1,2}(?:\.\d+)?)% of the QIB Portion to Anchor Investors", t, re.I)):
            if c := cite(m, m[1]):
                self.anchor_pct = (Decimal(m[1]), c)
        if self.anchor_min is None and (m := re.search(
                rf"Anchor Investor\(?s?\)? A Qualified Institutional Buyer, applying under the Anchor Investor Portion"
                rf".{{0,200}}?Bid for an amount of at least {_RUPEE}({_NUM}) ?(lakhs?|crores?)", t, re.I)):
            amount = _dec(m[1])
            if amount is not None and (c := cite(m, m[1])):
                self.anchor_min = (amount * _UNIT_TO_LAKH[m[2].lower()], c)
        if self.no_anchor is None and (m := re.search(
                r"Anchor Investor Portion\s*:?\s*(Nil|Not Applicable|NA)\b", t)):
            self.no_anchor = cite(m, m[1])
        if self.no_issue_rating is None and (m := re.search(
                r"there is no requirement to obtain (?:a |any )?credit rating for the (?:Issue|Offer)", t, re.I)):
            self.no_issue_rating = cite(m, "no requirement to obtain")
        if self.no_issue_rating is None and (m := re.search(
                r"offer for sale of Equity Shares, (?:a )?(credit rating is not required) for the (?:Issue|Offer)\b", t, re.I)):
            self.no_issue_rating = cite(m, m[1])
        if self.no_peers is None and (m := re.search(
                r"(there are no listed (?:companies|peers|entities))(?P<where>(?: (?:in|and|or|globally|India|and/or|or/and|anywhere|the|world|outside)){0,8}),? "
                r"(?:that|which) (?:are )?engaged? in (?:a |the |any )?(?:similar business|business(?:es)? (?:that is |which is )?similar) (?:to|as) "
                r"(?:that of )?(?:our Company|us|ours)"
                # The sentence has to end here or draw its conclusion. "... and have a comparable scale" is a narrower statement.
                r"(?=\.(?! (?:However|But|Except|Although|Nevertheless|That said)\b)|(?:,|;)?(?: and)?,? (?:accordingly|therefore|hence|consequently)\b"
                r"(?![^.]*\b(?:size|scale|however|except|although|other than|but)\b)[^.]*\.)", t, re.I)):
            self.no_peers = cite(m, m[1])

    def decide(self, resolved: dict[str, object]) -> dict[str, NotApplicableBasis]:
        """`resolved` maps field name -> selected CandidateObservation of every resolved field."""
        out: dict[str, NotApplicableBasis] = {}

        mode = resolved.get("issue_mode")
        if (mode is not None and getattr(mode, "doc_type", None) in OFFER_DOC_TYPES
                and re.fullmatch(r"\s*fresh issue\s*", str(getattr(mode, "raw_value", "")), re.I)
                and not any(f in resolved for f in OFS_FIELDS)):
            c = Citation(mode.doc_id, mode.doc_name, mode.page_id, mode.pdf_page_index, mode.printed_page_label,
                         mode.verbatim_quote, mode.raw_value)
            for f in OFS_FIELDS:
                out[f] = NotApplicableBasis(
                    "Offer document gives the offer as a fresh issue only; its Offer for Sale size is NA. "
                    "No shares are offered for sale.", c)

        if not any(f in resolved for f in ANCHOR_FIELDS):
            basis = None
            if self.no_anchor:
                basis = NotApplicableBasis("Offer document states there is no anchor investor portion.", self.no_anchor)
            elif self.qib and self.anchor_pct and self.anchor_min:
                qib, c_qib = self.qib
                pct, c_pct = self.anchor_pct
                min_bid, c_min = self.anchor_min
                largest = qib * pct / Decimal(100)
                if largest < min_bid:
                    basis = NotApplicableBasis(
                        f"No anchor allocation is possible: the QIB portion is ₹{qib.normalize():f} lakh, so the "
                        f"largest anchor portion allowed ({pct.normalize():f}% of it) is ₹{largest.quantize(Decimal('0.01'))} "
                        f"lakh, below the minimum anchor bid of ₹{min_bid.normalize():f} lakh defined in the same "
                        f"document (PDF p.{c_min.pdf_page_index}; anchor share rule PDF p.{c_pct.pdf_page_index}).",
                        c_qib, [c_pct, c_min])
            if basis:
                for f in ANCHOR_FIELDS:
                    out[f] = basis

        if self.no_peers and not any(f in resolved for f in PEER_FIELDS):
            for f in PEER_FIELDS:
                out[f] = NotApplicableBasis(
                    "Offer document states that no listed company does a similar business, so it gives no peer comparison.", self.no_peers)

        flag = resolved.get("pure_ofs_na_flag")
        if (flag is not None and getattr(flag, "doc_type", None) in OFFER_DOC_TYPES
                and re.fullmatch(r"\s*(?:not applicable|nil|na)\s*", str(getattr(flag, "raw_value", "")), re.I)):
            c = Citation(flag.doc_id, flag.doc_name, flag.page_id, flag.pdf_page_index, flag.printed_page_label,
                         flag.verbatim_quote, flag.raw_value)
            for f in PROCEEDS_FIELDS:
                if f not in resolved:
                    out[f] = NotApplicableBasis(
                        "Offer document gives the offer as an offer for sale only. The company receives no money, "
                        "so there is no use of proceeds to plan.", c)

        if self.no_issue_rating and not any(f in resolved for f in ISSUE_RATING_FIELDS):
            for f in ISSUE_RATING_FIELDS:
                out[f] = NotApplicableBasis(
                    "Offer document states no credit rating is required for an equity-only issue. This concerns "
                    "the issue only; the issuer's own credit rating (PC-01) is not affected.", self.no_issue_rating)
        return out
