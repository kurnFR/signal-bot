import {afterEach,expect,it,vi} from "vitest";
import {cleanup,fireEvent,render,screen} from "@testing-library/react";
import {HyperliquidWalletPanel} from "./HyperliquidWalletPanel";
afterEach(()=>{cleanup();vi.unstubAllGlobals();});
const w="0x"+"ab".repeat(20);
const selection={wallets:[w],revision:0,selection_writable:true,execution_authorized:false,telegram_enabled:false};
it("loads selection explicitly and keeps viewer read-only",async()=>{
  const fetch=vi.fn(async()=>Response.json(selection));
  vi.stubGlobal("fetch",fetch);
  render(<HyperliquidWalletPanel canManage={false}/>);
  expect(fetch).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button",{name:"Load Hyperliquid selection"}));
  expect(await screen.findByText(/Selected wallets: 1\/5/)).toBeInTheDocument();
  expect(screen.queryByRole("button",{name:"Save Hyperliquid selection"})).not.toBeInTheDocument();
});
it("saves a versioned selection without starting a monitor",async()=>{
  const fetch=vi.fn(async()=>Response.json(selection));
  vi.stubGlobal("fetch",fetch);
  render(<HyperliquidWalletPanel canManage/>);
  fireEvent.click(screen.getByRole("button",{name:"Load Hyperliquid selection"}));
  const save=await screen.findByRole("button",{name:"Save Hyperliquid selection"});
  fireEvent.click(save);
  expect(await screen.findByText("Selection saved. Does not start a monitor.")).toBeInTheDocument();
  expect(fetch).toHaveBeenCalledTimes(2);
});
it("shows missing archive data without inventing profitability",async()=>{
  vi.stubGlobal("fetch",vi.fn(async()=>Response.json({wallet:w,days:7,coin:null,as_of_ms:1800000000000,
    performance:{wallet:w,status:"no_observed_fills",observed_fills:0,pairs:[],ranking_eligible:false,execution_authorized:false},
    latest_read:null,observed_request_counts:{reads:0,capped:0,gaps:0},history_complete:false,ranking_eligible:false,execution_authorized:false})));
  render(<HyperliquidWalletPanel canManage/>);
  fireEvent.change(screen.getByLabelText("Hyperliquid wallet address"),{target:{value:w}});
  fireEvent.click(screen.getByRole("button",{name:"Load Hyperliquid performance"}));
  expect(await screen.findByText("No archived position snapshot.")).toBeInTheDocument();
  expect(screen.getByText(/No verified net P&L/)).toBeInTheDocument();
});
