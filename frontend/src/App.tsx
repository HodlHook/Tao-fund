import { BrowserRouter, Routes, Route, NavLink } from "react-router-dom";
import { Leaderboard } from "./pages/Leaderboard";
import { SubnetDetail } from "./pages/SubnetDetail";
import { Documentation } from "./pages/Documentation";
import { Validators } from "./pages/Validators";
import { Charts } from "./pages/Charts";
import { Scanner } from "./pages/Scanner";
import { BacktestPortfolio } from "./pages/BacktestPortfolio";
import { ExecutionLedger } from "./pages/ExecutionLedger";
import { Cockpit, Portfolio, Research, Risk, Signals, Staking } from "./pages/Fund";

function navClass(isActive: boolean) {
  return `whitespace-nowrap text-sm ${isActive ? "text-white" : "text-gray-500 hover:text-white"}`;
}

export default function App() {
  return (
    <BrowserRouter>
      <div className="min-h-screen" style={{ background: "#030712" }}>
        <nav className="border-b border-gray-800 px-4 py-3 sm:px-6">
          <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
            <span className="font-serif font-semibold text-white text-[15px] tracking-tight">TAO Fund</span>
            <div className="flex flex-wrap items-center gap-4">
              <NavLink to="/" end className={({ isActive }) => navClass(isActive)}>Cockpit</NavLink>
              <NavLink to="/portfolio" className={({ isActive }) => navClass(isActive)}>Portfolio</NavLink>
              <NavLink to="/signals" className={({ isActive }) => navClass(isActive)}>Signals</NavLink>
              <NavLink to="/risk" className={({ isActive }) => navClass(isActive)}>Risk</NavLink>
              <NavLink to="/staking" className={({ isActive }) => navClass(isActive)}>Staking</NavLink>
              <NavLink to="/research" className={({ isActive }) => navClass(isActive)}>Research</NavLink>
            </div>
            <div className="flex flex-wrap items-center gap-4 border-gray-800 lg:border-l lg:pl-6">
              <NavLink to="/leaderboard" className={({ isActive }) => navClass(isActive)}>Leaderboard</NavLink>
              <NavLink to="/validators" className={({ isActive }) => navClass(isActive)}>Smart Money</NavLink>
              <NavLink to="/charts" className={({ isActive }) => navClass(isActive)}>Charts</NavLink>
              <NavLink to="/backtest" className={({ isActive }) => navClass(isActive)}>Backtest P&L</NavLink>
              <NavLink to="/scanner" className={({ isActive }) => navClass(isActive)}>Scanner</NavLink>
              <NavLink to="/execution" className={({ isActive }) => navClass(isActive)}>Execution</NavLink>
              <NavLink to="/docs" className={({ isActive }) => navClass(isActive)}>Documentation</NavLink>
            </div>
          </div>
        </nav>
        <Routes>
          <Route path="/" element={<Cockpit />} />
          <Route path="/portfolio" element={<Portfolio />} />
          <Route path="/signals" element={<Signals />} />
          <Route path="/risk" element={<Risk />} />
          <Route path="/staking" element={<Staking />} />
          <Route path="/research" element={<Research />} />
          <Route path="/leaderboard" element={<Leaderboard />} />
          <Route path="/subnets/:netuid" element={<SubnetDetail />} />
          <Route path="/validators" element={<Validators />} />
          <Route path="/charts" element={<Charts />} />
          <Route path="/backtest" element={<BacktestPortfolio />} />
          <Route path="/scanner" element={<Scanner />} />
          <Route path="/execution" element={<ExecutionLedger />} />
          <Route path="/docs" element={<Documentation />} />
        </Routes>
      </div>
    </BrowserRouter>
  );
}
