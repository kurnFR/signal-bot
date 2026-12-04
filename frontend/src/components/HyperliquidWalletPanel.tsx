import {useEffect,useRef,useState} from "react";
import {apiRequest,getJson} from "../lib/api";
import {HyperliquidLeaderboard} from "./HyperliquidLeaderboard";
const address=(v:unknown):v is string=>typeof v==="string"&&/^0x[a-f0-9]{40}$/i.test(v);
const object=(v:unknown):v is Record<string,unknown>=>!!v&&typeof v==="object"&&!Array.isArray(v);
const decimal=(v:unknown)=>typeof v==="string"&&/^-?\d+(\.\d+)?$/.test(v)?v:"—";
const count=(v:unknown)=>typeof v==="number"&&Number.isSafeInteger(v)&&v>=0;
const stamp=(v:unknown)=>typeof v==="number"&&Number.isFinite(new Date(v).getTime())?new Date(v).toISOString():"—";
type Selection={wallets:string[];revision:number;selection_writable:boolean};
function parseSelection(v:unknown):Selection{
  if(!object(v)||v.execution_authorized!==false||v.telegram_enabled!==false||!count(v.revision)
    ||!Array.isArray(v.wallets)||v.wallets.length>5||!v.wallets.every(address)
    ||new Set(v.wallets.map(w=>w.toLowerCase())).size!==v.wallets.length)
    throw new Error("Invalid wallet selection");
  return {wallets:v.wallets,revision:Number(v.revision),selection_writable:v.selection_writable===true};
}
export function HyperliquidWalletPanel({canManage}:{canManage:boolean}){
  const [selection,setSelection]=useState<Selection|null>(null);
  const [draft,setDraft]=useState("");
  const [wallet,setWallet]=useState("");
  const [days,setDays]=useState("7");
  const [coin,setCoin]=useState("");
  const [report,setReport]=useState<Record<string,unknown>|null>(null);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [notice,setNotice]=useState("");
  const active=useRef<AbortController|null>(null);
  useEffect(()=>()=>active.current?.abort(),[]);
  useEffect(()=>{if(!canManage){active.current?.abort();active.current=null;setBusy(false);setSelection(null);setDraft("");}},[canManage]);
  async function run(kind:"load"|"save"|"report"){
    if(active.current||(kind==="save"&&(!canManage||!selection?.selection_writable)))return;
    const c=new AbortController();active.current=c;setBusy(true);setError("");setNotice("");
    if(kind==="report")setReport(null);
    try{
      if(kind==="load"){
        const v=parseSelection(await getJson<unknown>("/api/wallets/hyperliquid/selection",c.signal));
        if(!c.signal.aborted){setSelection(v);setDraft(v.wallets.join("\n"));}
      }else if(kind==="save"&&selection){
        const wallets=draft.split(/[\s,]+/).filter(Boolean).map(w=>w.toLowerCase());
        if(wallets.length>5||!wallets.every(address)||new Set(wallets).size!==wallets.length)throw new Error("Enter up to five distinct public addresses");
        const v=parseSelection(await apiRequest<unknown>("/api/wallets/hyperliquid/selection",{method:"PUT",json:{wallets,revision:selection.revision},signal:c.signal}));
        if(!c.signal.aborted){setSelection({...v,selection_writable:true});setDraft(v.wallets.join("\n"));setNotice("Selection saved. Does not start a monitor.");}
      }else if(kind==="report"){
        const w=wallet.trim().toLowerCase(),asset=coin.trim().toUpperCase();
        if(!address(w)||!["1","7","14","30"].includes(days)||(asset&&!/^[A-Z0-9]{1,30}$/.test(asset)))throw new Error("Invalid wallet, asset or period");
        const v=await getJson<unknown>(`/api/wallets/hyperliquid/dashboard?wallet=${w}&days=${days}${asset?"&coin="+asset:""}`,c.signal);
        if(!object(v)||v.wallet!==w||v.days!==Number(days)||v.coin!==(asset||null)||v.execution_authorized!==false
          ||v.history_complete!==false||v.ranking_eligible!==false||!object(v.performance)||v.performance.wallet!==w
          ||v.performance.ranking_eligible!==false||v.performance.execution_authorized!==false||!Array.isArray(v.performance.pairs)
          ||!v.performance.pairs.every(object)||!object(v.observed_request_counts)
          ||(v.latest_read!==null&&(!object(v.latest_read)||!object(v.latest_read.snapshot)
            ||!Array.isArray(v.latest_read.snapshot.positions)||!v.latest_read.snapshot.positions.every(object))))throw new Error("Invalid wallet archive response");
        if(!c.signal.aborted)setReport(v);
      }
    }catch(e){if(!c.signal.aborted)setError(e instanceof Error?e.message:"Hyperliquid archive unavailable");}
    finally{if(active.current===c){active.current=null;setBusy(false);}}
  }
  const perf=report&&object(report.performance)?report.performance:null;
  const read=report&&object(report.latest_read)?report.latest_read:null;
  const positions=read&&object(read.snapshot)&&Array.isArray(read.snapshot.positions)?read.snapshot.positions.filter(object):[];
  const pairs=perf&&Array.isArray(perf.pairs)?perf.pairs.filter(object):[];
  const lifecycle=perf&&object(perf.lifecycle)?perf.lifecycle:null;
  const coverage=report&&object(report.observed_request_counts)?report.observed_request_counts:null;
  return <section className="panel" aria-label="Hyperliquid wallet research">
    <div className="panel-heading"><div><h2>Hyperliquid wallet research</h2><p>Free public perpetual data, archived separately from spot DEX activity. Research only.</p></div></div>
    <button type="button" className="button button-secondary" disabled={busy} onClick={()=>void run("load")}>Load Hyperliquid selection</button>
    {selection&&<><p>Selected wallets: {selection.wallets.length}/5 · Revision {selection.revision}. Monitor running status unknown.</p>
      {selection.wallets.map(w=><p key={w}><code>{w}</code>{" "}<button type="button" disabled={busy} onClick={()=>{setWallet(w);setReport(null);}}>Inspect {w.slice(0,8)}…</button></p>)}
      {canManage&&selection.selection_writable?<form onSubmit={e=>{e.preventDefault();void run("save");}}><fieldset disabled={busy}>
        <label>Selected Hyperliquid public addresses (one per line)<textarea rows={5} maxLength={400} value={draft} onChange={e=>setDraft(e.target.value)}/></label>
        <p>Empty list stops future selected-mode cycles. Saving does not launch a service or enable alerts.</p>
        <button type="submit" className="button button-secondary">Save Hyperliquid selection</button>
      </fieldset></form>:<p>Selection is read-only in this environment or for your role.</p>}</>}
    <HyperliquidLeaderboard canStage={canManage&&selection?.selection_writable===true&&!busy} onInspect={(w,c)=>{if(!busy){setWallet(w);setCoin(c);setReport(null);}}} onStage={w=>{if(!canManage||!selection?.selection_writable||busy)return;const items=draft.split(/[\s,]+/).filter(Boolean).map(x=>x.toLowerCase());if(items.includes(w))return;if(items.length>=5){setError("Selection draft already contains five wallets");return;}setDraft([...items,w].join("\n"));setNotice("Candidate added to draft. Save Hyperliquid selection to apply.");}} />
    <form onSubmit={e=>{e.preventDefault();void run("report");}}><fieldset disabled={busy}>
      <label>Hyperliquid wallet address <input required maxLength={42} value={wallet} onChange={e=>{setWallet(e.target.value);setReport(null);}}/></label>
      <label>Hyperliquid performance period <select value={days} onChange={e=>{setDays(e.target.value);setReport(null);}}>{["1","7","14","30"].map(d=><option key={d} value={d}>{d} days</option>)}</select></label>
      <label>Hyperliquid asset (optional) <input maxLength={30} value={coin} onChange={e=>{setCoin(e.target.value);setReport(null);}} placeholder="BTC"/></label>
      <button type="submit" className="button button-primary">Load Hyperliquid performance</button>
    </fieldset></form>
    {busy&&<p role="status">Loading Hyperliquid archive…</p>}{error&&<p role="alert">{error}</p>}{notice&&<p role="status">{notice}</p>}
    {perf&&report&&<section aria-label="Hyperliquid observed performance">
      <h3>Observed performance · {String(report.coin??"All assets")}</h3>
      <p>{String(report.wallet)} · As of {stamp(report.as_of_ms)} · {String(perf.status).replaceAll("_"," ")}</p>
      <p>History incomplete or unknown. No verified net P&amp;L, ROI, win rate or profitability rank. Execution not authorized.</p>
      <div className="metrics-grid">{[["Reported closed P&L (USDC)",decimal(perf.reported_closed_pnl_usdc)],["Reported fees (USDC)",decimal(perf.reported_fees_usdc)],["Observed fills",count(perf.observed_fills)?String(perf.observed_fills):"—"],["Observed flat-to-flat episodes",count(lifecycle?.observed_flat_to_flat_episodes)?String(lifecycle?.observed_flat_to_flat_episodes):"—"]].map(([k,v])=><article className="metric-card" key={k}><div className="metric-top">{k}</div><div className="metric-value">{v}</div></article>)}</div>
      {coverage&&<p>Archived requests: {String(coverage.reads)} · Capped: {String(coverage.capped)} · Gaps: {String(coverage.gaps)} (not proof of complete coverage).</p>}
      {pairs.length>0&&<div className="table-scroll"><table aria-label="Hyperliquid per-asset performance"><thead><tr>{["Asset","Observed fills","Reported closed P&L (USDC)","Reported fees (USDC)"].map(k=><th key={k}>{k}</th>)}</tr></thead><tbody>{pairs.map(p=><tr key={String(p.coin)}><td>{String(p.coin)}</td><td>{String(p.observed_fills)}</td><td>{decimal(p.reported_closed_pnl_usdc)}</td><td>{decimal(p.reported_fees_usdc)}</td></tr>)}</tbody></table></div>}
      <h4>Latest archived position snapshot (all assets)</h4>
      {read?<><p>{String(read.freshness)} · Read {stamp(read.received_ms)} · Not live.</p>
      {positions.length?<div className="table-scroll"><table aria-label="Hyperliquid archived positions"><thead><tr>{["Asset","Side","Signed size","Entry","Value (USDC)","Unrealized P&L (USDC)","Leverage"].map(k=><th key={k}>{k}</th>)}</tr></thead><tbody>{positions.map(p=><tr key={String(p.coin)}><td>{String(p.coin)}</td><td>{String(p.side)}</td><td>{decimal(p.signed_size)}</td><td>{decimal(p.entry_price)}</td><td>{decimal(p.position_value_usdc)}</td><td>{decimal(p.unrealized_pnl_usdc)}</td><td>{String(p.leverage)}</td></tr>)}</tbody></table></div>:<p>No open positions in this archived snapshot.</p>}</>:<p>No archived position snapshot.</p>}
      {lifecycle&&<details><summary>Position episode diagnostics (not verified net P&amp;L)</summary><pre>{JSON.stringify(lifecycle,null,2)}</pre></details>}
    </section>}
  </section>;
}
