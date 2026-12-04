import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { NewsSourceReviewPanel } from "./NewsSourceReviewPanel";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
describe("NewsSourceReviewPanel", () => {
  it("records explicit operator attestation and refreshes history", async () => {
    const respond = (body: unknown) => Promise.resolve(new Response(JSON.stringify(body), {
      headers: {"content-type": "application/json"}
    }));
    const fetchMock = vi.fn().mockImplementation((_url, init) => init.method === "POST"
      ? respond({id: 19, review_kind: "operator_attestation", execution_authorized: false})
      : respond({reviews: [], next_before_id: null, review_kind: "operator_attestation", execution_authorized: false}));
    vi.stubGlobal("fetch", fetchMock);
    render(<NewsSourceReviewPanel evaluationId={7} sources={[{id: 3, headline: "Example report"}]} />);
    expect(fetchMock).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText("Primary source reference"), {target: {value: "https://example.org/statement"}});
    fireEvent.change(screen.getByLabelText("Specific claim"), {target: {value: "claim"}});
    fireEvent.change(screen.getByLabelText("Source excerpt"), {target: {value: "excerpt"}});
    fireEvent.change(screen.getByLabelText("Review rationale"), {target: {value: "rationale"}});
    fireEvent.click(screen.getByRole("button", {name: "Save source review"}));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/news/risk-reviews/7", expect.objectContaining({
      method: "POST", body: JSON.stringify({event_id: 3, outcome: "inconclusive", reference_url: "https://example.org/statement",
        claim_text: "claim", evidence_excerpt: "excerpt", rationale: "rationale"})
    })));
    expect(await screen.findByText("Review saved as operator attestation.")).toBeInTheDocument();
    expect(await screen.findByText("No reviews recorded.")).toBeInTheDocument();
  });
});
