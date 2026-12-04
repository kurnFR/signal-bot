import { useEffect, useState } from "react";
import { getJson, postJson } from "../lib/api";

type Source = { id: number; headline: string };
type Review = { id: number; event_id: number; reviewer_name: string; reviewed_at: string;
  outcome: string; reference_url: string; claim_text: string; evidence_excerpt: string; rationale: string };
type Page = { reviews: Review[]; next_before_id: number | null; claim_assessment?: Record<string,unknown> };
const record = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
function parse(v: unknown): Page {
  if (!record(v) || v.review_kind !== "operator_attestation" || v.execution_authorized !== false ||
      !Array.isArray(v.reviews) || !(v.next_before_id === null || (typeof v.next_before_id === "number" && Number.isSafeInteger(v.next_before_id) && v.next_before_id > 0)) ||
      !v.reviews.every(r => record(r) && typeof r.id === "number" && typeof r.event_id === "number" &&
        ["reviewer_name","reviewed_at","outcome","reference_url","claim_text","evidence_excerpt","rationale"].every(k => typeof r[k] === "string"))) {
    throw new Error("Invalid review response");
  }
  return v as unknown as Page;
}
export function NewsSourceReviewPanel({evaluationId, sources}: {evaluationId: number; sources: Source[]}) {
  const [query, setQuery] = useState<{cursor: number | null; revision: number} | null>(null);
  const [page, setPage] = useState<Page | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [eventId, setEventId] = useState(String(sources[0]?.id ?? ""));
  const [outcome, setOutcome] = useState("inconclusive");
  const [url, setUrl] = useState("");
  const [claim, setClaim] = useState("");
  const [excerpt, setExcerpt] = useState("");
  const [rationale, setRationale] = useState("");
  const endpoint = "/api/news/risk-reviews/" + evaluationId;
  useEffect(() => {
    if (!query) return;
    const controller = new AbortController();
    setLoading(true); setPage(null); setError("");
    getJson<unknown>(endpoint + (query.cursor === null ? "" : "?before_id=" + query.cursor), controller.signal)
      .then(parse).then(value => { if (!controller.signal.aborted) setPage(value); })
      .catch(() => { if (!controller.signal.aborted) setError("Source reviews unavailable."); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [endpoint, query]);
  const refresh = (cursor: number | null = null) => setQuery(q => ({cursor, revision: (q?.revision ?? 0) + 1}));
  if (!sources.length) return null;
  return <section className="panel" aria-label="Manual primary source evidence review">
    <h3>Manual source evidence review</h3>
    <p>Operator attestation only. Inspect the source yourself before saving. A review never verifies the whole story or authorizes trading.</p>
    <button type="button" className="button button-secondary" disabled={loading || saving} onClick={() => refresh()}>Load source reviews</button>
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {loading && <p role="status">Loading source reviews…</p>}
    {page && <>{record(page.claim_assessment)&&<section>
      <h4>Claim-specific review assessment</h4><p>{String(page.claim_assessment.status).replaceAll("_"," ")}. Operator attestations, not independent claim verification.</p>
      {Array.isArray(page.claim_assessment.claims)&&<ul>{page.claim_assessment.claims.filter(record).map((claim,i)=><li key={i}>Event {String(claim.event_id)}: {String(claim.claim_text)} — {String(claim.status).replaceAll("_"," ")}</li>)}</ul>}
    </section>}{page.reviews.length === 0 && <p>No reviews recorded.</p>}
      {page.reviews.map(r => <article key={r.id}><strong>{r.outcome} · event {r.event_id}</strong>
        <p>{r.reviewer_name} · {r.reviewed_at} UTC</p><p>Claim: {r.claim_text}</p>
        <p>Reference (reported URL): {r.reference_url}</p><p>Excerpt: {r.evidence_excerpt}</p>
        <p>Rationale: {r.rationale}</p></article>)}
      <button type="button" className="button button-secondary" disabled={page.next_before_id === null || loading || saving}
        onClick={() => refresh(page.next_before_id)}>Older source reviews</button></>}
    <form onSubmit={async e => {
      e.preventDefault(); setSaving(true); setError(""); setNotice("");
      try {
        const result = await postJson<unknown>(`/api/news/risk-reviews/${evaluationId}`, {event_id: Number(eventId), outcome,
          reference_url: url, claim_text: claim, evidence_excerpt: excerpt, rationale});
        if (!record(result) || result.review_kind !== "operator_attestation" || result.execution_authorized !== false ||
            typeof result.id !== "number") throw new Error("Invalid save response");
        setNotice("Review saved as operator attestation."); setUrl(""); setClaim(""); setExcerpt(""); setRationale(""); refresh();
      } catch { setError("Review could not be confirmed as saved. Check history before retrying."); }
      finally { setSaving(false); }
    }}>
      <fieldset disabled={saving}>
        <label>Reviewed news event <select value={eventId} onChange={e => setEventId(e.target.value)}>
          {sources.map(s => <option key={s.id} value={String(s.id)}>{s.headline}</option>)}</select></label>
        <label>Review outcome <select value={outcome} onChange={e => setOutcome(e.target.value)}>
          <option value="inconclusive">Inconclusive</option><option value="supports">Supports specific claim</option><option value="contradicts">Contradicts specific claim</option></select></label>
        <label>Primary source reference <input type="url" required maxLength={2048} value={url} onChange={e => setUrl(e.target.value)} /></label>
        <label>Specific claim <textarea required maxLength={1000} value={claim} onChange={e => setClaim(e.target.value)} /></label>
        <label>Source excerpt <textarea required maxLength={2000} value={excerpt} onChange={e => setExcerpt(e.target.value)} /></label>
        <label>Review rationale <textarea required maxLength={2000} value={rationale} onChange={e => setRationale(e.target.value)} /></label>
        <button type="submit" className="button button-secondary">Save source review</button>
      </fieldset>
    </form>
  </section>;
}
