import { lazy } from "react";
import { Navigate, Route, Routes } from "react-router-dom";
import { Shell } from "@/components/Shell";
import { PreferencesProvider } from "@/providers/preferences";
import { SessionProvider } from "@/providers/session";

/** Each page is its own chunk, loaded when first opened. */
const ChartsPage = lazy(() => import("@/pages/ChartsPage").then((m) => ({ default: m.ChartsPage })));
const CryptoPage = lazy(() => import("@/pages/CryptoPage").then((m) => ({ default: m.CryptoPage })));
const DataPage = lazy(() => import("@/pages/DataPage").then((m) => ({ default: m.DataPage })));
const DayReviewPage = lazy(() => import("@/pages/DayReviewPage").then((m) => ({ default: m.DayReviewPage })));
const GetStartedPage = lazy(() => import("@/pages/GetStartedPage").then((m) => ({ default: m.GetStartedPage })));
const HomePage = lazy(() => import("@/pages/HomePage").then((m) => ({ default: m.HomePage })));
const MoneyRiskPage = lazy(() => import("@/pages/MoneyRiskPage").then((m) => ({ default: m.MoneyRiskPage })));
const ResearchLabPage = lazy(() => import("@/pages/ResearchLabPage").then((m) => ({ default: m.ResearchLabPage })));
const ResultsPage = lazy(() => import("@/pages/ResultsPage").then((m) => ({ default: m.ResultsPage })));
const SafetyPage = lazy(() => import("@/pages/SafetyPage").then((m) => ({ default: m.SafetyPage })));
const StrategiesPage = lazy(() => import("@/pages/StrategiesPage").then((m) => ({ default: m.StrategiesPage })));
const NewsPage = lazy(() => import("@/pages/News").then((m) => ({ default: m.NewsPage })));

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
            <Route path="crypto" element={<CryptoPage />} />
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
