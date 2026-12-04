import { useEffect, useState } from "react";
import { getJson } from "../lib/api";
import { NewsMarketReconciliation } from "./NewsMarketReconciliation";
import { NewsSourceReviewPanel } from "./NewsSourceReviewPanel";

type RiskRow = {
  id: number; symbol: string; market: string; timeframe: string; status: string;
  evaluated_at: string; candle_close_ms: number | null;
  evidence: Record<string, unknown>; model_output: Record<string, unknown> | null;
  reaction?: Record<string, unknown> | null;
};
type Page = { evaluations: RiskRow[]; next_before_id: number | null };
const statuses = ["watch_only", "market_data_unavailable", "model_output_unavailable", "no_directional_signal", "model_candidate"];
const record = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
function parsePage(value: unknown): Page {
  if (!record(value) || !Array.isArray(value.evaluations) ||
      !(value.next_before_id === null || (typeof value.next_before_id === "number" && Number.isSafeInteger(value.next_before_id) && value.next_before_id > 0)) ||
      !value.evaluations.every(row => record(row) && typeof row.id === "number" && Number.isSafeInteger(row.id) && row.id > 0 &&
        ["symbol", "market", "timeframe", "status", "evaluated_at"].every(k => typeof row[k] === "string") &&
        record(row.evidence) && (row.model_output === null || record(row.model_output)) &&
        (row.reaction === undefined || row.reaction === null || record(row.reaction)) &&
        (row.candle_close_ms === null || (typeof row.candle_close_ms === "number" && Number.isFinite(row.candle_close_ms))))) {
    throw new Error("Invalid risk evaluation response");
  }
  return value as unknown as Page;
}
function metric(value: unknown, suffix = "") {
  return typeof value === "number" && Number.isFinite(value) ? value.toLocaleString(undefined, {maximumFractionDigits: 6}) + suffix : "Unknown";
}
function label(value: unknown) { return typeof value === "string" ? value.replaceAll("_", " ") : "Unknown"; }
function stamp(value: string | number | null) {
  if (value === null) return "Unknown";
  const date = new Date(value);
  return Number.isFinite(date.getTime()) ? date.toLocaleString("en-GB", {timeZone: "Asia/Jakarta"}) : "Unknown";
}

