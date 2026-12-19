import { useState } from "react";
import { Eye, ScanText } from "lucide-react";
import { apiClient } from "../api/client";
import type { ReOcrResult, VisionFallbackResult } from "../types/auditor";

interface Props {
  readOnly: boolean;
  dealId: string;
  fieldId: string;
  docType?: string | null;
  confidentiality?: string | null;
  /** False when the field has no stored crop (nothing to re-read). */
  hasCrop?: boolean;
  /** Active LLM mode from /api/health; "offline" means no vision provider is configured. */
  llmMode?: string | null;
  onLogged?: () => void;
}

/** Re-OCR (local, alternate engine) and gated Vision fallback (public price-band ad crops only). */
export function FieldRereadActions({ readOnly, dealId, fieldId, docType, confidentiality, hasCrop = true, llmMode = null, onLogged }: Props) {
  const [busy, setBusy] = useState<"ocr" | "vision" | null>(null);
  const [ocr, setOcr] = useState<ReOcrResult | null>(null);
  const [vision, setVision] = useState<VisionFallbackResult | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const visionEligible = docType === "PRICE_BAND_AD" && confidentiality === "PUBLIC_FILING";
  const llmOffline = !llmMode || llmMode.toLowerCase() === "offline";
  const ocrBlock = readOnly ? "Read-only demo" : !hasCrop ? "No cropped evidence stored for this field" : null;
  const visionBlock = readOnly
    ? "Read-only demo"
    : !hasCrop
      ? "No cropped evidence stored for this field"
      : !visionEligible
        ? "Only public price-band ad crops may use the vision fallback; policy and exposure files never leave this machine."
        : llmOffline
          ? "Offline mode: no vision provider is configured on this server."
          : null;

  const run = async (kind: "ocr" | "vision") => {
    if (
      kind === "vision" &&
      typeof window !== "undefined" &&
      !window.confirm("Send this public price-band ad crop to the configured vision model for transcription?")
    ) {
      return;
    }
    setBusy(kind);
    setErr(null);
    try {
      if (kind === "ocr") setOcr(await apiClient.reOcrField(dealId, fieldId));
      else setVision(await apiClient.visionFallbackField(dealId, fieldId));
      onLogged?.();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Request failed");
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="reread-actions">
      <div className="form-label">Re-read this crop</div>
      <div className="row-gap">
        <button type="button" className="btn" disabled={ocrBlock !== null || busy !== null} title={ocrBlock ?? "Run a second local OCR engine on the stored crop (candidates only)"} onClick={() => void run("ocr")}>
          <ScanText size={13} /> <span>{busy === "ocr" ? "Reading…" : "Re-OCR crop"}</span>
        </button>
        <button
          type="button"
          className="btn"
          disabled={visionBlock !== null || busy !== null}
          title={visionBlock ?? "Vision fallback on this public price-band ad crop. Each use is audit-logged."}
          onClick={() => void run("vision")}
        >
          <Eye size={13} /> <span>{busy === "vision" ? "Reading…" : "Vision fallback"}</span>
        </button>
      </div>
      {(ocrBlock || visionBlock) && !err && <div className="reviewer-hint">{visionBlock && ocrBlock ? ocrBlock : visionBlock}</div>}
      {err && <div className="inline-error">{err}</div>}
      {ocr && (
        <div className="reread-result">
          {ocr.candidates.length === 0 ? (
            <span>{ocr.message || "No candidate text returned."}</span>
          ) : (
            ocr.candidates.map((c, i) => (
              <div key={i}>
                <strong>{c.engine}</strong> · {(c.confidence * 100).toFixed(0)}%
                {c.matches_stored_value ? " · matches stored value" : " · differs from stored value"}
                <div className="quote-box">{c.text || "(empty)"}</div>
              </div>
            ))
          )}
          <small>Candidates only. Apply a value through Manual Override with a rationale.</small>
        </div>
      )}
      {vision && (
        <div className="reread-result">
          <strong>Vision: {vision.status === "NOT_CONFIGURED" ? "not configured" : vision.status}</strong>
          {vision.message && <div>{vision.message}</div>}
          {vision.candidate_text && <div className="quote-box">{vision.candidate_text}</div>}
        </div>
      )}
    </div>
  );
}
