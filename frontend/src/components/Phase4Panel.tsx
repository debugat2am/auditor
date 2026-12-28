import { useEffect, useState } from "react";
import { CheckCircle2, Download, FileSpreadsheet, FileText, Play } from "lucide-react";
import { apiClient, apiUrl } from "../api/client";
import { StatusPill } from "./StatusPill";
import { IDLE, InlineStatus, errorText, type InlineState } from "./InlineStatus";
import { PageStepper } from "./PageStepper";
import { formatIst } from "../lib/format";
import { actionLabel, metricLabel } from "../lib/labels";
import { KeyRisksCard } from "./KeyRisksCard";
import type { ExportBundleSummary, ExportHistoryItem } from "../types/auditor";

interface Phase4PanelProps {
  readOnly: boolean;
  /** False until extraction has produced fields (nothing to export yet). */
  canGenerate?: boolean;
  dealId: string;
  bundle: ExportBundleSummary | null;
  onBundleGenerated: (b: ExportBundleSummary) => Promise<void>;
}

function engineLabel(name: string): string {
  return name === "com" ? "Microsoft Office" : name === "libreoffice" ? "LibreOffice" : "no Office engine";
}

function shortNumber(v: unknown): string {
  if (v === null || v === undefined || v === "") return "—";
  const n = Number(v);
  if (!Number.isFinite(n)) return String(v);
  return n.toLocaleString("en-IN", { maximumFractionDigits: 4 });
}

