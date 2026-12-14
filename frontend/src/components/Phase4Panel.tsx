import { useState } from "react";
import { CheckCircle2, Download, FileSpreadsheet, FileText, Play, ShieldAlert } from "lucide-react";
import { apiClient, apiUrl } from "../api/client";
import type { ExportBundleSummary } from "../types/auditor";

interface Phase4PanelProps {
  readOnly: boolean;
  dealId: string;
  bundle: ExportBundleSummary | null;
  onBundleGenerated: (b: ExportBundleSummary) => Promise<void>;
}

export function Phase4Panel({ readOnly, dealId, bundle, onBundleGenerated }: Phase4PanelProps) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [activePreviewIdx, setActivePreviewIdx] = useState(0);

  const handleGenerate = async () => {
    setBusy(true);
    setErr(null);
    setMsg(null);
    try {
      const res = await apiClient.generateExports(dealId, "analyst_default");
      setMsg(
        `Export Pack ${res.export_run_id} built cleanly: Excel Parity=${res.excel_parity.all_parity_passed ? "PASS" : "FAIL"}, DOCX/PDF Sync=${res.docx_pdf_sync.sync_passed ? "MATCHED" : "ISSUE"}, Number-Lock=${res.number_lock.number_lock_passed ? "PASS" : "FAIL"}.`
      );
      setActivePreviewIdx(0);
      await onBundleGenerated(res);
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Export bundle generation failed.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <div className="banner">
        <ShieldAlert size={13} style={{ verticalAlign: "middle", marginRight: 6 }} />
        <strong>Template &amp; Governance Notice:</strong>{" "}
        {bundle?.provisional_notice ??
          "All deliverables use the proposed 10-tab XLSX and 10-section IC Note structures subject to Day-1 reconciliation with AU Bank templates. Unverified policy rules remain marked PROVISIONAL."}
        {bundle && (
          <div style={{ display: "flex", gap: 8, marginTop: 8, flexWrap: "wrap" }}>
            {bundle.is_synthetic_demo && (
              <span className="pill pill-warn">HYPOTHETICAL SYNTHETIC TEST CASE — NOT TONBO OR AU BANK DATA</span>
            )}
            {bundle.has_unverified_clauses && (
              <span className="pill pill-warn">PROVISIONAL POLICY CLAUSES (DAY-1 VERIFICATION PENDING)</span>
            )}
          </div>
        )}
      </div>

      {msg && (
        <div className="banner" style={{ borderColor: "#09090b", color: "#09090b" }}>
          {msg}
        </div>
      )}
      {err && (
        <div className="banner banner-critical">
          {err}
        </div>
      )}

      <div className="page-header" style={{ marginBottom: 14 }}>
        <div>
          <h2 className="page-title" style={{ fontSize: "1.0625rem" }}>
            Synchronized Deliverable Bundle (XLSX, DOCX, PDF, Exception Report &amp; Audit Trail)
          </h2>
          <p className="page-subtitle">
            Generates all 4 UC2 outputs under one Export Run ID with formula recalculation parity and PDF synchronization.
          </p>
        </div>
        <button type="button" className="btn btn-primary" onClick={() => void handleGenerate()} disabled={readOnly || busy}>
          <Play size={14} />
          <span>{busy ? "Generating Export Pack..." : "Generate Synchronized Export Pack"}</span>
        </button>
      </div>

      {bundle && (
        <>
          <div className="grid-3">
            <div className="card" style={{ marginBottom: 0 }}>
              <div className="card-header">
                <span className="card-title">Number-Lock Citation Audit</span>
                <CheckCircle2 size={15} />
              </div>
              <div className="stat-value">
                <span className={`pill ${bundle.number_lock.number_lock_passed ? "pill-dark" : "pill-err"}`}>
                  {bundle.number_lock.number_lock_passed ? "PASS · ZERO UNBOUND NUMBERS" : "VIOLATION DETECTED"}
                </span>
              </div>
              <div className="stat-detail mono">
                Registered Tokens: {bundle.number_lock.tokens_registered} · Bound References:{" "}
                {bundle.number_lock.tokens_referenced}
                <br />
                Unbound Violations: {bundle.number_lock.unbound_literal_violations.length}
              </div>
            </div>

            <div className="card" style={{ marginBottom: 0 }}>
              <div className="card-header">
                <span className="card-title">
                  {bundle.excel_parity.recalc_backend === "com"
                    ? "Excel COM Recalculation Parity"
                    : "Spreadsheet Formula Recalculation Parity"}
                </span>
                <FileSpreadsheet size={15} />
              </div>
              <div className="stat-value">
                <span className={`pill ${bundle.excel_parity.all_parity_passed ? "pill-dark" : "pill-err"}`}>
                  {bundle.excel_parity.all_parity_passed
                    ? `PASS · ${bundle.excel_parity.parity_checks.length} CELLS MATCHED`
                    : "PARITY MISMATCH"}
                </span>
              </div>
              <div className="stat-detail mono">
                Backend: {bundle.excel_parity.recalc_backend} · Excel Errors:{" "}
                {bundle.excel_parity.formula_error_cells.length}
                <br />
                Checks Read Back: {bundle.excel_parity.parity_checks.length}
              </div>
            </div>

            <div className="card" style={{ marginBottom: 0 }}>
              <div className="card-header">
                <span className="card-title">DOCX ↔ PDF Synchronization</span>
                <FileText size={15} />
              </div>
              <div className="stat-value">
                <span className={`pill ${bundle.docx_pdf_sync.sync_passed ? "pill-dark" : "pill-warn"}`}>
                  {bundle.docx_pdf_sync.sync_passed
                    ? `SYNCED · ${bundle.docx_pdf_sync.pdf_page_count} PAGES`
                    : "SYNC WARNING"}
                </span>
              </div>
              <div className="stat-detail mono">
                Headings: {bundle.docx_pdf_sync.headings_matched}/{bundle.docx_pdf_sync.headings_total} · Bookmarks:{" "}
                {String(bundle.docx_pdf_sync.bookmarks_exported)}
                <br />
                TOC Updated: {String(bundle.docx_pdf_sync.toc_updated)} · Headers/Footers:{" "}
                {String(bundle.docx_pdf_sync.headers_footers_updated)}
              </div>
            </div>
          </div>

          <div className="card">
            <div className="card-header">
              <h3 className="card-title">Downloadable Deliverables (Run: {bundle.export_run_id})</h3>
              <span className="pill">{bundle.artifacts.length} Files Generated</span>
            </div>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Deliverable</th>
                    <th>Format</th>
                    <th>Filename</th>
                    <th>Size</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {bundle.artifacts.map((art) => (
                    <tr key={art.key}>
                      <td>
                        <strong>{art.label}</strong>
                      </td>
                      <td>
                        <span className="pill">{art.format}</span>
                      </td>
                      <td className="mono">{art.file_name}</td>
                      <td className="mono tabular">{(art.size_bytes / 1024).toFixed(1)} KB</td>
                      <td style={{ textAlign: "right" }}>
                        <a className="btn" href={apiUrl(art.download_url)} target="_blank" rel="noreferrer">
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
                <h3 className="card-title">Excel Read-Back Formula Parity Log</h3>
                <span className="pill">1:1 vs Python Decimal</span>
              </div>
              <div className="table-wrap" style={{ maxHeight: 420, overflowY: "auto" }}>
                <table>
                  <thead>
                    <tr>
                      <th>Metric &amp; Excel Cell</th>
                      <th>Python Decimal</th>
                      <th>Excel Evaluated</th>
                      <th>Parity</th>
                    </tr>
                  </thead>
                  <tbody>
                    {bundle.excel_parity.parity_checks.map((p, idx) => (
                      <tr key={idx}>
                        <td className="mono" style={{ fontSize: "0.75rem" }}>
                          <strong>{String(p.metric_code)}</strong>
                          <div>{String(p.excel_cell)}</div>
                        </td>
                        <td className="mono" style={{ fontSize: "0.6875rem" }}>
                          {String(p.python_unrounded ?? "N/A")}
                        </td>
                        <td className="mono" style={{ fontSize: "0.6875rem" }}>
                          {String(p.excel_evaluated ?? "None")}
                        </td>
                        <td>
                          <span className={`pill ${p.parity_ok ? "pill-dark" : "pill-err"}`}>
                            {p.parity_ok ? "MATCH" : "MISMATCH"}
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>

            <div className="card">
              <div className="card-header">
                <h3 className="card-title">IC Note Synchronized PDF Preview</h3>
                <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                  {bundle.docx_pdf_sync.preview_image_urls.map((_, i) => (
                    <button
                      key={i}
                      type="button"
                      className={`btn ${activePreviewIdx === i ? "btn-primary" : ""}`}
                      onClick={() => setActivePreviewIdx(i)}
                    >
                      Page {i + 1}
                    </button>
                  ))}
                </div>
              </div>
              {bundle.docx_pdf_sync.preview_image_urls[activePreviewIdx] ? (
                <div className="crop-frame">
                  <img
                    src={apiUrl(bundle.docx_pdf_sync.preview_image_urls[activePreviewIdx])}
                    alt={`IC Note Preview Page ${activePreviewIdx + 1}`}
                  />
                </div>
              ) : (
                <div className="banner">No preview image rendered.</div>
              )}
            </div>
          </div>
        </>
      )}
    </div>
  );
}