export function NewsRiskPanel({ isAdmin = false }: { isAdmin?: boolean }) {
  const [enabled, setEnabled] = useState(false);
  const [symbol, setSymbol] = useState("");
  const [status, setStatus] = useState("");
  const [query, setQuery] = useState({symbol: "", status: "", cursor: null as number | null, revision: 0});
  const [page, setPage] = useState<Page | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(false);
  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    setLoading(true); setError(false); setPage(null);
    const params = new URLSearchParams({limit: "50"});
    if (query.symbol) params.set("symbol", query.symbol);
    if (query.status) params.set("status", query.status);
    if (query.cursor !== null) params.set("before_id", String(query.cursor));
    getJson<unknown>("/api/news/risk-evaluations?" + params.toString(), controller.signal)
      .then(parsePage).then(result => { if (!controller.signal.aborted) setPage(result); })
      .catch(() => { if (!controller.signal.aborted) setError(true); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [enabled, query]);
  function apply() {
    setQuery(q => ({symbol: symbol.trim().toUpperCase(), status, cursor: null, revision: q.revision + 1}));
    setEnabled(true);
  }
  return <section className="panel" aria-labelledby="news-risk-title">
    <div className="panel-heading"><div><h2 id="news-risk-title">Market Risk Intelligence</h2>
      <p>Persisted evidence only. Watch and model candidates are not trade authorization. Times in WIB.</p></div>
      <button type="button" className="button button-secondary" onClick={apply} disabled={loading || !/^[A-Za-z0-9]{0,20}$/.test(symbol.trim())}>{enabled ? "Refresh risk history" : "Load risk history"}</button>
    </div>
    <form onSubmit={event => { event.preventDefault(); apply(); }}>
      <label>Risk symbol <input value={symbol} maxLength={20} pattern="[A-Za-z0-9]*" onChange={event => setSymbol(event.target.value)} placeholder="All symbols" /></label>{" "}
      <label>Risk status <select value={status} onChange={event => setStatus(event.target.value)}>
        <option value="">All statuses</option>{statuses.map(item => <option key={item} value={item}>{label(item)}</option>)}
      </select></label>{" "}
      <button className="button button-secondary" type="submit" disabled={loading}>Apply risk filters</button>
    </form>
    {!enabled && <p className="empty-state">Load risk history to inspect stored evaluations.</p>}
    {loading && <p role="status">Loading risk evaluations…</p>}
    {error && <p role="alert">Risk history unavailable. Check API and migration health, then refresh.</p>}
    {page && !page.evaluations.length && <p className="empty-state">No risk evaluations match these filters.</p>}
    {page && page.evaluations.map(row => {
      const ctx = record(row.evidence.market_context) ? row.evidence.market_context : {};
      const sources = Array.isArray(row.evidence.sources) ? row.evidence.sources.filter(record) : [];
      const l = record(row.evidence.liquidation_evidence) ? row.evidence.liquidation_evidence : null;
      const etf = record(row.evidence.etf_evidence) ? row.evidence.etf_evidence : null;
      const whale = record(row.evidence.whale_evidence) ? row.evidence.whale_evidence : null;
      const fusion = record(row.evidence.fusion) ? row.evidence.fusion : null;
      const confirmation = record(row.reaction?.confirmation) ? row.reaction.confirmation : null;
      return <details key={row.id} className="panel">
        <summary><strong>{row.symbol}</strong> · {row.market} · {row.timeframe} · {label(row.status)} · {stamp(row.evaluated_at)}</summary>
        <p>Verification: {label(row.evidence.verification)} · Closed candle: {stamp(row.candle_close_ms)}</p>
        {fusion && <section>
          <h3>Deterministic evidence assessment</h3>
          <p>{label(fusion.market_state)} · Price direction: {label(fusion.price_direction)}</p>
          <p>Open interest: {label(fusion.open_interest_direction)} · ETF reported flow direction: {label(fusion.etf_reported_flow_direction)}</p>
          <p>Exact publication references: {metric(fusion.exact_primary_reference_count)}</p>
          {Array.isArray(fusion.observations) && <ul>{fusion.observations.filter((item): item is string => typeof item === "string").map(item => <li key={item}>{label(item)}</li>)}</ul>}
          <small>Ruleset: {label(fusion.ruleset)}. Not a probability, claim verification or causal conclusion.</small>
        </section>}
        <div className="metrics-grid">
          {[
            ["Return (1 candle)", metric(ctx.return_1_candle_pct, "%")],
            ["Relative volume", metric(ctx.relative_volume_20_median, "×")],
            ["Open interest change (~1h)", metric(ctx.oi_change_1h_pct, "%")],
            ["Settled funding rate (decimal)", metric(ctx.settled_funding_rate)],
          ].map(([name, value]) => <article className="metric-card" key={name}><div className="metric-top">{name}</div><div className="metric-value">{value}</div></article>)}
        </div>
        {etf && <section>
          <h3>US spot ETF net flow (provider reported)</h3>
          <p>{label(etf.asset)} · {label(etf.status)} · Trading day: {label(etf.trading_day)}</p>
          <p>Net flow: {metric(etf.net_flow_usd, " USD")} · Retrieved: {typeof etf.retrieved_ms === "number" ? stamp(etf.retrieved_ms) : "Unknown"}</p>
          {etf.newer_unknown_day === true && <p>Newer trading day flow is unknown.</p>}
          <small>SoSoValue reported data; not independently verified, not AUM change or proof of spot selling.</small>
        </section>}
        {whale && <section>
          <h3>Whale Alert transfer observations (1h)</h3>
          <p>{label(whale.asset)} · {label(whale.status)} · Coverage unknown · Observed alerts: {metric(whale.observed_records)}</p>
          {record(whale.groups) && <ul>{Object.entries(whale.groups).filter(([,group]) => record(group)).map(([direction,group]) => {
            const g = group as Record<string, unknown>;
            return <li key={direction}>{label(direction)}: {metric(g.count)} alerts · Reported value: {metric(g.reported_value_usd, " USD")}</li>;
          })}</ul>}
          <p>Exchange net flow: Unknown. Provider labels are not independently verified. Transfers do not establish purchases or sales.</p>
        </section>}
        <p>Global actual liquidations: Unknown. Estimated heatmaps are not executed liquidation evidence.</p>
        {l && <section>
            <h3>Bybit reported liquidation observations (1h)</h3>
            <p>Coverage unknown · {label(l.status)} · Last event: {typeof l.last_event_ms === "number" ? stamp(l.last_event_ms) : "Unknown"}</p>
            <p>Observed records: {metric(l.observed_records)} · Long: {metric(l.long_records)} · Short: {metric(l.short_records)}</p>
            <p>Size × bankruptcy price proxy (USDT): Long {metric(l.long_size_at_bankruptcy_price_usdt)} · Short {metric(l.short_size_at_bankruptcy_price_usdt)}</p>
            <small>Not executed notional, complete market totals, or evidence of news causation.</small>
          </section>}
        <p>Post-evaluation reaction: {row.reaction ? label(row.reaction.status) : "Not observed"}. {row.reaction && <>Direction: {label(row.reaction.direction)} · Return: {metric(row.reaction.return_pct, "%")} · Move: {metric(row.reaction.move_atr, " ATR")}</>}</p>
        {confirmation && <section>
          <h3>Reaction research eligibility</h3>
          <p>{label(confirmation.status)} · Execution not authorized</p>
          {Array.isArray(confirmation.reasons) && <ul>{confirmation.reasons.filter((item): item is string => typeof item === "string").map(item => <li key={item}>{label(item)}</li>)}</ul>}
          <small>Historical candle availability at observation time has not been independently proven.</small>
        </section>}
        {record(ctx.market_read_receipt)&&<p>Initial market read: {label(ctx.market_read_receipt.status)} · {stamp(typeof ctx.market_read_receipt.read_completed_ms === "number" ? ctx.market_read_receipt.read_completed_ms : null)}</p>}
        {record(row.reaction?.market_read_receipt)&&<p>Reaction market read: {label(row.reaction.market_read_receipt.status)} · {stamp(typeof row.reaction.market_read_receipt.read_completed_ms === "number" ? row.reaction.market_read_receipt.read_completed_ms : null)}</p>}
        <NewsMarketReconciliation key={row.id} evaluationId={row.id} />
        <p>Reaction evidence is observational only; it does not verify a news claim or authorize execution.</p>
        <p>AI bias: {label(row.model_output?.bias)} · Confidence: {metric(row.model_output?.confidence)}</p>
        <p>{typeof row.model_output?.reasoning === "string" ? row.model_output.reasoning : "No model reasoning available."}</p>
        <ul>{sources.map((source, i) => <li key={i}>{typeof source.headline === "string" ? source.headline : "Unknown headline"} — {label(source.source)}{record(source.provenance) && <small> · {label(source.provenance.origin_kind)} · Reported host: {label(source.provenance.article_host)} · Claim not verified</small>}</li>)}</ul>
        {sources.some(s=>record(s.publication_verification)) && <section>
          <h3>Automated publication attribution</h3>
          <p>Exact archived official headline and URL only. This does not verify the underlying news claim or establish causation.</p>
          <ul>{sources.filter(s=>record(s.publication_verification)).map((s,i)=>{
            const v=s.publication_verification as Record<string,unknown>;
            return <li key={i}>{String(s.headline??"Unknown")} — {label(v.status)}</li>;
          })}</ul>
        </section>}
        {sources.some(s => Array.isArray(s.primary_matches) && s.primary_matches.length > 0) && <section>
          <h3>Primary publication references</h3>
          <p>Reference or title matches only; claims remain unverified.</p>
          {sources.flatMap(s => Array.isArray(s.primary_matches) ? s.primary_matches.filter(record).map((p, i) =>
            <article key={String(s.id) + ":" + i}>
              <strong>{label(p.source)} · {label(p.match)}</strong>
              <p>{typeof p.headline === "string" ? p.headline : "Unknown"}</p>
              <p>Scope: {label(p.scope)} · Retrieved: {typeof p.retrieved_at === "string" ? stamp(p.retrieved_at) : "Unknown"}</p>
              <p>Reference: {typeof p.url === "string" ? p.url : "Unknown"}</p>
            </article>) : [])}
        </section>}
        {isAdmin && <NewsSourceReviewPanel evaluationId={row.id} sources={sources.flatMap(s =>
          s.category === "crypto_news" && typeof s.id === "number" && Number.isSafeInteger(s.id) && s.id > 0 && typeof s.headline === "string"
            ? [{id: s.id, headline: s.headline}] : [])} />}
      </details>;
    })}
    {page && <div><button type="button" className="button button-secondary" disabled={query.cursor === null} onClick={() => setQuery(q => ({...q, cursor: null}))}>Latest risk evaluations</button>{" "}
      <button type="button" className="button button-secondary" disabled={page.next_before_id === null} onClick={() => setQuery(q => ({...q, cursor: page.next_before_id}))}>Older risk evaluations</button></div>}
  </section>;
}
