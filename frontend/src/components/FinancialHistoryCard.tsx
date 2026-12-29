import type { FinancialHistory } from "../types/auditor";

/** The figures the calculations use, one column per period, with the accounting basis of each period on top. */
export function FinancialHistoryCard({ history }: { history: FinancialHistory }) {
  const annual = history.basis.filter((_, i) => history.columns[i].startsWith("FY") && history.basis[i] !== "No figures");
  const mixed = new Set(annual).size > 1;
  return (
    <div className="card">
      <div className="card-header">
        <h2 className="card-title">Restated financials by year</h2>
        <span className="stat-detail">INR Crore. Point at a figure for its source page.</span>
      </div>
      <div className="table-wrap">
        <table className="history-table">
          <thead>
            <tr>
              <th scope="col">Line</th>
              {history.columns.map((c) => (
                <th key={c} scope="col" className="num">
                  {c}
                  {!c.startsWith("FY") && <div className="subtle-id">interim, not annualised</div>}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            <tr>
              <th scope="row">Accounting basis</th>
              {history.basis.map((b, i) => (
                <td key={history.columns[i]} className="num">
                  <span className={mixed && b === "Standalone" ? "pill pill-warn" : ""}>{b}</span>
                </td>
              ))}
            </tr>
            {history.rows.map((row) => (
              <tr key={row.label}>
                <th scope="row">{row.label}</th>
                {row.cells.map((cell, i) => (
                  <td key={history.columns[i]} className="num tabular" title={cell.source || undefined}>
                    {cell.text || <span className="subtle-id">Not read</span>}
                    {cell.corrected && <div className="subtle-id">corrected by a reviewer</div>}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="stat-detail" style={{ marginTop: 8 }}>{history.note}</p>
    </div>
  );
}
