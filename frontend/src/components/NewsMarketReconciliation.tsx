import {useEffect,useRef,useState} from "react";
import {getJson} from "../lib/api";
const record=(v:unknown):v is Record<string,unknown>=>!!v&&typeof v==="object"&&!Array.isArray(v);
export function NewsMarketReconciliation({evaluationId}:{evaluationId:number}){
  const [result,setResult]=useState<Record<string,unknown>|null>(null);
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const active=useRef<AbortController|null>(null);
  useEffect(()=>()=>active.current?.abort(),[]);
  async function run(){
    if(active.current)return;
    const c=new AbortController();active.current=c;setBusy(true);setResult(null);setError("");
    try{
      const v=await getJson<unknown>(`/api/news/risk-reconciliation/${evaluationId}`,c.signal);
      if(!record(v)||v.evaluation_id!==evaluationId||v.execution_authorized!==false||v.point_in_time_ingestion_proven!==false
        ||v.scope!=="current_database_vs_recorded_inputs"||!["initial_context","reaction","funding"].every(k=>record(v[k])))
        throw new Error("Invalid reconciliation response");
      if(!c.signal.aborted)setResult(v);
    }catch(e){if(!c.signal.aborted)setError(e instanceof Error?e.message:"Reconciliation unavailable");}
    finally{if(active.current===c){active.current=null;setBusy(false);}}
  }
  return <section aria-label="Market data reconciliation">
    <h3>Market data reconciliation</h3>
    <p>Compare recorded application inputs with current database rows. This does not verify exchange data or original collector receipt time.</p>
    <button type="button" className="button button-secondary" disabled={busy} onClick={()=>void run()}>Compare recorded market data</button>
    {error&&<p role="alert">{error}</p>}
    {busy&&<p role="status">Comparing market data…</p>}
    {result&&<><dl>{["initial_context","reaction","funding"].map(k=>{
      const value=result[k] as Record<string,unknown>;
      return <div key={k}><dt>{k.replaceAll("_"," ")}</dt><dd>{String(value.status).replaceAll("_"," ")}</dd>
        <dd><details><summary>Comparison details</summary><pre>{JSON.stringify(value,null,2)}</pre></details></dd></div>;
    })}</dl><p>Original ingestion time remains unknown. Execution not authorized.</p></>}
  </section>;
}