export function Phase4Panel({ readOnly, canGenerate = true, dealId, bundle, onBundleGenerated }: Phase4PanelProps) {
  const [status, setStatus] = useState<InlineState>(IDLE);
  const [page, setPage] = useState(1);
  const [history, setHistory] = useState<ExportHistoryItem[]>([]);
  const runId = bundle?.export_run_id;
  useEffect(() => {
    apiClient.getExportHistory(dealId).then(setHistory, () => setHistory([]));
  }, [dealId, runId]);

  const handleGenerate = async () => {
    setStatus({ kind: "busy", text: "Building workbook, IC Note and reports, then recalculating and cross-checking them…" });
    try {
      const res = await apiClient.generateExports(dealId);
      const ok = res.excel_parity.all_parity_passed && res.docx_pdf_sync.sync_passed && res.number_lock.number_lock_passed;
      setStatus({
        kind: ok ? "ok" : "error",
        text: ok
          ? `Pack ${res.export_run_id} generated: all three integrity checks passed.`
          : `Pack ${res.export_run_id} generated with warnings: see the check cards below.`,
      });
      setPage(1);
      await onBundleGenerated(res);
    } catch (e) {
      setStatus({ kind: "error", text: errorText(e, "Export generation failed.") });
    }
  };

  const previews = bundle?.docx_pdf_sync.preview_image_urls ?? [];
  const sync = bundle?.docx_pdf_sync;
  const parity = bundle?.excel_parity;
  const nl = bundle?.number_lock;

  return (
    <div>
      {bundle?.stale_since && (
        <div className="banner banner-critical" role="alert">
          <strong>Outdated export.</strong> {actionLabel(bundle.stale_reason ?? "CASE_UPDATED")} on {formatIst(bundle.stale_since)}.
          The checks and downloads below belong to the earlier run. {readOnly ? "Ask the case owner for an updated pack." : "Generate a new pack before review."}
        </div>
      )}
      {bundle?.review_status && (
        <div className="banner" role="status">
          <strong>{bundle.review_status.heading}.</strong> Printed on the first page of the note, workbook and exception report.
          Evidence revision <span className="mono">{bundle.review_status.evidence_revision}</span>
          {bundle.review_status.scenario_version && `, bid v${bundle.review_status.scenario_version}`}
          {bundle.review_status.pending_files.length > 0 && `. Not extracted: ${bundle.review_status.pending_files.join(", ")}`}
        </div>
      )}
      <div className="strip" role="note">
        <span>
          {bundle?.provisional_notice ??
            "The workbook and IC Note follow the proposed 10-tab and 10-section structures, pending reconciliation with the bank's own templates. Rules without verified policy text stay marked provisional."}
          {bundle?.is_synthetic_demo && <strong> Synthetic test case: not Tonbo Imaging or AU Bank data.</strong>}
        </span>
      </div>

      <div className="page-header" style={{ marginBottom: 14 }}>
        <div>
          <h2 className="page-title" style={{ fontSize: "1.0625rem" }}>Deliverable pack</h2>
          <p className="page-subtitle">
            Workbook, IC Note (DOCX + PDF), exception report and audit trail, generated together under one run ID and cross-checked.
          </p>
          {bundle && <p className="subtle-id">Last run {bundle.export_run_id} · {formatIst(bundle.generated_at)}</p>}
        </div>
        <div>
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => void handleGenerate()}
            disabled={readOnly || status.kind === "busy" || !canGenerate}
            title={!canGenerate ? "Run cited extraction (step 03) first" : undefined}
          >
            <Play size={14} />
            <span>{status.kind === "busy" ? "Generating…" : bundle ? "Regenerate pack" : "Generate pack"}</span>
          </button>
          <InlineStatus state={status} />
        </div>
      </div>

      <KeyRisksCard dealId={dealId} readOnly={readOnly} />

      {!bundle && (
        <div className="banner">{canGenerate ? "No pack generated yet for this case." : "Nothing to export yet: upload documents and run cited extraction first."}</div>
      )}

      {bundle && sync && parity && nl && (
        <>
          <div className="grid-3">
            <div className="card" style={{ marginBottom: 0 }}>
              <div className="card-header">
                <span className="card-title">Number-Lock</span>
                <CheckCircle2 size={15} />
              </div>
              <StatusPill code={nl.number_lock_passed ? "PASS" : "FAIL"} label={nl.number_lock_passed ? "Every number traced" : "Untraced numbers found"} />
              <div className="stat-detail" style={{ marginTop: 6 }}>
                {nl.tokens_referenced} figures in the IC Note, each bound to cited evidence or a calculation ·{" "}
                {nl.unbound_literal_violations.length} untraced
              </div>
            </div>

            <div className="card" style={{ marginBottom: 0 }}>
              <div className="card-header">
                <span className="card-title">Workbook parity</span>
                <FileSpreadsheet size={15} />
              </div>
              <StatusPill code={parity.all_parity_passed ? "PASS" : "FAIL"} label={parity.all_parity_passed ? `${parity.parity_checks.length} of ${parity.parity_checks.length} cells match` : "Mismatch"} />
              <div className="stat-detail" style={{ marginTop: 6 }}>
                Recalculated in {engineLabel(parity.recalc_backend)} and compared with Python · formula errors: {parity.formula_error_cells.length}
                {parity.formula_cell_count != null && ` · ${parity.formula_cells_not_compared?.length ?? 0} of ${parity.formula_cell_count} formulas scanned but not compared`}
              </div>
            </div>

            <div className="card" style={{ marginBottom: 0 }}>
              <div className="card-header">
                <span className="card-title">IC Note DOCX ↔ PDF</span>
                <FileText size={15} />
              </div>
              <StatusPill code={sync.sync_passed ? "PASS" : "CONDITIONAL"} label={sync.sync_passed ? `In sync · ${sync.pdf_page_count} pages` : "Sync warning"} />
              <div className="stat-detail" style={{ marginTop: 6 }}>
                Section headings {sync.headings_matched}/{sync.headings_total} · contents page {sync.toc_updated ? "populated" : "missing"} ·
                page numbers {sync.headers_footers_updated ? "rendered" : "missing"} · bookmarks {sync.bookmarks_exported ? "yes" : "no"}
              </div>
              {sync.issues.length > 0 && <div className="inline-error">{sync.issues.join(" ")}</div>}
            </div>
          </div>

          <div className="card">
            <div className="card-header">
              <h3 className="card-title">Files ({bundle.artifacts.length})</h3>
            </div>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Deliverable</th>
                    <th>Format</th>
                    <th>File</th>
                    <th className="num">Size</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {bundle.artifacts.map((art) => (
                    <tr key={art.key}>
                      <td><strong>{art.label}</strong></td>
                      <td><span className="pill">{art.format}</span></td>
                      <td className="mono subtle-id">{art.file_name}</td>
                      <td className="num mono">{(art.size_bytes / 1024).toFixed(1)} KB</td>
                      <td style={{ textAlign: "right" }}>
                        <a className="btn btn-sm" href={apiUrl(art.download_url)} target="_blank" rel="noreferrer">
                          <Download size={13} />
                          <span>Download</span>
                        </a>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="split-2">
            <div className="card">
              <div className="card-header">
                <h3 className="card-title">IC Note preview</h3>
                {previews.length > 0 && <PageStepper current={page} total={previews.length} onChange={setPage} />}
              </div>
              {previews[page - 1] ? (
                <div className="crop-frame">
                  <img src={apiUrl(previews[page - 1])} alt={`IC Note page ${page} of ${previews.length}`} />
                </div>
              ) : (
                <div className="banner">No preview rendered (no Office engine available on the server).</div>
              )}
            </div>

            <div className="card">
              <div className="card-header">
                <h3 className="card-title">Workbook parity log</h3>
                <span className="stat-detail">Excel value vs Python value</span>
              </div>
              <div className="table-wrap" style={{ maxHeight: 520, overflowY: "auto" }}>
                <table>
                  <thead>
                    <tr>
                      <th>Metric</th>
                      <th className="num">Python</th>
                      <th className="num">Workbook</th>
                      <th>Result</th>
                    </tr>
                  </thead>
                  <tbody>
                    {parity.parity_checks.map((p, idx) => (
                      <tr key={idx}>
                        <td>
                          <strong>{metricLabel(String(p.metric_code))}</strong>
                          <div className="subtle-id mono">{String(p.excel_cell)}</div>
                        </td>
                        <td className="num mono" title={String(p.python_unrounded ?? "")}>{shortNumber(p.python_unrounded)}</td>
                        <td className="num mono" title={String(p.excel_evaluated ?? "")}>{shortNumber(p.excel_evaluated)}</td>
                        <td><StatusPill code={p.parity_ok ? "PASS" : "FAIL"} label={p.parity_ok ? "Match" : "Mismatch"} /></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        </>
      )}
      {history.length > 0 && (
        <div className="card">
          <div className="card-header"><h2 className="card-title">Historical packs ({history.length})</h2></div>
          <ul className="plain-list">
            {history.map((h) => (
              <li key={h.export_run_id}>
                {formatIst(h.generated_at)}: {h.heading}
                {h.scenario_version ? `, bid v${h.scenario_version}` : ""}{" "}
                {h.note_url && <a href={apiUrl(h.note_url)}>IC Note PDF</a>}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
