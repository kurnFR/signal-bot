import {useEffect,useRef,useState} from "react";
import {getJson} from "../lib/api";
const obj=(v:unknown):v is Record<string,unknown>=>!!v&&typeof v==="object"&&!Array.isArray(v);
const wallet=(v:unknown):v is string=>typeof v==="string"&&/^0x[a-f0-9]{40}$/.test(v);
const decimal=(v:unknown)=>typeof v==="string"&&/^-?\d+(\.\d+)?$/.test(v)?v:"—";
const stamp=(v:unknown)=>typeof v==="number"&&Number.isFinite(new Date(v).getTime())?new Date(v).toISOString():"—";
export function HyperliquidLeaderboard({onInspect,onStage,canStage}:{onInspect:(wallet:string,coin:string)=>void;onStage:(wallet:string)=>void;canStage:boolean}){
  const [coin,setCoin]=useState("BTC");
  const [days,setDays]=useState("7");
  const [minimum,setMinimum]=useState("10");
  const [data,setData]=useState<Record<string,unknown>|null>(null);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const active=useRef<AbortController|null>(null);
  useEffect(()=>()=>active.current?.abort(),[]);
  async function load(){
    if(active.current)return;
    const n=Number(minimum);
    if(!Number.isInteger(n)||n<1||n>10000){setError("Minimum fills must be 1–10000");return;}
    const c=new AbortController();active.current=c;setBusy(true);setError("");setData(null);
    try{
      const v=await getJson<unknown>(`/api/wallets/hyperliquid/leaderboard?coin=${coin}&days=${days}&min_fills=${n}`,c.signal);
      if(!obj(v)||v.coin!==coin||v.days!==Number(days)||v.min_fills!==n||v.history_complete!==false
        ||v.ranking_eligible!==false||v.execution_authorized!==false||v.ranking_basis!=="reported_closed_pnl_selected_wallets_only"
        ||!Array.isArray(v.selected_wallets)||!v.selected_wallets.every(wallet)||v.selected_wallets.length>5
        ||!Array.isArray(v.observed_pnl_rows)||v.observed_pnl_rows.length>5||!v.observed_pnl_rows.every(x=>obj(x)&&wallet(x.wallet)&&x.ranking_eligible===false&&x.history_complete===false)
        ||!Array.isArray(v.excluded_wallets)||!v.excluded_wallets.every(x=>obj(x)&&wallet(x.wallet))
        ||(v.activity_sample!==null&&(!obj(v.activity_sample)||v.activity_sample.coin!==coin||v.activity_sample.profitability_established!==false
          ||v.activity_sample.coverage_complete!==false||v.activity_sample.execution_authorized!==false||v.activity_sample.ranking_basis!=="observed_trade_activity_only"
          ||!Array.isArray(v.activity_sample.wallets)||v.activity_sample.wallets.length>50||!v.activity_sample.wallets.every(x=>obj(x)&&wallet(x.wallet)))))
        throw new Error("Invalid leaderboard response");
      if(!c.signal.aborted)setData(v);
    }catch(e){if(!c.signal.aborted)setError(e instanceof Error?e.message:"Leaderboard unavailable");}
    finally{if(active.current===c){active.current=null;setBusy(false);}}
  }
  const sample=data&&obj(data.activity_sample)?data.activity_sample:null;
  const candidates=sample&&Array.isArray(sample.wallets)?sample.wallets.filter(obj):[];
  const rows=data&&Array.isArray(data.observed_pnl_rows)?data.observed_pnl_rows.filter(obj):[];
  const excluded=data&&Array.isArray(data.excluded_wallets)?data.excluded_wallets.filter(obj):[];
  function controls(w:string){
    return <><button type="button" className="button button-secondary" onClick={()=>onInspect(w,coin)}>Inspect wallet</button>{" "}{canStage&&<button type="button" className="button button-secondary" onClick={()=>onStage(w)}>Add to selection draft</button>}</>;
  }
  return <section aria-label="Hyperliquid observation leaderboard">
    <h3>Wallet activity and observed P&amp;L leaderboard</h3>
    <p>Public archive research, not verified profitability. Discovery uses only the latest bounded sample for the asset; P&amp;L compares selected wallets only.</p>
    <form onSubmit={e=>{e.preventDefault();void load();}}><fieldset disabled={busy}>
      <label>Leaderboard asset <select value={coin} onChange={e=>{setCoin(e.target.value);setData(null);}}>{["BTC","ETH","SOL"].map(x=><option key={x}>{x}</option>)}</select></label>
      <label>Leaderboard period <select value={days} onChange={e=>{setDays(e.target.value);setData(null);}}>{["1","7","14","30"].map(x=><option key={x} value={x}>{x} days</option>)}</select></label>
      <label>Minimum observed fills <input type="number" min={1} max={10000} step={1} required value={minimum} onChange={e=>{setMinimum(e.target.value);setData(null);}}/></label>
      <button type="submit" className="button button-secondary">Load Hyperliquid leaderboard</button>
    </fieldset></form>
    {busy&&<p role="status">Loading archived leaderboard…</p>}{error&&<p role="alert">{error}</p>}
    {data&&<>
      <h4>Latest activity sample</h4>
      {sample?<><p>{stamp(sample.started_ms)} – {stamp(sample.ended_ms)} · Minimum trade notional {decimal(sample.minimum_trade_notional_usdc)} USDC. {sample.trade_cap_reached===true?"Trade cap reached. ":""}{sample.sample_truncated===true?"Candidate list truncated. ":""}Coverage unknown.</p>
      {candidates.length?<div className="table-scroll"><table aria-label="Observed wallet activity"><thead><tr><th>Wallet</th><th>Observed trades</th><th>Observed notional (USDC)</th><th>Action</th></tr></thead><tbody>{candidates.map(x=><tr key={String(x.wallet)}><td><code>{String(x.wallet)}</code></td><td>{String(x.observed_trade_count)}</td><td>{decimal(x.observed_notional_usdc)}</td><td>{controls(String(x.wallet))}</td></tr>)}</tbody></table></div>:<p>No eligible candidates in this sample.</p>}</>:<p>No archived discovery sample for this asset.</p>}
      <h4>Reported closed P&amp;L — selected wallets only</h4>
      <p>As of {stamp(data.as_of_ms)}. Fees shown separately. This is not verified net P&amp;L or ROI.</p>
      {rows.length?<div className="table-scroll"><table aria-label="Selected wallet observed P&L"><thead><tr><th>Wallet</th><th>Reported closed P&amp;L (USDC)</th><th>Fees (USDC)</th><th>Observed fills</th><th>Action</th></tr></thead><tbody>{rows.map(x=><tr key={String(x.wallet)}><td><code>{String(x.wallet)}</code></td><td>{decimal(x.reported_closed_pnl_usdc)}</td><td>{decimal(x.reported_fees_usdc)}</td><td>{String(x.observed_fills)}</td><td><button type="button" onClick={()=>onInspect(String(x.wallet),coin)}>Inspect performance</button></td></tr>)}</tbody></table></div>:<p>No selected wallets meet the observation filter.</p>}
      {excluded.length>0&&<details><summary>Excluded wallets ({excluded.length})</summary>{excluded.map(x=><p key={String(x.wallet)}>{String(x.wallet)} — {String(x.reason).replaceAll("_"," ")}</p>)}</details>}
      <p>Selection drafts require an explicit save. No Telegram or execution authorization.</p>
    </>}
  </section>;
}
