import { Route, Routes } from "react-router-dom";
import { Shell } from "./components/Shell";
import { DecisionDetailPage } from "./pages/DecisionDetailPage";
import { DecisionsPage } from "./pages/DecisionsPage";
import { JournalPage } from "./pages/JournalPage";
import { OverviewPage } from "./pages/OverviewPage";
import { SystemPage } from "./pages/SystemPage";

export function App() {
  return (
    <Routes>
      <Route element={<Shell />}>
        <Route index element={<OverviewPage />} />
        <Route path="decisions" element={<DecisionsPage />} />
        <Route path="decisions/:id" element={<DecisionDetailPage />} />
        <Route path="journal" element={<JournalPage />} />
        <Route path="system" element={<SystemPage />} />
      </Route>
    </Routes>
  );
}
