import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { NewsConfirmationBacktestPanel } from "./NewsConfirmationBacktestPanel";

afterEach(()=>{cleanup();vi.unstubAllGlobals();});
const iso="2026-01-01T00:00:00.000Z";
const cutoff=Date.parse(iso);
function fixture(overrides:Record<string,unknown>={}){
  return {scope:"single_stream_confirmation_research",execution_authorized:false,
    symbol:"BTCUSDT",market:"futures",timeframe:"15m",cutoff_ms:cutoff,settings:{initial_equity:5000,risk_pct:1},
    evaluations:3,research_candidates:1,closed_trades:1,truncated:false,halted_on_incomplete_trade:false,
    sample_complete:true,net_pnl_after_recorded_costs:10,win_rate_pct:100,profit_factor:null,
    max_closed_trade_drawdown_pct:0,total_fees:2,recorded_funding_cost:0,ending_closed_trade_equity:5010,
    funding_coverage:"unknown",start_at:"2025-12-25T00:00:00Z",end_at:iso,
    evaluation_dispositions:{candidate:1,reaction_not_recorded:2},trade_dispositions:{closed:1},
    trades:[{evaluation_id:42,entry_ms:cutoff-3600000,exit_ms:cutoff-1800000,direction:"LONG",
      entry_exec_price:100,exit_exec_price:110,fees:2,net_pnl:10,equity_after:5010,exit_reason:"TP"}],...overrides};
}
function mockFetch(value:unknown,status=200){
  const fetch=vi.fn().mockImplementation(()=>Promise.resolve(new Response(JSON.stringify(value),{status,headers:{"content-type":"application/json"}})));
  vi.stubGlobal("fetch",fetch);return fetch;
}
function run(){
  fireEvent.change(screen.getByLabelText(/As-of cutoff/),{target:{value:iso}});
  fireEvent.click(screen.getByRole("button",{name:"Run confirmation backtest"}));
}
describe("NewsConfirmationBacktestPanel",()=>{
  it("does not run automatically or allow a viewer to launch computation",()=>{
    const fetch=mockFetch(fixture());
    const {rerender}=render(<NewsConfirmationBacktestPanel canRun={false}/>);
    expect(screen.queryByRole("button",{name:"Run confirmation backtest"})).not.toBeInTheDocument();
    rerender(<NewsConfirmationBacktestPanel canRun/>);
    expect(fetch).not.toHaveBeenCalled();
  });
  it("runs bounded explicit research and renders trade details with a fixed comparison cutoff",async()=>{
    const fetch=mockFetch(fixture());
    render(<NewsConfirmationBacktestPanel canRun/>);
    run();
    expect(await screen.findByRole("region",{name:"Simulated trade details"})).toBeInTheDocument();
    expect(screen.getByText("Simulated net P&L after recorded costs")).toBeInTheDocument();
    expect(screen.getByText("42")).toBeInTheDocument();
    const [path,init]=fetch.mock.calls[0];
    expect(path).toBe("/api/news/confirmation-backtest");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body)).toMatchObject({symbol:"BTCUSDT",timeframe:"15m",as_of:iso,days:7,limit:100,fee_rate:null,slippage_rate:null});
    fireEvent.click(screen.getByRole("button",{name:"Keep result for comparison"}));
    expect(screen.getByText("Session comparison baseline")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Stop ATR"),{target:{value:"3"}});
    fireEvent.click(screen.getByRole("button",{name:"Run confirmation backtest"}));
    await waitFor(()=>expect(fetch).toHaveBeenCalledTimes(2));
    expect(JSON.parse(fetch.mock.calls[1][1].body)).toMatchObject({stop_atr:3,as_of:iso});
    expect(await screen.findByText(/Same scope and cutoff/)).toBeInTheDocument();
  });
  it("shows undefined metrics for zero trades and warns of partial data",async()=>{
    mockFetch(fixture({closed_trades:0,trades:[],sample_complete:false,halted_on_incomplete_trade:true,
      net_pnl_after_recorded_costs:null,win_rate_pct:null,profit_factor:null,max_closed_trade_drawdown_pct:null,total_fees:null,recorded_funding_cost:null}));
    render(<NewsConfirmationBacktestPanel canRun/>);run();
    expect(await screen.findByText(/No closed simulated trades/)).toBeInTheDocument();
    expect(screen.getByText(/Partial sample/)).toBeInTheDocument();
    expect(screen.queryByRole("region",{name:"Simulated trade details"})).not.toBeInTheDocument();
  });
  it("rejects an execution-authorized or mismatched response",async()=>{
    mockFetch(fixture({execution_authorized:true}));
    render(<NewsConfirmationBacktestPanel canRun/>);run();
    expect(await screen.findByRole("alert")).toHaveTextContent("Invalid research response");
    expect(screen.queryByText("Simulated net P&L after recorded costs")).not.toBeInTheDocument();
  });
  it("reports rate limiting and removes stale results",async()=>{
    mockFetch({detail:"A confirmation backtest is already running"},429);
    render(<NewsConfirmationBacktestPanel canRun/>);run();
    expect(await screen.findByRole("alert")).toHaveTextContent("A confirmation backtest is already running");
  });
});


describe("Saved confirmation research",()=>{
  it("explicitly requests server-side history save, never a client-supplied report",async()=>{
    const fetch=mockFetch(fixture({saved_run:{id:7,report_sha256:"a".repeat(64),promotion_eligible:false}}));
    render(<NewsConfirmationBacktestPanel canRun/>);
    const save=screen.getByLabelText("Save result to research history");
    expect(save).not.toBeChecked();
    fireEvent.click(save);
    run();
    expect(await screen.findByText(/Saved research run #7/)).toBeInTheDocument();
    expect(JSON.parse(fetch.mock.calls[0][1].body)).toMatchObject({save_result:true});
    expect(JSON.parse(fetch.mock.calls[0][1].body)).not.toHaveProperty("report");
  });
  it("loads a saved report by ID and checksum for comparison",async()=>{
    const hash="b".repeat(64);
    const archived=fixture({strategy_name:"news_ai_confirmation_research_v1",promotion_eligible:false,days:7});
    const fetch=vi.fn().mockImplementation((path:string)=>Promise.resolve(new Response(JSON.stringify(
      path.endsWith("/7")?{id:7,report_sha256:hash,promotion_eligible:false,report:archived}:
      {runs:[{id:7,run_key:hash,symbol:"BTCUSDT",market:"futures",timeframe:"15m",cutoff_ms:cutoff,closed_trades:1,net_pnl:10,sample_complete:true}],next_before_id:null,promotion_eligible:false}
    ),{headers:{"content-type":"application/json"}})));
    vi.stubGlobal("fetch",fetch);
    render(<NewsConfirmationBacktestPanel canRun/>);
    fireEvent.click(screen.getByRole("button",{name:"Load research history"}));
    fireEvent.click(await screen.findByRole("button",{name:"Open research run 7"}));
    expect(await screen.findByRole("region",{name:"Archived research details"})).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button",{name:"Use archived research as baseline"}));
    expect(screen.getByText("Session comparison baseline")).toBeInTheDocument();
    expect(screen.getByLabelText(/As-of cutoff/)).toHaveValue(iso);
    expect(fetch.mock.calls.map(([path])=>path)).toEqual(["/api/news/confirmation-history?limit=20","/api/news/confirmation-history/7"]);
  });
});
