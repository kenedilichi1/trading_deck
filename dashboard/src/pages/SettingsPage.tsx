import { useState, type SyntheticEvent } from "react";
import { api } from "../api/client";
import type {
  AuditEntry,
  PolicyChange,
  RiskChanges,
  RiskPreview,
  RiskSaved,
  SettingField,
} from "../api/types";
import { Empty, ErrorNote, Loaded, Loading } from "../components/States";
import { SessionNotice, useSession } from "../lib/session";
import { useApi } from "../lib/useApi";

const LEVERAGE_PATH = "leverage.max_leverage";

type FormValue = string | string[];

function initial(field: SettingField): FormValue {
  const v = field.value;
  if (Array.isArray(v)) return [...v];
  return v === null ? "" : String(v);
}

function same(a: FormValue, b: FormValue): boolean {
  if (Array.isArray(a) && Array.isArray(b)) {
    return a.length === b.length && [...a].sort().join() === [...b].sort().join();
  }
  return a === b;
}

/** The value the API expects for a field the owner edited. */
function toInput(field: SettingField, value: FormValue): RiskChanges[string] {
  if (Array.isArray(value)) return value;
  const text = value.trim();
  if (field.kind === "leverage") return text === "" ? null : Number(text);
  if (field.kind === "count") return Number(text);
  return text;
}

function show(value: PolicyChange["old"]): string {
  if (value === null) return "unset";
  return Array.isArray(value) ? value.join(", ") : String(value);
}

function FieldInput(props: {
  field: SettingField;
  value: FormValue;
  pairs: string[];
  onChange: (v: FormValue) => void;
}) {
  const { field, value } = props;
  if (field.kind === "pairs") {
    const chosen = Array.isArray(value) ? value : [];
    return (
      <fieldset className="pairs">
        <legend>{field.label}</legend>
        {props.pairs.map((pair) => (
          <label key={pair}>
            <input
              type="checkbox"
              checked={chosen.includes(pair)}
              onChange={(e) => {
                props.onChange(e.target.checked ? [...chosen, pair] : chosen.filter((p) => p !== pair));
              }}
            />
            {pair}
          </label>
        ))}
      </fieldset>
    );
  }
  const text = Array.isArray(value) ? value.join(", ") : value;
  if (field.kind === "choice") {
    return (
      <label>
        {field.label}
        <select
          value={text}
          onChange={(e) => {
            props.onChange(e.target.value);
          }}
        >
          {field.choices?.map((c) => (
            <option key={c} value={c}>
              {c}
            </option>
          ))}
        </select>
      </label>
    );
  }
  const numeric = field.kind === "count" || field.kind === "leverage";
  return (
    <label>
      {field.label}
      <input
        type={numeric ? "number" : "text"}
        step={numeric ? "any" : undefined}
        value={text}
        onChange={(e) => {
          props.onChange(e.target.value);
        }}
      />
    </label>
  );
}

