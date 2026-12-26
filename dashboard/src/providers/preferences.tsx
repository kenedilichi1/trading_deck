import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { api } from "@/api/client";
import type { DashboardPreferences } from "@/types/api";
import { parseBalance } from "@/utils/riskMath";

const DEFAULT_PREFS: DashboardPreferences = {
  account_balance: "100",
  wizard_completed: false,
  account_path: "demo",
};

interface PreferencesValue {
  prefs: DashboardPreferences;
  balance: number;
  loaded: boolean;
  save: (patch: Partial<DashboardPreferences>) => Promise<DashboardPreferences>;
  reload: () => void;
}

const PreferencesContext = createContext<PreferencesValue>({
  prefs: DEFAULT_PREFS,
  balance: 100,
  loaded: true,
  save: (patch) => Promise.resolve({ ...DEFAULT_PREFS, ...patch }),
  reload: () => undefined,
});

export function PreferencesProvider({ children }: { children: ReactNode }) {
  const [prefs, setPrefs] = useState<DashboardPreferences>(DEFAULT_PREFS);
  const [loaded, setLoaded] = useState(false);

  const load = useCallback(() => {
    api
      .preferences()
      .then((data) => {
        setPrefs(data);
        setLoaded(true);
      })
      .catch(() => {
        setLoaded(true);
      });
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const save = useCallback(
    async (patch: Partial<DashboardPreferences>) => {
      const next: DashboardPreferences = { ...prefs, ...patch };
      const saved = await api.savePreferences(next);
      setPrefs(saved);
      return saved;
    },
    [prefs],
  );

  return (
    <PreferencesContext.Provider
      value={{
        prefs,
        balance: parseBalance(prefs.account_balance),
        loaded,
        save,
        reload: load,
      }}
    >
      {children}
    </PreferencesContext.Provider>
  );
}

export function usePreferences(): PreferencesValue {
  return useContext(PreferencesContext);
}
