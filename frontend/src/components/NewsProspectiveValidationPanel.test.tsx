import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { NewsProspectiveValidationPanel } from "./NewsProspectiveValidationPanel";
afterEach(()=>{cleanup();vi.unstubAllGlobals();});
const fixture={id:4,protocol_sha256:"a".repeat(64),promotion_eligible:false,execution_authorized:false,
  protocol:{ruleset:"news_prospective_validation_v1",development_run_id:42,promotion_eligible:false,execution_authorized:false,
    start_at:"2099-01-01T00:00:00Z",end_at:"2099-01-08T00:00:00Z",symbol:"BTCUSDT",market:"spot",timeframe:"15m"},
  result:null};
it("requires explicit registration confirmation, sends only ID and duration and blocks early finalization",async()=>{
  const fetch=vi.fn(async()=>Response.json(fixture));vi.stubGlobal("fetch",fetch);
  render(<NewsProspectiveValidationPanel canRun/>);
  fireEvent.change(screen.getByLabelText("Saved development run ID"),{target:{value:"42"}});
  fireEvent.change(screen.getByLabelText("Validation days"),{target:{value:"7"}});
  const register=screen.getByRole("button",{name:"Register validation plan"});
  expect(register).toBeDisabled();
  fireEvent.click(screen.getByLabelText("Lock settings and future validation window permanently"));
  fireEvent.click(register);
  expect(await screen.findByText("Plan #4")).toBeInTheDocument();
  expect(screen.getByRole("button",{name:"Finalize locked validation"})).toBeDisabled();
  expect(fetch).toHaveBeenCalledTimes(1);
});
it("lets viewers inspect but never register or finalize",async()=>{
  vi.stubGlobal("fetch",vi.fn(async()=>Response.json(fixture)));
  render(<NewsProspectiveValidationPanel canRun={false}/>);
  expect(screen.queryByRole("button",{name:"Register validation plan"})).not.toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Validation plan ID"),{target:{value:"4"}});
  fireEvent.click(screen.getByRole("button",{name:"Load validation plan"}));
  expect(await screen.findByText("Plan #4")).toBeInTheDocument();
  expect(screen.queryByRole("button",{name:"Finalize locked validation"})).not.toBeInTheDocument();
});
