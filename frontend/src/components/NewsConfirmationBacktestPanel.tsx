import { useEffect, useRef, useState } from "react";
import { getJson, postJson } from "../lib/api";
import { NewsProspectiveValidationPanel } from "./NewsProspectiveValidationPanel";
import { NewsPromotionReviewPanel } from "./NewsPromotionReviewPanel";

const object = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
const finite = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);
const count = (v: unknown): v is number => finite(v) && Number.isSafeInteger(v) && v >= 0;
const fmt = (v: unknown, suffix = "") => finite(v) ? v.toLocaleString(undefined,{maximumFractionDigits:6}) + suffix : "—";
const stamp = (v: unknown) => finite(v) && Number.isFinite(new Date(v).getTime()) ? new Date(v).toISOString() : "—";
const defaults = {symbol:"BTCUSDT",market:"futures",timeframe:"15m",days:"7",limit:"100",
  initial_equity:"5000",risk_pct:"1",stop_atr:"2",target_r:"2",max_hold_bars:"12",fee_rate:"",slippage_rate:""};
type Form = typeof defaults;
type Report = Record<string, unknown> & {trades: Record<string, unknown>[],settings: Record<string,unknown>,
  evaluation_dispositions:Record<string,unknown>,trade_dispositions:Record<string,unknown>};
type Request = {symbol:string,market:string,timeframe:string,as_of:string,days:number,limit:number,
  initial_equity:number,risk_pct:number,stop_atr:number,target_r:number,max_hold_bars:number,fee_rate:number|null,slippage_rate:number|null,save_result:boolean};

