import { useState, type FormEvent } from "react";
import { apiClient } from "../api/client";
import type { DocumentSummary, Phase3EvaluationSummary } from "../types/auditor";
import { IDLE, InlineStatus, errorText, type InlineState } from "./InlineStatus";

interface AnnualLimitFormProps {
  dealId: string;
  summary: Phase3EvaluationSummary;
  documents: DocumentSummary[];
  /** Why the reviewer cannot act now (not signed in, read-only), or null. */
  blockReason: string | null;
  onSaved: () => Promise<void>;
}

const EMPTY = {
  financial_year: "", approved_limit_cr: "", utilised_cr: "", clause_ref: "",
  limit_doc_id: "", limit_page: "1", usage_doc_id: "", usage_page: "1", reason: "", source_choice_reason: "",
};

/** PC-09 evidence for the current bid. The server checks the pages and works out the verdict. */
export function AnnualLimitForm({ dealId, summary, documents, blockReason, onSaved }: AnnualLimitFormProps) {
  const [form, setForm] = useState(EMPTY);
  const [basis, setBasis] = useState<"" | "ALLOTMENT" | "SUBSCRIPTION">("");
  const [state, setState] = useState<InlineState>(IDLE);
  // Fixed when the form opens, so evidence that arrives later cannot be signed off unseen.
  const [revision, setRevision] = useState(summary.evidence?.revision ?? "");
  const scenario = summary.active_scenario;
  const pending = summary.evidence?.pending_files ?? [];
  const evidenceChanged = revision !== (summary.evidence?.revision ?? "");
  const others = documents.filter((d) => d.is_active && ["INVESTMENT_POLICY", "EXPOSURE_SUMMARY"].includes(d.doc_type)
    && d.doc_id !== form.limit_doc_id && d.doc_id !== form.usage_doc_id);
  const policies = documents.filter((d) => d.is_active && d.doc_type === "INVESTMENT_POLICY");
  const registers = documents.filter((d) => d.is_active && d.doc_type === "EXPOSURE_SUMMARY");

  if (!scenario) return <div className="banner">Create a bid scenario first. Annual evidence belongs to one bid version.</div>;

  if (pending.length > 0) return <div className="banner" role="alert">Extract the new evidence first: {pending.join(", ")}.</div>;
  if (evidenceChanged) {
    return (
      <div className="banner" role="alert">
        The evidence changed after this form was opened.{" "}
        <button type="button" className="btn btn-sm" onClick={() => { setForm(EMPTY); setBasis(""); setState(IDLE); setRevision(summary.evidence?.revision ?? ""); }}>
          Start again with the current files
        </button>
      </div>
    );
  }

  const text = (key: keyof typeof EMPTY, label: string, placeholder = "") => (
    <label className="form-field">
      <span className="form-label">{label} *</span>
      <input className="input" value={form[key]} placeholder={placeholder} required
        onChange={(e) => setForm({ ...form, [key]: e.target.value })} />
    </label>
  );
  const source = (key: "limit_doc_id" | "usage_doc_id", label: string, options: DocumentSummary[]) => (
    <label className="form-field">
      <span className="form-label">{label} *</span>
      <select className="select" value={form[key]} required onChange={(e) => setForm({ ...form, [key]: e.target.value })}>
        <option value="">{options.length ? "Choose a document" : "None uploaded"}</option>
        {options.map((d) => <option key={d.doc_id} value={d.doc_id}>{d.file_name}</option>)}
      </select>
    </label>
  );

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (blockReason) return setState({ kind: "error", text: blockReason });
    if (!basis) return setState({ kind: "error", text: "Choose what the limit counts." });
    setState({ kind: "busy", text: "Checking the cited pages…" });
    try {
      await apiClient.recordAnnualLimit(dealId, {
        ...form, basis, scenario_id: scenario.scenario_id,
        limit_page: Number(form.limit_page), usage_page: Number(form.usage_page),
        evidence_revision: revision, set_aside_doc_ids: others.map((d) => d.doc_id),
        source_choice_reason: others.length ? form.source_choice_reason : undefined,
      });
      setState({ kind: "ok", text: `Evidence recorded for bid v${scenario.scenario_ver}. PC-09 recalculated.` });
      await onSaved();
    } catch (err) {
      setState({ kind: "error", text: errorText(err, "Could not record the evidence.") });
    }
  };

  return (
    <div className="card card-focus">
      <div className="card-header">
        <h2 className="card-title">Annual limit evidence for bid v{scenario.scenario_ver} (PC-09)</h2>
      </div>
      <p className="stat-detail">
        Both amounts must be printed on the pages you cite. A new bid or a new document ends this review.
      </p>
      <form onSubmit={submit}>
        <div className="form-grid" style={{ gap: 10 }}>
          {text("financial_year", "Financial year", "e.g. FY27")}
          <label className="form-field">
            <span className="form-label">Limit counts *</span>
            <select className="select" value={basis} required onChange={(e) => setBasis(e.target.value as typeof basis)}>
              <option value="">Choose from the policy wording</option>
              <option value="ALLOTMENT">Amounts allotted</option>
              <option value="SUBSCRIPTION">Amounts applied for</option>
            </select>
          </label>
          {text("approved_limit_cr", "Approved limit (INR Cr)")}
          {text("clause_ref", "Policy clause", "e.g. Equity policy §4.2")}
          {source("limit_doc_id", "Policy document", policies)}
          {text("limit_page", "Page")}
          {text("utilised_cr", "Used before this bid (INR Cr)")}
          {source("usage_doc_id", "Exposure document", registers)}
          {text("usage_page", "Page")}
          {text("reason", "Rationale", "What you checked")}
        </div>
        {form.limit_doc_id && form.usage_doc_id && others.length > 0 && (
          <div className="subpanel">
            <div className="stat-detail">Not used for the annual limit: {others.map((d) => d.file_name).join(", ")}. They still count for the other checks.</div>
            {text("source_choice_reason", "Why these do not set the annual limit")}
          </div>
        )}
        <div className="form-actions">
          <button type="submit" className="btn btn-primary" disabled={state.kind === "busy"} title={blockReason ?? undefined}>
            Record evidence
          </button>
        </div>
        <InlineStatus state={state} />
      </form>
    </div>
  );
}
