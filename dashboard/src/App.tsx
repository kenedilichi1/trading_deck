import { Route, Routes } from "react-router-dom";
import { Shell } from "./components/Shell";
import { SessionProvider } from "./lib/session";
import { DataPage } from "./pages/DataPage";
import { DecisionDetailPage } from "./pages/DecisionDetailPage";
import { DecisionsPage } from "./pages/DecisionsPage";
import { JournalPage } from "./pages/JournalPage";
import { JobsPage } from "./pages/JobsPage";
import { OverviewPage } from "./pages/OverviewPage";
import { RunPage } from "./pages/RunPage";
import { SettingsPage } from "./pages/SettingsPage";
import { StrategiesPage } from "./pages/StrategiesPage";
import { SystemPage } from "./pages/SystemPage";

export function App() {
  return (
    <SessionProvider>
      <Routes>
        <Route element={<Shell />}>
          <Route index element={<OverviewPage />} />
          <Route path="decisions" element={<DecisionsPage />} />
          <Route path="decisions/:id" element={<DecisionDetailPage />} />
          <Route path="journal" element={<JournalPage />} />
          <Route path="system" element={<SystemPage />} />
          <Route path="run" element={<RunPage />} />
          <Route path="data" element={<DataPage />} />
          <Route path="jobs" element={<JobsPage />} />
          <Route path="strategies" element={<StrategiesPage />} />
          <Route path="settings" element={<SettingsPage />} />
        </Route>
      </Routes>
    </SessionProvider>
  );
}
