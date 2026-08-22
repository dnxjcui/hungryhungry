import { BrowserRouter, Routes, Route } from "react-router-dom";
import AppShell from "./components/layout/AppShell";
import OverviewPage from "./components/overview/OverviewPage";
import TrendsPage from "./components/trends/TrendsPage";
import ProjectionsPage from "./components/projections/ProjectionsPage";
import CategorizationPage from "./components/categorization/CategorizationPage";
import IncomePage from "./components/income/IncomePage";
import ReceiptsPage from "./components/receipts/ReceiptsPage";
import LinkBankPage from "./components/link-bank/LinkBankPage";

export default function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route element={<AppShell />}>
          <Route index element={<OverviewPage />} />
          <Route path="trends" element={<TrendsPage />} />
          <Route path="projections" element={<ProjectionsPage />} />
          <Route path="categorization" element={<CategorizationPage />} />
          <Route path="income" element={<IncomePage />} />
          <Route path="receipts" element={<ReceiptsPage />} />
          <Route path="link-bank" element={<LinkBankPage />} />
        </Route>
      </Routes>
    </BrowserRouter>
  );
}
