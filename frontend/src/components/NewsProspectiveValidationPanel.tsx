import {useEffect,useRef,useState} from "react";
import {getJson,postJson} from "../lib/api";
const record=(v:unknown):v is Record<string,unknown>=>!!v&&typeof v==="object"&&!Array.isArray(v);
const validId=(v:string)=>/^[1-9]\d*$/.test(v)&&Number.isSafeInteger(Number(v));
type Plan=Record<string,unknown>&{id:number;protocol:Record<string,unknown>;result:Record<string,unknown>|null};
function parse(v:unknown):Plan{
  if(!record(v)||typeof v.id!=="number"||!Number.isSafeInteger(v.id)||v.id<=0
    ||v.execution_authorized!==false||v.promotion_eligible!==false||!record(v.protocol)
    ||v.protocol.ruleset!=="news_prospective_validation_v1"||v.protocol.promotion_eligible!==false||v.protocol.execution_authorized!==false
    ||typeof v.protocol.start_at!=="string"||typeof v.protocol.end_at!=="string"
    ||!Number.isFinite(Date.parse(v.protocol.start_at))||!Number.isFinite(Date.parse(v.protocol.end_at))
    ||(v.result!==null&&(!record(v.result)||v.result.execution_authorized!==false||v.result.promotion_eligible!==false)))
    throw new Error("Invalid prospective validation response");
  return v as Plan;
}
export function NewsProspectiveValidationPanel({canRun}:{canRun:boolean}){
  const [dev,setDev]=useState("");
  const [days,setDays]=useState("30");
  const [id,setId]=useState("");
  const [confirmed,setConfirmed]=useState(false);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [plan,setPlan]=useState<Plan|null>(null);
  const active=useRef<AbortController|null>(null);
  useEffect(()=>()=>active.current?.abort(),[]);
  useEffect(()=>{if(!canRun){active.current?.abort();active.current=null;setBusy(false);setConfirmed(false);}},[canRun]);
  async function action(kind:"register"|"load"|"finalize"){
    if(active.current|| (kind!=="load"&&!canRun))return;
    const c=new AbortController();active.current=c;setError("");setBusy(true);
    if(kind!=="finalize")setPlan(null);
    try{
      let value:unknown;
      if(kind==="register"){
        if(!confirmed||!validId(dev)||!Number.isInteger(Number(days))||Number(days)<7||Number(days)>30)throw new Error("Invalid registration");
        value=await postJson<unknown>("/api/news/confirmation-validation",{development_run_id:Number(dev),days:Number(days)},c.signal);
      }else if(kind==="load"){
        if(!validId(id))throw new Error("Invalid plan ID");
        value=await getJson<unknown>(`/api/news/confirmation-validation/${id}`,c.signal);
      }else{
        if(!plan||plan.result!==null)throw new Error("No open plan");
        value=await postJson<unknown>(`/api/news/confirmation-validation/${plan.id}/finalize`,{},c.signal);
      }
      const p=parse(value);
      if((kind==="load"&&p.id!==Number(id))||(kind==="finalize"&&p.id!==plan?.id)
        ||(kind==="register"&&p.protocol.development_run_id!==Number(dev)))throw new Error("Validation identity mismatch");
      if(!c.signal.aborted){setPlan(p);setId(String(p.id));setConfirmed(false);}
    }catch(e){if(!c.signal.aborted)setError(e instanceof Error?e.message:"Validation unavailable");}
    finally{if(active.current===c){active.current=null;setBusy(false);}}
  }
  return <section className="panel" aria-label="Prospective confirmation validation">
    <h3>Prospective confirmation validation</h3>
    <p>Register one immutable future test window per saved development run. No paper promotion. Registration locks parameters, not access to market data.</p>
    {canRun&&<form onSubmit={e=>{e.preventDefault();void action("register");}}><fieldset disabled={busy}>
      <label>Saved development run ID <input value={dev} inputMode="numeric" onChange={e=>{setDev(e.target.value);setConfirmed(false);}} required/></label>
      <label>Validation days <input type="number" min={7} max={30} step={1} value={days} onChange={e=>{setDays(e.target.value);setConfirmed(false);}} required/></label>
      <label><input type="checkbox" checked={confirmed} onChange={e=>setConfirmed(e.target.checked)}/> Lock settings and future validation window permanently</label>
      <button type="submit" className="button button-secondary" disabled={!confirmed||!validId(dev)||busy}>Register validation plan</button>
    </fieldset></form>}
    <form onSubmit={e=>{e.preventDefault();void action("load");}}><fieldset disabled={busy}>
      <label>Validation plan ID <input value={id} inputMode="numeric" onChange={e=>setId(e.target.value)} required/></label>
      <button type="submit" className="button button-secondary" disabled={!validId(id)||busy}>Load validation plan</button>
    </fieldset></form>
    {error&&<p role="alert">{error}</p>}
    {busy&&<p role="status">Processing validation request…</p>}
    {plan&&<section aria-label="Locked validation protocol">
      <h4>Plan #{plan.id}</h4><p>{String(plan.protocol.symbol)} · {String(plan.protocol.market)} · {String(plan.protocol.timeframe)}</p>
      <p>Registered: {String(plan.protocol.registered_at)} · Start: {String(plan.protocol.start_at)} · End: {String(plan.protocol.end_at)}</p>
      <p>Protocol SHA-256: <code>{String(plan.protocol_sha256)}</code></p>
      <details><summary>Locked parameters and thresholds</summary><pre>{JSON.stringify(plan.protocol,null,2)}</pre></details>
      {plan.result===null?<>{canRun&&<button type="button" className="button button-secondary" disabled={busy||Date.now()<Date.parse(String(plan.protocol.end_at))} onClick={()=>void action("finalize")}>Finalize locked validation</button>}<p>Finalization is permitted only after the server verifies that the window has ended.</p></>:
        <><p>Final diagnostic: {String(plan.result.status)}. Promotion blocked.</p><details><summary>Finalized validation report</summary><pre>{JSON.stringify(plan.result,null,2)}</pre></details></>}
    </section>}
  </section>;
}
