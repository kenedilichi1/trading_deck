import { Navigate, Route, Routes } from "react-router-dom";
import { Shell } from "./components/Shell";
import { PreferencesProvider } from "./lib/preferences";
import { SessionProvider } from "./lib/session";
import { ChartsPage } from "./pages/ChartsPage";
import { DataPage } from "./pages/DataPage";
import { DayReviewPage } from "./pages/DayReviewPage";
import { GetStartedPage } from "./pages/GetStartedPage";
import { HomePage } from "./pages/HomePage";
import { MoneyRiskPage } from "./pages/MoneyRiskPage";
import { NewsPage } from "./pages/News";
import { ResearchLabPage } from "./pages/ResearchLabPage";
import { ResultsPage } from "./pages/ResultsPage";
import { SafetyPage } from "./pages/SafetyPage";
import { StrategiesPage } from "./pages/StrategiesPage";

export function App() {
  return (
    <SessionProvider>
      <PreferencesProvider>
        <Routes>
          <Route element={<Shell />}>
            <Route index element={<HomePage />} />
            <Route path="get-started" element={<GetStartedPage />} />
            <Route path="risk" element={<MoneyRiskPage />} />
            <Route path="strategies" element={<StrategiesPage />} />
            <Route path="charts" element={<ChartsPage />} />
            <Route path="day-review" element={<DayReviewPage />} />
            <Route path="research" element={<ResearchLabPage />} />
            <Route path="results" element={<ResultsPage />} />
            <Route path="news" element={<NewsPage />} />
            <Route path="data" element={<DataPage />} />
            <Route path="safety" element={<SafetyPage />} />

            {/* Friendly aliases for previous routes */}
            <Route path="settings" element={<Navigate replace to="/risk" />} />
            <Route path="decisions" element={<Navigate replace to="/results?source=run" />} />
            <Route path="decisions/:id" element={<Navigate replace to="/results?source=run" />} />
            <Route path="journal" element={<Navigate replace to="/results?source=run" />} />
            <Route path="jobs" element={<Navigate replace to="/results?tab=activity" />} />
            <Route path="run" element={<Navigate replace to="/strategies" />} />
            <Route path="system" element={<Navigate replace to="/safety" />} />
          </Route>
        </Routes>
      </PreferencesProvider>
    </SessionProvider>
  );
}
