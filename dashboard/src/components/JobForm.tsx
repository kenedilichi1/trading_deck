import { useState, type ReactNode, type SyntheticEvent } from "react";
import { api } from "../api/client";
import type { JobRequest } from "../api/types";
import { SessionNotice, useSession } from "../lib/session";

/** One form that starts one job. The write controls are off until there is a session. */
export function JobForm(props: {
  title: string;
  submitLabel: string;
  highlighted?: boolean;
  build: () => JobRequest;
  onStarted: () => void;
  children: ReactNode;
}) {
  const { active } = useSession();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (event: SyntheticEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.startJob(props.build());
      props.onStarted();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section
      aria-label={props.title}
      className={props.highlighted ? "card prefilled" : "card"}
    >
      <h3>{props.title}</h3>
      <form
        onSubmit={(e) => {
          void submit(e);
        }}
      >
        <fieldset disabled={!active} className="form-grid">
          {props.children}
          <div>
            <button type="submit" disabled={!active || busy}>
              {props.submitLabel}
            </button>
          </div>
        </fieldset>
        <SessionNotice />
        {error !== null && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
      </form>
    </section>
  );
}

export function Text(props: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  type?: "text" | "date" | "number";
  list?: string;
  required?: boolean;
  step?: string;
}) {
  return (
    <label>
      {props.label}
      <input
        type={props.type ?? "text"}
        value={props.value}
        list={props.list}
        required={props.required}
        step={props.step}
        onChange={(e) => {
          props.onChange(e.target.value);
        }}
      />
    </label>
  );
}