function ChangesTable({ changes }: { changes: PolicyChange[] }) {
  return (
    <table aria-label="Changes">
      <thead>
        <tr>
          <th>Setting</th>
          <th>Now</th>
          <th>New</th>
          <th>Risk</th>
        </tr>
      </thead>
      <tbody>
        {changes.map((c) => (
          <tr key={c.field} className={c.increases_risk ? "increase" : ""}>
            <td>{c.label}</td>
            <td>{show(c.old)}</td>
            <td>{show(c.new)}</td>
            <td>{c.increases_risk ? "INCREASES risk" : "no increase"}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function RiskForm(props: {
  fields: SettingField[];
  pairs: string[];
  onSaved: (saved: RiskSaved) => void;
}) {
  const { active } = useSession();
  const editable = props.fields.filter((f) => f.editable && (f.kind !== "text" && f.kind !== "flag"));
  const frozen = props.fields.filter((f) => !f.editable);
  const [values, setValues] = useState<Record<string, FormValue>>(() =>
    Object.fromEntries(editable.map((f) => [f.path, initial(f)])),
  );
  const [preview, setPreview] = useState<RiskPreview | null>(null);
  const [confirmation, setConfirmation] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const changes: RiskChanges = {};
  for (const f of editable) {
    const now = values[f.path];
    if (now !== undefined && !same(now, initial(f))) changes[f.path] = toInput(f, now);
  }
  const changed = Object.keys(changes).length > 0;

  const edit = (path: string, value: FormValue) => {
    setValues((previous) => ({ ...previous, [path]: value }));
    setPreview(null); // a preview belongs to the exact values it was made from
    setConfirmation("");
    setError(null);
  };

  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const doPreview = (event: SyntheticEvent) => {
    event.preventDefault();
    void run(async () => {
      setPreview(await api.previewRisk(changes));
    });
  };

  const doSave = () => {
    if (preview === null) return;
    void run(async () => {
      props.onSaved(await api.saveRisk(changes, confirmation));
    });
  };

  return (
    <>
      <form onSubmit={doPreview}>
        <fieldset disabled={!active} className="form-grid">
          {editable.map((f) => (
            <FieldInput
              key={f.path}
              field={f}
              value={values[f.path] ?? ""}
              pairs={props.pairs}
              onChange={(v) => {
                edit(f.path, v);
              }}
            />
          ))}
          <div>
            <button type="submit" disabled={!active || !changed || busy}>
              Preview
            </button>
          </div>
        </fieldset>
        <SessionNotice />
      </form>

      {preview !== null && (
        <section aria-label="Preview" className="card">
          <h3>Preview</h3>
          {preview.increases_risk && (
            <div className="increase-banner" role="alert" aria-label="Risk increase">
              These changes INCREASE risk
            </div>
          )}
          <ChangesTable changes={preview.changes} />
          <label>
            Type {preview.required_confirmation} to confirm
            <input
              value={confirmation}
              autoComplete="off"
              onChange={(e) => {
                setConfirmation(e.target.value);
              }}
            />
          </label>
          <button
            type="button"
            className={preview.increases_risk ? "danger" : ""}
            disabled={!active || busy || confirmation !== preview.required_confirmation}
            onClick={doSave}
          >
            Save
          </button>
        </section>
      )}
      {error !== null && (
        <p className="error" role="alert">
          {error}
        </p>
      )}

      <section aria-label="Fixed settings" className="card">
        <h3>Fixed settings</h3>
        <p className="muted">These cannot be changed from the dashboard.</p>
        <dl className="policy">
          {frozen.map((f) => (
            <div key={f.path} data-testid={`frozen-${f.path}`}>
              <dt>{f.label}</dt>
              <dd>
                {typeof f.value === "boolean" ? (f.value ? "yes" : "no") : String(f.value ?? "unset")}
                {f.note !== null && f.note !== undefined && <div className="muted">{f.note}</div>}
              </dd>
            </div>
          ))}
        </dl>
      </section>
    </>
  );
}

function AuditLog({ version }: { version: number }) {
  const { state } = useApi(api.riskAudit, `audit:${String(version)}`);
  return (
    <section aria-label="Audit log">
      <h2>Audit log</h2>
      <Loaded state={state}>
        {(entries: AuditEntry[]) =>
          entries.length === 0 ? (
            <Empty>No risk changes have been saved from the dashboard yet.</Empty>
          ) : (
            <div className="scroll">
              <table>
                <thead>
                  <tr>
                    <th>Time</th>
                    <th>Confirmation</th>
                    <th>Changes</th>
                    <th>Backup</th>
                  </tr>
                </thead>
                <tbody>
                  {entries.map((entry) => (
                    <tr key={`${entry.time}-${entry.backup}`}>
                      <td>{entry.time.slice(0, 19).replace("T", " ")} UTC</td>
                      <td>{entry.confirmation}</td>
                      <td>
                        <ul>
                          {entry.changes.map((c) => (
                            <li key={c.field} className={c.increases_risk ? "loss" : ""}>
                              {c.label}: {show(c.old)} to {show(c.new)}
                            </li>
                          ))}
                        </ul>
                      </td>
                      <td>
                        <code>{entry.backup}</code>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )
        }
      </Loaded>
    </section>
  );
}

export function SettingsPage() {
  const [version, setVersion] = useState(0);
  const [saved, setSaved] = useState<RiskSaved | null>(null);
  const { state } = useApi(api.riskSettings, `risk-settings:${String(version)}`);

  return (
    <>
      <h2>Settings: risk limits</h2>
      <p className="muted">
        Changes take effect at the next policy load. Backtests and replays read the limits when they
        start. The account mode (DEMO or LIVE) is never set here.
      </p>
      {state.status === "loading" && <Loading />}
      {state.status === "error" && <ErrorNote message={state.message} />}
      {state.status === "ready" && !state.data.valid && (
        <p className="error" role="alert">
          The risk file is not valid: {state.data.error}
        </p>
      )}
      {state.status === "ready" && state.data.valid && (
        <>
          {state.data.fields.some((f) => f.path === LEVERAGE_PATH && f.value === null) && (
            <div className="cta" role="note">
              <strong>Set a leverage cap: no trade is allowed until you do</strong>
            </div>
          )}
          {saved !== null && (
            <p className="saved" role="status">
              Saved. The previous file was copied to <code>{saved.backup}</code>
            </p>
          )}
          <RiskForm
            key={JSON.stringify(state.data.fields)}
            fields={state.data.fields}
            pairs={state.data.available_pairs}
            onSaved={(result) => {
              setSaved(result);
              setVersion((n) => n + 1);
            }}
          />
        </>
      )}
      <AuditLog version={version} />
    </>
  );
}