function parseReport(value: unknown, request: Pick<Request,"symbol"|"market"|"timeframe"|"as_of"|"limit">): Report {
  if (!object(value) || value.scope !== "single_stream_confirmation_research" || value.execution_authorized !== false
    || (value.promotion_eligible !== undefined && value.promotion_eligible !== false)
    || value.symbol !== request.symbol || value.market !== request.market || value.timeframe !== request.timeframe
    || value.cutoff_ms !== Date.parse(request.as_of) || !object(value.settings)
    || !object(value.evaluation_dispositions) || !object(value.trade_dispositions)
    || !Array.isArray(value.trades) || !count(value.closed_trades) || value.closed_trades !== value.trades.length
    || value.trades.length > request.limit || !count(value.evaluations) || value.evaluations > request.limit
    || !count(value.research_candidates) || value.research_candidates > value.evaluations
    || value.closed_trades > value.research_candidates || typeof value.sample_complete !== "boolean"
    || typeof value.truncated !== "boolean" || typeof value.halted_on_incomplete_trade !== "boolean"
    || !value.trades.every(t => object(t) && count(t.evaluation_id) && finite(t.entry_ms) && finite(t.exit_ms)
      && t.entry_ms <= t.exit_ms && t.exit_ms <= Number(value.cutoff_ms)
      && ["LONG","SHORT"].includes(String(t.direction)) && finite(t.net_pnl)
      && finite(t.entry_exec_price) && finite(t.exit_exec_price) && finite(t.fees) && finite(t.equity_after))
    || !["net_pnl_after_recorded_costs","win_rate_pct","profit_factor","max_closed_trade_drawdown_pct","total_fees","recorded_funding_cost"].every(k => value[k] === null || finite(value[k]))) {
    throw new Error("Invalid research response");
  }
  return value as Report;
}
const numericFields: {key:keyof Form,label:string,min:number,max:number,step:number}[] = [
  {key:"days",label:"Research days",min:1,max:30,step:1},{key:"limit",label:"Evaluation limit",min:1,max:100,step:1},
  {key:"initial_equity",label:"Initial equity (quote units)",min:1,max:1e9,step:0.01},
  {key:"risk_pct",label:"Stop risk (%)",min:0.01,max:5,step:0.01},
  {key:"stop_atr",label:"Stop ATR",min:0.25,max:10,step:0.25},{key:"target_r",label:"Target R",min:0.25,max:10,step:0.25},
  {key:"max_hold_bars",label:"Maximum holding bars",min:1,max:100,step:1},
  {key:"fee_rate",label:"Fee rate (decimal, optional)",min:0,max:0.1,step:0.000001},
  {key:"slippage_rate",label:"Slippage rate (decimal, optional)",min:0,max:0.1,step:0.000001},
];
export function NewsConfirmationBacktestPanel({canRun}:{canRun:boolean}) {
  const [form,setForm]=useState<Form>(defaults);
  const [cutoff,setCutoff]=useState("");
  const [saveResult,setSaveResult]=useState(false);
  const [history,setHistory]=useState<Record<string,unknown>[]>([]);
  const [historyLoaded,setHistoryLoaded]=useState(false);
  const [historyCursor,setHistoryCursor]=useState<number|null>(null);
  const [historyBusy,setHistoryBusy]=useState(false);
  const [historyError,setHistoryError]=useState("");
  const [archived,setArchived]=useState<Report|null>(null);
  const historyActive=useRef<AbortController|null>(null);
  const [report,setReport]=useState<Report|null>(null);
  const [baseline,setBaseline]=useState<Report|null>(null);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const active=useRef<AbortController|null>(null);
  useEffect(()=>()=>{active.current?.abort();historyActive.current?.abort();},[]);
  useEffect(()=>{if(!canRun){active.current?.abort();active.current=null;setBusy(false);setReport(null);setBaseline(null);setError("");}},[canRun]);
  function change(key:keyof Form,value:string){setForm(f=>({...f,[key]:value}));}
  async function run(){
    if(!canRun || active.current) return;
    setError(""); setReport(null);
    const ms=cutoff.trim()?Date.parse(cutoff):Date.now()-1000;
    if(!Number.isFinite(ms)||ms>Date.now()||(cutoff.trim()&&!/(Z|[+-]\d\d:\d\d)$/i.test(cutoff.trim())) || !/^[A-Za-z0-9]{1,20}$/.test(form.symbol.trim())){
      setError("Enter a valid symbol and nonfuture ISO cutoff with timezone.");return;
    }
    for(const f of numericFields){
      const raw=form[f.key].trim();
      if(!raw && (f.key==="fee_rate"||f.key==="slippage_rate")) continue;
      const n=Number(raw);
      if(!raw||!Number.isFinite(n)||n<f.min||n>f.max||(f.step===1&&!Number.isInteger(n))){
        setError("Invalid "+f.label);return;
      }
    }
    const request:Request={symbol:form.symbol.trim().toUpperCase(),market:form.market,timeframe:form.timeframe,
      as_of:new Date(ms).toISOString(),days:Number(form.days),limit:Number(form.limit),initial_equity:Number(form.initial_equity),
      risk_pct:Number(form.risk_pct),stop_atr:Number(form.stop_atr),target_r:Number(form.target_r),max_hold_bars:Number(form.max_hold_bars),
      save_result:saveResult,fee_rate:form.fee_rate.trim()?Number(form.fee_rate):null,slippage_rate:form.slippage_rate.trim()?Number(form.slippage_rate):null};
    const controller=new AbortController();active.current=controller;setBusy(true);
    try{
      const value=await postJson<unknown>("/api/news/confirmation-backtest",request,controller.signal);
      if(!controller.signal.aborted) setReport(parseReport(value,request));
    }catch(cause){if(!controller.signal.aborted)setError(cause instanceof Error?cause.message:"Research backtest unavailable");}
    finally{if(active.current===controller){active.current=null;setBusy(false);}}
  }
  async function loadHistory(cursor:number|null){
    if(historyActive.current)return;
    const c=new AbortController();historyActive.current=c;setHistoryBusy(true);setHistoryError("");setArchived(null);
    setHistory([]);setHistoryLoaded(false);setHistoryCursor(null);
    try{
      const value=await getJson<unknown>("/api/news/confirmation-history?limit=20"+(cursor===null?"":"&before_id="+cursor),c.signal);
      if(!object(value)||value.promotion_eligible!==false||!Array.isArray(value.runs)||value.runs.length>20
        ||!value.runs.every(x=>object(x)&&count(x.id)&&x.id>0&&typeof x.symbol==="string"&&typeof x.market==="string"
          &&typeof x.timeframe==="string"&&typeof x.run_key==="string"&&/^[a-f0-9]{64}$/.test(x.run_key)&&finite(x.cutoff_ms)&&count(x.closed_trades)&&typeof x.sample_complete==="boolean")
        ||!(value.next_before_id===null||(count(value.next_before_id)&&value.next_before_id>0)))throw new Error("Invalid history response");
      if(!c.signal.aborted){setHistory(value.runs);setHistoryCursor(value.next_before_id);setHistoryLoaded(true);}
    }catch(e){if(!c.signal.aborted)setHistoryError(e instanceof Error?e.message:"Research history unavailable");}
    finally{if(historyActive.current===c){historyActive.current=null;setHistoryBusy(false);}}
  }
  async function openHistory(row:Record<string,unknown>){
    if(historyActive.current)return;
    const c=new AbortController();historyActive.current=c;setHistoryBusy(true);setHistoryError("");setArchived(null);
    try{
      const value=await getJson<unknown>(`/api/news/confirmation-history/${String(row.id)}`,c.signal);
      if(!object(value)||value.id!==row.id||value.promotion_eligible!==false||value.report_sha256!==row.run_key||!object(value.report)
        ||value.report.promotion_eligible!==false||value.report.strategy_name!=="news_ai_confirmation_research_v1")throw new Error("Invalid archived report");
      const parsed=parseReport(value.report,{symbol:String(row.symbol),market:String(row.market),timeframe:String(row.timeframe),
        as_of:new Date(Number(row.cutoff_ms)).toISOString(),limit:100});
      if(!c.signal.aborted)setArchived(parsed);
    }catch(e){if(!c.signal.aborted)setHistoryError(e instanceof Error?e.message:"Research report unavailable");}
    finally{if(historyActive.current===c){historyActive.current=null;setHistoryBusy(false);}}
  }
  return <section className="panel" aria-labelledby="news-confirmation-title">
    <div className="panel-heading"><div><h2 id="news-confirmation-title">News confirmation research backtest</h2>
      <p>Historical simulation only. Never opens paper positions, sends alerts or authorizes trading.</p></div></div>
    {!canRun ? <p>Admin or trader role required to run research.</p> : <>
      <form onSubmit={e=>{e.preventDefault();void run();}}>
        <fieldset disabled={busy}><legend>Research parameters</legend>
          <div className="metrics-grid">
            <label>Research symbol <input required maxLength={20} pattern="[A-Za-z0-9]+" value={form.symbol} onChange={e=>change("symbol",e.target.value)}/></label>
            <label>Research market <select value={form.market} onChange={e=>change("market",e.target.value)}><option value="futures">Futures</option><option value="spot">Spot</option></select></label>
            <label>Research timeframe <select value={form.timeframe} onChange={e=>change("timeframe",e.target.value)}>{["1m","5m","15m","1h","4h","1d"].map(v=><option key={v}>{v}</option>)}</select></label>
            <label>As-of cutoff (ISO UTC/offset; blank = near now) <input value={cutoff} maxLength={40} onChange={e=>setCutoff(e.target.value)} placeholder="2026-12-04T04:00:00Z"/></label>
            {numericFields.map(f=><label key={f.key}>{f.label} <input type="number" min={f.min} max={f.max} step={f.step} required={f.key!=="fee_rate"&&f.key!=="slippage_rate"} value={form[f.key]} onChange={e=>change(f.key,e.target.value)}/></label>)}
          </div>
          <p>Fee and slippage defaults come from server accounting settings. Risk parameters are uncalibrated research inputs.</p>
          <label><input type="checkbox" checked={saveResult} onChange={e=>setSaveResult(e.target.checked)}/> Save result to research history</label>{" "}
          <button type="submit" className="button button-primary" disabled={busy}>{busy?"Running research…":"Run confirmation backtest"}</button>
        </fieldset>
      </form>
      {busy&&<p role="status">Running bounded research simulation…</p>}
      {error&&<p role="alert">{error}</p>}
      {report&&<section aria-label="Confirmation backtest result">
        <h3>{String(report.symbol)} · {String(report.market)} · {String(report.timeframe)} — simulated results</h3>
        <p>Window: {String(report.start_at)} – {String(report.end_at)} (UTC). Execution not authorized.</p>
        {object(report.saved_run)&&<p>Saved research run #{String(report.saved_run.id)}. Not eligible for promotion.</p>}
        {!report.sample_complete&&<p role="status">Partial sample: truncated or incomplete trade. Results are not full-period performance.</p>}
        {report.closed_trades===0&&<p className="empty-state">No closed simulated trades. Profitability is not established.</p>}
        <div className="metrics-grid">{[
          ["Evaluations",report.evaluations,""],["Research candidates",report.research_candidates,""],
          ["Closed simulated trades",report.closed_trades,""],["Simulated net P&L after recorded costs",report.net_pnl_after_recorded_costs,""],
          ["Win rate",report.win_rate_pct,"%"],["Profit factor",report.profit_factor,""],
          ["Closed-trade drawdown",report.max_closed_trade_drawdown_pct,"%"],["Closed-trade equity",report.ending_closed_trade_equity,""],
          ["Fees",report.total_fees,""],["Recorded funding cost",report.recorded_funding_cost,""],
        ].map(([k,v,s])=><article className="metric-card" key={String(k)}><div className="metric-top">{String(k)}</div><div className="metric-value">{fmt(v,String(s))}</div></article>)}</div>
        <p>Funding coverage: {String(report.funding_coverage)}. Historical candle availability at original decision time is unproven.</p>
        <details><summary>Applied parameters and dispositions</summary><dl>{[...Object.entries(report.settings),...Object.entries(report.evaluation_dispositions),...Object.entries(report.trade_dispositions)].map(([k,v],i)=><div key={k+i}><dt>{k.replaceAll("_"," ")}</dt><dd>{fmt(v)}</dd></div>)}</dl></details>
        <button type="button" className="button button-secondary" onClick={()=>{setBaseline(report);setCutoff(new Date(Number(report.cutoff_ms)).toISOString());}}>Keep result for comparison</button>
        {!!report.trades.length&&<div className="table-scroll" role="region" aria-label="Simulated trade details" tabIndex={0}><table><thead><tr>{["Evaluation","Side","Entry UTC","Exit UTC","Entry fill","Exit fill","Reason","Fees","Net P&L","Equity"].map(k=><th scope="col" key={k}>{k}</th>)}</tr></thead>
          <tbody>{report.trades.map(t=><tr key={String(t.evaluation_id)}><td>{String(t.evaluation_id)}</td><td>{String(t.direction)}</td><td>{stamp(t.entry_ms)}</td><td>{stamp(t.exit_ms)}</td><td>{fmt(t.entry_exec_price)}</td><td>{fmt(t.exit_exec_price)}</td><td>{String(t.exit_reason)}</td><td>{fmt(t.fees)}</td><td>{fmt(t.net_pnl)}</td><td>{fmt(t.equity_after)}</td></tr>)}</tbody></table></div>}
      </section>}
      {baseline&&<section><h3>Session comparison baseline</h3><p>{String(baseline.symbol)} · {String(baseline.market)} · {String(baseline.timeframe)} · {stamp(baseline.cutoff_ms)}. Stored in this browser session only.</p>
        <div className="table-scroll" role="region" aria-label="Research comparison" tabIndex={0}><table><thead><tr><th scope="col">Metric / setting</th><th scope="col">Baseline</th><th scope="col">Current</th></tr></thead><tbody>
          {["evaluations","research_candidates","closed_trades","net_pnl_after_recorded_costs","win_rate_pct","profit_factor","max_closed_trade_drawdown_pct","total_fees","recorded_funding_cost"].map(k=><tr key={k}><th scope="row">{k.replaceAll("_"," ")}</th><td>{fmt(baseline[k])}</td><td>{fmt(report?.[k])}</td></tr>)}
          {Object.keys(baseline.settings).map(k=><tr key={"setting-"+k}><th scope="row">{k.replaceAll("_"," ")}</th><td>{fmt(baseline.settings[k])}</td><td>{fmt(report?.settings[k])}</td></tr>)}
        </tbody></table></div>
        <p>{report&&report!==baseline?(report.symbol===baseline.symbol&&report.market===baseline.market&&report.timeframe===baseline.timeframe&&report.cutoff_ms===baseline.cutoff_ms&&report.start_at===baseline.start_at&&report.evaluation_limit===baseline.evaluation_limit&&report.sample_complete===true&&baseline.sample_complete===true?"Same scope and cutoff; compare applied settings and sample dispositions before interpreting results. Historical data may have changed between runs.":"Different scope, cutoff or incomplete sample: results are not directly comparable."):"Run another parameter set using the same scope and cutoff."}</p>
        <button type="button" className="button button-secondary" onClick={()=>setBaseline(null)}>Clear comparison baseline</button></section>}
    </>}
    <NewsProspectiveValidationPanel canRun={canRun} />
    <NewsPromotionReviewPanel />
    <section aria-label="Saved confirmation research">
      <h3>Saved confirmation research</h3><p>Research-only archive. These IDs cannot be used as paper promotion evidence.</p>
      <button type="button" className="button button-secondary" disabled={historyBusy} onClick={()=>void loadHistory(null)}>Load research history</button>{" "}
      {historyCursor!==null&&<button type="button" className="button button-secondary" disabled={historyBusy} onClick={()=>void loadHistory(historyCursor)}>Older research runs</button>}
      {historyBusy&&<p role="status">Loading research history…</p>}
      {historyError&&<p role="alert">{historyError}</p>}
      {historyLoaded&&!history.length&&<p>No saved research runs.</p>}
      {!!history.length&&<div className="table-scroll"><table><thead><tr>{["Run","Scope","Cutoff UTC","Closed trades","Simulated net P&L","Sample","Details"].map(k=><th key={k}>{k}</th>)}</tr></thead>
        <tbody>{history.map(row=><tr key={String(row.id)}><td>{String(row.id)}</td><td>{String(row.symbol)} · {String(row.market)} · {String(row.timeframe)}</td><td>{stamp(row.cutoff_ms)}</td><td>{fmt(row.closed_trades)}</td><td>{fmt(row.net_pnl)}</td><td>{row.sample_complete?"Complete":"Partial"}</td><td><button type="button" disabled={historyBusy} onClick={()=>void openHistory(row)}>Open research run {String(row.id)}</button></td></tr>)}</tbody></table></div>}
      {archived&&<section aria-label="Archived research details"><h4>{String(archived.symbol)} · {String(archived.market)} · {String(archived.timeframe)}</h4>
        <p>Simulated net P&L: {fmt(archived.net_pnl_after_recorded_costs)} · Closed trades: {fmt(archived.closed_trades)} · Win rate: {fmt(archived.win_rate_pct,"%")}</p>
        <details><summary>Archived parameters, dispositions and trades</summary><pre>{JSON.stringify(archived,null,2)}</pre></details>
        {canRun&&<button type="button" className="button button-secondary" disabled={busy} onClick={()=>{setBaseline(archived);setCutoff(new Date(Number(archived.cutoff_ms)).toISOString());setForm(f=>({...f,symbol:String(archived.symbol),market:String(archived.market),timeframe:String(archived.timeframe),days:String(archived.days??7),limit:String(archived.evaluation_limit??100)}));}}>Use archived research as baseline</button>}
      </section>}
    </section>
  </section>;
}
