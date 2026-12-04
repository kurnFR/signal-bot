import {afterEach,expect,it,vi} from "vitest";
import {cleanup,fireEvent,render,screen} from "@testing-library/react";
import {HyperliquidLeaderboard} from "./HyperliquidLeaderboard";
afterEach(()=>{cleanup();vi.unstubAllGlobals();});
const w="0x"+"ab".repeat(20);
const fixture={coin:"BTC",days:7,min_fills:10,as_of_ms:1800000000000,history_complete:false,ranking_eligible:false,execution_authorized:false,
  ranking_basis:"reported_closed_pnl_selected_wallets_only",selected_wallets:[],observed_pnl_rows:[],excluded_wallets:[],
  activity_sample:{coin:"BTC",started_ms:1799999999000,ended_ms:1800000000000,profitability_established:false,coverage_complete:false,execution_authorized:false,
    ranking_basis:"observed_trade_activity_only",wallets:[{wallet:w,observed_trade_count:1,observed_notional_usdc:"10000"}],minimum_trade_notional_usdc:"10000"}};
it("only stages candidate drafts and supports inspection",async()=>{
  const fetch=vi.fn(async()=>Response.json(fixture));vi.stubGlobal("fetch",fetch);
  const stage=vi.fn(),inspect=vi.fn();
  render(<HyperliquidLeaderboard canStage onInspect={inspect} onStage={stage}/>);
  expect(fetch).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button",{name:"Load Hyperliquid leaderboard"}));
  const add=await screen.findByRole("button",{name:"Add to selection draft"});
  fireEvent.click(add);
  expect(stage).toHaveBeenCalledWith(w);
  fireEvent.click(screen.getByRole("button",{name:"Inspect wallet"}));
  expect(inspect).toHaveBeenCalledWith(w,"BTC");
  expect(fetch).toHaveBeenCalledTimes(1);
});
it("viewers can inspect but not stage candidates",async()=>{
  vi.stubGlobal("fetch",vi.fn(async()=>Response.json(fixture)));
  render(<HyperliquidLeaderboard canStage={false} onInspect={vi.fn()} onStage={vi.fn()}/>);
  fireEvent.click(screen.getByRole("button",{name:"Load Hyperliquid leaderboard"}));
  expect(await screen.findByRole("button",{name:"Inspect wallet"})).toBeInTheDocument();
  expect(screen.queryByRole("button",{name:"Add to selection draft"})).not.toBeInTheDocument();
});
