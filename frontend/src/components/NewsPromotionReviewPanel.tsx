import { useEffect, useRef, useState } from "react";
import { getJson } from "../lib/api";

type Review={checks:Record<string,boolean>;failed_checks:string[];mandatory_blockers:string[]};
const record=(v:unknown):v is Record<string,unknown>=>!!v&&typeof v==="object"&&!Array.isArray(v);
const strings=(v:unknown):v is string[]=>Array.isArray(v)&&v.every(x=>typeof x==="string");
export function NewsPromotionReviewPanel(){
  const [dev,setDev]=useState("");
  const [val,setVal]=useState("");
  const [result,setResult]=useState<Review|null>(null);
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const active=useRef<AbortController|null>(null);
  useEffect(()=>()=>active.current?.abort(),[]);
  const valid=[dev,val].every(x=>/^[1-9]\d*$/.test(x)&&Number.isSafeInteger(Number(x)))&&dev!==val;
  async function run(){
    if(!valid||active.current)return;
    setResult(null);setError("");setBusy(true);
    const c=new AbortController();active.current=c;
    try{
      const v=await getJson<unknown>(`/api/news/confirmation-promotion-review?development_run_id=${dev}&validation_run_id=${val}`,c.signal);
      if(!record(v)||v.status!=="blocked"||v.promotion_eligible!==false||v.execution_authorized!==false
        ||v.development_run_id!==Number(dev)||v.validation_run_id!==Number(val)
        ||!record(v.checks)||!Object.values(v.checks).every(x=>typeof x==="boolean")
        ||!strings(v.failed_checks)||!strings(v.mandatory_blockers)||!v.mandatory_blockers.length)
        throw new Error("Invalid promotion review");
      if(!c.signal.aborted)setResult(v as unknown as Review);
    }catch(e){if(!c.signal.aborted)setError(e instanceof Error?e.message:"Promotion review unavailable");}
    finally{if(active.current===c){active.current=null;setBusy(false);}}
  }
  return <section className="panel" aria-label="Confirmation promotion readiness review">
    <h3>Confirmation promotion readiness review</h3>
    <p>Compare two saved research run IDs, using earlier development and later validation windows. A later window is not proof of an untouched holdout. Paper activation remains blocked.</p>
    <form onSubmit={e=>{e.preventDefault();void run();}}><fieldset disabled={busy}>
      <label>Development research run ID <input value={dev} inputMode="numeric" onChange={e=>{setDev(e.target.value);setResult(null);setError("");}} required/></label>
      <label>Validation research run ID <input value={val} inputMode="numeric" onChange={e=>{setVal(e.target.value);setResult(null);setError("");}} required/></label>
      <button type="submit" className="button button-secondary" disabled={!valid||busy}>Review promotion readiness</button>
    </fieldset></form>
    {busy&&<p role="status">Checking archived research…</p>}
    {error&&<p role="alert">{error}</p>}
    {result&&<section aria-label="Promotion diagnostic results">
      <strong>Promotion blocked — execution not authorized</strong>
      <ul>{Object.entries(result.checks).map(([k,v])=><li key={k}>{k.replaceAll("_"," ")}: {v?"Pass":"Fail"}</li>)}</ul>
      <h4>Mandatory blockers</h4><ul>{result.mandatory_blockers.map(k=><li key={k}>{k.replaceAll("_"," ")}</li>)}</ul>
    </section>}
  </section>;
}
