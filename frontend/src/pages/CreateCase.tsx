import { useState, type FormEvent } from "react";
import { ArrowLeft, CheckCircle2 } from "lucide-react";
import type { CaseCreate } from "../types/tracenote";

interface CreateCaseProps {
  onCancel: () => void;
  onSubmit: (payload: CaseCreate) => Promise<void>;
}

export function CreateCase({ onCancel, onSubmit }: CreateCaseProps) {
  const [issuerName, setIssuerName] = useState("");
  const [segment, setSegment] = useState<"MAINBOARD" | "SME">("MAINBOARD");
  const [offerType, setOfferType] = useState<"FRESH" | "OFS" | "MIXED" | "UNKNOWN">("UNKNOWN");
  const [asOfDate, setAsOfDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [preparedBy, setPreparedBy] = useState("analyst_default");
  const [isSyntheticDemo, setIsSyntheticDemo] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (issuerName.trim().length < 2) {
      setError("Please enter an issuer name (at least 2 characters).");
      return;
    }
    setError(null);
    setSubmitting(true);
    try {
      await onSubmit({
        issuer_name: issuerName.trim(),
        segment,
        offer_type: offerType,
        appraisal_as_of_date: asOfDate,
        prepared_by: preparedBy.trim() || "analyst_default",
        is_synthetic_demo: isSyntheticDemo,
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create IPO case.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">Create IPO Appraisal Case</h1>
          <p className="page-subtitle">
            Initializes a persistent Deal workspace and writes a CASE_CREATED entry to the SQLite audit ledger.
          </p>
        </div>
        <button type="button" className="btn" onClick={onCancel}>
          <ArrowLeft size={14} />
          <span>Back to Cases</span>
        </button>
      </div>

      <div className="card" style={{ maxWidth: 760 }}>
        <div className="banner">
          <strong>Governance Notice:</strong> Do not enter fabricated production Tonbo metrics. Mark test or evaluation runs clearly as synthetic demo cases until verified source filings are uploaded in Phase 2.
        </div>

        {error && (
          <div className="banner banner-critical">
            {error}
          </div>
        )}

        <form onSubmit={handleSubmit}>
          <div className="form-grid">
            <div className="form-field full">
              <label className="form-label" htmlFor="issuer-name">
                Issuer Legal Name *
              </label>
              <input
                id="issuer-name"
                className="input"
                type="text"
                required
                placeholder="e.g., Synthetic Demo Issuer Ltd (or Tonbo Imaging Ltd once verified RHP is uploaded)"
                value={issuerName}
                onChange={(e) => setIssuerName(e.target.value)}
              />
            </div>

            <div className="form-field">
              <label className="form-label" htmlFor="segment">
                Listing Segment
              </label>
              <select
                id="segment"
                className="select"
                value={segment}
                onChange={(e) => setSegment(e.target.value as "MAINBOARD" | "SME")}
              >
                <option value="MAINBOARD">MAINBOARD</option>
                <option value="SME">SME</option>
              </select>
            </div>

            <div className="form-field">
              <label className="form-label" htmlFor="offer-type">
                Offer Structure Classification
              </label>
              <select
                id="offer-type"
                className="select"
                value={offerType}
                onChange={(e) =>
                  setOfferType(e.target.value as "FRESH" | "OFS" | "MIXED" | "UNKNOWN")
                }
              >
                <option value="UNKNOWN">UNKNOWN (Pending RHP Verification)</option>
                <option value="FRESH">FRESH ISSUE ONLY</option>
                <option value="OFS">OFFER FOR SALE ONLY</option>
                <option value="MIXED">MIXED (FRESH + OFS)</option>
              </select>
            </div>

            <div className="form-field">
              <label className="form-label" htmlFor="as-of-date">
                Appraisal As-Of Date (Exposure Cut-Off) *
              </label>
              <input
                id="as-of-date"
                className="input mono"
                type="date"
                required
                value={asOfDate}
                onChange={(e) => setAsOfDate(e.target.value)}
              />
            </div>

            <div className="form-field">
              <label className="form-label" htmlFor="prepared-by">
                Prepared By (Analyst ID)
              </label>
              <input
                id="prepared-by"
                className="input mono"
                type="text"
                value={preparedBy}
                onChange={(e) => setPreparedBy(e.target.value)}
              />
            </div>

            <div className="form-field full">
              <label className="checkbox-row">
                <input
                  type="checkbox"
                  checked={isSyntheticDemo}
                  onChange={(e) => setIsSyntheticDemo(e.target.checked)}
                />
                <span>
                  Tag this workspace as a <strong>Synthetic / Test Demo Case</strong> (mandatory whenever real bank exposure sheets or complete RHP filings are absent)
                </span>
              </label>
            </div>
          </div>

          <div style={{ display: "flex", justifyContent: "flex-end", gap: 10, marginTop: 20 }}>
            <button type="button" className="btn" onClick={onCancel} disabled={submitting}>
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={submitting}>
              <CheckCircle2 size={14} />
              <span>{submitting ? "Creating..." : "Create Appraisal Case"}</span>
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
