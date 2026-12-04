import { useEffect, useState } from "react";
import { getJson } from "../lib/api";

type Metrics = { evaluations: number; observed: number; directional: number; pending: number;
  aligned: number; opposed: number; flat_directional: number; insufficient_data: number;
  scored_directional_sample: number; material_alignment_pct: number | null;
  directional_alignment_pct: number | null; observation_coverage_pct: number | null };
type Group = Metrics & { symbol: string; market: string; timeframe: string };
type Report = { totals: Metrics; groups: Group[]; scope: "watch_evaluations_only"; execution_authorized: false };
const countKeys = ["evaluations","observed","directional","pending","aligned","opposed","flat_directional","insufficient_data","scored_directional_sample"];
const rateKeys = ["material_alignment_pct","directional_alignment_pct","observation_coverage_pct"];
const record = (value: unknown): value is Record<string, unknown> => !!value && typeof value === "object" && !Array.isArray(value);
function metrics(value: unknown) {
  return record(value) && countKeys.every(k => typeof value[k] === "number" && Number.isSafeInteger(value[k]) && Number(value[k]) >= 0)
    && rateKeys.every(k => value[k] === null || (typeof value[k] === "number" && Number.isFinite(value[k]) && Number(value[k]) >= 0 && Number(value[k]) <= 100));
}
function parse(value: unknown): Report {
  if (!record(value) || value.scope !== "watch_evaluations_only" || value.execution_authorized !== false ||
      !metrics(value.totals) || !Array.isArray(value.groups) || !value.groups.every(g => metrics(g) && record(g)
        && ["symbol","market","timeframe"].every(k => typeof g[k] === "string"))) throw new Error("Invalid risk performance report");
  return value as unknown as Report;
}
const pct = (n: number | null) => n === null ? "Unknown" : n.toFixed(1) + "%";

export function NewsRiskPerformancePanel() {
  const [symbol, setSymbol] = useState("");
  const [days, setDays] = useState("30");
  const [request, setRequest] = useState<{symbol: string; days: string; revision: number} | null>(null);
  const [report, setReport] = useState<Report | null>(null);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!request) return;
    const controller = new AbortController();
    setReport(null); setFailed(false); setLoading(true);
    const query = new URLSearchParams({days: request.days});
    if (request.symbol) query.set("symbol", request.symbol);
    getJson<unknown>("/api/news/risk-performance?" + query.toString(), controller.signal)
      .then(parse).then(value => { if (!controller.signal.aborted) setReport(value); })
      .catch(() => { if (!controller.signal.aborted) setFailed(true); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [request]);
  return <section className="panel" aria-labelledby="news-risk-performance-title">
    <h2 id="news-risk-performance-title">AI watch observation performance</h2>
    <p>Persisted reaction observations only. Alignment is not trading win rate or P&amp;L.</p>
    <form onSubmit={event => { event.preventDefault(); setRequest(prev => ({symbol: symbol.trim().toUpperCase(), days, revision: (prev?.revision ?? 0) + 1})); }}>
      <label>Performance symbol <input value={symbol} maxLength={20} pattern="[A-Za-z0-9]*" onChange={e => setSymbol(e.target.value)} placeholder="All pairs" /></label>{" "}
      <label>Observation window <select value={days} onChange={e => setDays(e.target.value)}>{["7","30","90"].map(d => <option key={d} value={d}>{d} days</option>)}</select></label>{" "}
      <button type="submit" className="button button-secondary" disabled={loading}>{request ? "Refresh performance" : "Load performance"}</button>
    </form>
    {loading && <p role="status">Loading observation performance…</p>}
    {failed && <p role="alert">Observation performance unavailable.</p>}
    {report && <>
      <div className="metrics-grid">
        {[
          ["Watch evaluations", report.totals.evaluations],
          ["Reaction coverage", pct(report.totals.observation_coverage_pct)],
          ["Directional alignment (includes flat)", pct(report.totals.directional_alignment_pct)],
          ["Scored directional sample", report.totals.scored_directional_sample],
        ].map(([name, value]) => <article className="metric-card" key={name}><div className="metric-top">{name}</div><div className="metric-value">{value}</div></article>)}
      </div>
      <p>Not observed: {report.totals.pending}. Insufficient data: {report.totals.insufficient_data}. Material-only alignment: {pct(report.totals.material_alignment_pct)}.</p>
      {report.groups.length === 0 ? <p>No watch observations in this window.</p> : <div className="table-scroll"><table className="news-table" aria-label="AI watch performance by pair">
        <thead><tr>{["Pair","Market / TF","Watches","Observed","Aligned","Opposed","Flat","Scored","Alignment"].map(h => <th scope="col" key={h}>{h}</th>)}</tr></thead>
        <tbody>{report.groups.map(g => <tr key={[g.symbol,g.market,g.timeframe].join(":")}><td>{g.symbol}</td><td>{g.market} / {g.timeframe}</td><td>{g.evaluations}</td><td>{g.observed}</td><td>{g.aligned}</td><td>{g.opposed}</td><td>{g.flat_directional}</td><td>{g.scored_directional_sample}</td><td>{pct(g.directional_alignment_pct)}</td></tr>)}</tbody>
      </table></div>}
    </>}
  </section>;
}
