/** Prev / page number / Next — scales to 500+ page filings without a wall of buttons. */
export function PageStepper({ current, total, onChange }: { current: number; total: number; onChange: (n: number) => void }) {
  const clamp = (n: number) => Math.min(Math.max(1, n), Math.max(1, total));
  return (
    <div className="row-gap page-stepper">
      <button type="button" className="btn btn-sm" onClick={() => onChange(clamp(current - 1))} disabled={current <= 1}>
        Previous
      </button>
      <label className="stat-detail">
        Page{" "}
        <input
          className="input mono page-input"
          type="number"
          min={1}
          max={total}
          value={current}
          onChange={(e) => onChange(clamp(Number(e.target.value) || 1))}
          aria-label="Page number"
        />{" "}
        of {total}
      </label>
      <button type="button" className="btn btn-sm" onClick={() => onChange(clamp(current + 1))} disabled={current >= total}>
        Next
      </button>
    </div>
  );
}
