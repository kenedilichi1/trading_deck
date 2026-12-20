import { useOutletContext } from "react-router-dom";
import { api } from "../api/client";
import type { PolicySummary } from "../api/types";
import { KillSwitchControl } from "../components/KillSwitchControl";
import type { ShellContext } from "../components/Shell";
import { Empty, ErrorNote, Loaded } from "../components/States";
import { percent, when, words } from "../lib/format";
import { useApi } from "../lib/useApi";

function Policy({ policy }: { policy: PolicySummary }) {
  const rows: [string, string][] = [
    ["Account mode", policy.account_mode],
    ["Allowed pairs", policy.allowed_pairs.join(", ")],
    ["Risk per trade", percent(policy.risk_pct)],
    ["Max risk per trade", percent(policy.max_risk_pct)],
    ["Daily loss limit", percent(policy.daily_pct)],
    ["Weekly loss limit", percent(policy.weekly_pct)],
    ["Max drawdown", percent(policy.max_drawdown_pct)],
    ["Max risk per currency", percent(policy.max_risk_per_currency_pct)],
    ["Max open trades", String(policy.max_open_trades)],
  ];
  return (
    <>
      <div
        className="leverage"
        data-testid="leverage-cap"
        data-set={policy.leverage_set}
      >
        Leverage cap:{" "}
        {policy.leverage_set ? (
          <strong>{policy.max_leverage}x</strong>
        ) : (
          <strong>NOT SET</strong>
        )}
        {!policy.leverage_set && (
          <span> The owner has not set a leverage cap in the risk policy.</span>
        )}
      </div>
      <dl className="policy">
        {rows.map(([label, value]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
    </>
  );
}

export function SystemPage() {
  const { run, reloadOverview } = useOutletContext<ShellContext>();
  const system = useApi(() => api.system(run), run);
  return (
    <>
      <h2>System</h2>
      <Loaded state={system.state}>
        {(view) => (
          <>
            <KillSwitchControl
              run={run}
              state={view.kill_switch}
              onChanged={() => {
                system.reload();
                reloadOverview();
              }}
            />
            <section aria-label="Risk policy">
              <h3>Risk policy</h3>
              {view.policy !== null && <Policy policy={view.policy} />}
              {view.policy_error !== null && <ErrorNote message={view.policy_error} />}
              <p className="muted">Limits are owner-only. The dashboard cannot change them.</p>
            </section>
            <section>
              <h3>Recent events</h3>
              {view.events.length === 0 ? (
                <Empty>No events yet.</Empty>
              ) : (
                <div className="scroll">
                  <table aria-label="Recent events">
                    <thead>
                      <tr>
                        <th>Time</th>
                        <th>Kind</th>
                        <th>Detail</th>
                      </tr>
                    </thead>
                    <tbody>
                      {view.events.map((e) => (
                        <tr key={e.seq}>
                          <td>{when(e.time)}</td>
                          <td>{words(e.kind)}</td>
                          <td>{e.detail}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
            <section>
              <h3>Data freshness</h3>
              {view.freshness.length === 0 ? (
                <Empty>No stored bars for the allowed pairs.</Empty>
              ) : (
                <table aria-label="Data freshness">
                  <thead>
                    <tr>
                      <th>Symbol</th>
                      <th>Timeframe</th>
                      <th>Last bar</th>
                    </tr>
                  </thead>
                  <tbody>
                    {view.freshness.map((f) => (
                      <tr key={`${f.symbol}-${f.timeframe}`}>
                        <td>{f.symbol}</td>
                        <td>{f.timeframe}</td>
                        <td>{when(f.last_bar_time)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </section>
            <p className="muted">
              Database schema version <span data-testid="schema-version">{view.schema_version}</span>
            </p>
          </>
        )}
      </Loaded>
    </>
  );
}
