

/** Pages are loaded on demand in the app. Tests that render <App/> load them all up front, so a
 * slow first load cannot make a test time out. */
export async function preloadPages(): Promise<void> {
  await Promise.all([
    import("@/pages/ChartsPage"),
    import("@/pages/CryptoPage"),
    import("@/pages/DataPage"),
    import("@/pages/DayReviewPage"),
    import("@/pages/GetStartedPage"),
    import("@/pages/HomePage"),
    import("@/pages/MoneyRiskPage"),
    import("@/pages/News"),
    import("@/pages/ResearchLabPage"),
    import("@/pages/ResultsPage"),
    import("@/pages/SafetyPage"),
    import("@/pages/StrategiesPage"),
  ]);
}
