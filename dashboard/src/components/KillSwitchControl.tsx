import { useState, type SyntheticEvent } from "react";
import { api } from "../api/client";
import type { KillSwitchState } from "../api/types";

function ConfirmDialog(props: { run: string; onClose: () => void; onEngaged: () => void }) {
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (event: SyntheticEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.engageKillSwitch(props.run, reason.trim());
      props.onEngaged();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setBusy(false);
    }
  };

  return (
    <div className="backdrop">
      <div
        className="dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="kill-title"
        onKeyDown={(e) => {
          if (e.key === "Escape") props.onClose();
        }}
      >
        <form
          onSubmit={(e) => {
            void submit(e);
          }}
        >
          <h3 id="kill-title">Engage the kill switch?</h3>
          <p>
            The desk stops placing orders in this run. Only you can clear it, from a terminal with{" "}
            <code>desk kill --clear</code>.
          </p>
          <label>
            Reason
            <input
              autoFocus
              value={reason}
              maxLength={500}
              placeholder="Why are you stopping the desk?"
              onChange={(e) => {
                setReason(e.target.value);
              }}
            />
          </label>
          {error !== null && (
            <p className="error" role="alert">
              Could not engage: {error}
            </p>
          )}
          <div className="dialog-actions">
            <button type="button" onClick={props.onClose} disabled={busy}>
              Cancel
            </button>
            <button type="submit" className="danger" disabled={busy}>
              Confirm engage
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

/** The one write action of the dashboard. There is deliberately no clear button. */
export function KillSwitchControl(props: {
  run: string;
  state: KillSwitchState;
  onEngaged: () => void;
}) {
  const [open, setOpen] = useState(false);
  const { engaged } = props.state;
  return (
    <section aria-label="Kill switch" className="card">
      <h3>Kill switch</h3>
      <p>
        State:{" "}
        <strong className={engaged ? "loss" : ""}>{engaged ? "ENGAGED" : "not engaged"}</strong>
        {engaged && props.state.reason !== null && <span className="muted"> ({props.state.reason})</span>}
      </p>
      <button
        type="button"
        className="danger"
        disabled={engaged}
        onClick={() => {
          setOpen(true);
        }}
      >
        Engage kill switch
      </button>
      <p className="muted">
        Clear it with <code>desk kill --clear</code> in a terminal. The dashboard cannot clear it.
      </p>
      {open && (
        <ConfirmDialog
          run={props.run}
          onClose={() => {
            setOpen(false);
          }}
          onEngaged={() => {
            setOpen(false);
            props.onEngaged();
          }}
        />
      )}
    </section>
  );
}
