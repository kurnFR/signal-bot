import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { NewsPromotionReviewPanel } from "./NewsPromotionReviewPanel";
afterEach(()=>{cleanup();vi.unstubAllGlobals();});
it("reviews archived run IDs without authorizing paper promotion",async()=>{
  const fetch=vi.fn(async()=>Response.json({status:"blocked",promotion_eligible:false,execution_authorized:false,
    development_run_id:1,validation_run_id:2,checks:{matching_scope:true,minimum_validation_trades:false},
    failed_checks:["minimum_validation_trades"],mandatory_blockers:["untouched_holdout_not_proven"]}));
  vi.stubGlobal("fetch",fetch);
  render(<NewsPromotionReviewPanel/>);
  const button=screen.getByRole("button",{name:"Review promotion readiness"});
  expect(button).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Development research run ID"),{target:{value:"1"}});
  fireEvent.change(screen.getByLabelText("Validation research run ID"),{target:{value:"2"}});
  fireEvent.click(button);
  expect(await screen.findByText("Promotion blocked — execution not authorized")).toBeInTheDocument();
  expect(screen.getByText("minimum validation trades: Fail")).toBeInTheDocument();
  expect(screen.getByText("untouched holdout not proven")).toBeInTheDocument();
  expect(fetch.mock.calls).toHaveLength(1);
});
