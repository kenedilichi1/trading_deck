import { useState, type SyntheticEvent } from "react";
import { api } from "../api/client";
import type { KillSwitchState } from "../api/types";
import { SessionNotice, useSession } from "../lib/session";

/** The word the owner types to clear the switch; the API requires exactly this. */
const CLEAR_WORD = "CLEAR";

function EngageDialog(props: { run: string; onClose: () => void; onDone: () => void }) {
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (event: SyntheticEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.engageKillSwitch(props.run, reason.trim());
      props.onDone();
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
            The desk stops placing orders in this run. You can clear it later from System, with
            Clear kill switch.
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

function ClearDialog(props: { run: string; onClose: () => void; onDone: () => void }) {
  const [word, setWord] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const ready = word === CLEAR_WORD && reason.trim() !== "";

  const submit = async (event: SyntheticEvent) => {
    event.preventDefault();
    if (!ready) return;
    setBusy(true);
    setError(null);
    try {
      await api.clearKillSwitch(props.run, word, reason.trim());
      props.onDone();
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
        aria-labelledby="clear-title"
        onKeyDown={(e) => {
          if (e.key === "Escape") props.onClose();
        }}
      >
        <form
          onSubmit={(e) => {
            void submit(e);
          }}
        >
          <h3 id="clear-title">Clear the kill switch?</h3>
          <p>
            The desk may place orders again in this run. Make sure you know why it was stopped.
            The reason is written to the event log and the audit log.
          </p>
          <label>
            Type {CLEAR_WORD} to confirm
            <input
              autoFocus
              value={word}
              autoComplete="off"
              onChange={(e) => {
                setWord(e.target.value);
              }}
            />
          </label>
          <label>
            Reason
            <input
              value={reason}
              maxLength={500}
              placeholder="Why is it safe to resume?"
              onChange={(e) => {
                setReason(e.target.value);
              }}
            />
          </label>
          {error !== null && (
            <p className="error" role="alert">
              Could not clear: {error}
            </p>
          )}
          <div className="dialog-actions">
            <button type="button" onClick={props.onClose} disabled={busy}>
              Cancel
            </button>
            <button type="submit" className="danger" disabled={busy || !ready}>
              Confirm clear
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

/** Engage is one click and a reason; clearing is deliberate (typed CLEAR and a reason). The
 * Clear button shows only while the switch is engaged. */
export function KillSwitchControl(props: {
  run: string;
  state: KillSwitchState;
  onChanged: () => void;
}) {
  const [dialog, setDialog] = useState<"engage" | "clear" | null>(null);
  const { active } = useSession();
  const { engaged } = props.state;
  const done = () => {
    setDialog(null);
    props.onChanged();
  };
  const close = () => {
    setDialog(null);
  };
  return (
    <section aria-label="Kill switch" className="card">
      <h3>Kill switch</h3>
      <p>
        State:{" "}
        <strong className={engaged ? "loss" : ""}>{engaged ? "ENGAGED" : "not engaged"}</strong>
        {engaged && props.state.reason !== null && <span className="muted"> ({props.state.reason})</span>}
      </p>
      <div className="dialog-actions">
        <button
          type="button"
          className="danger"
          disabled={engaged}
          onClick={() => {
            setDialog("engage");
          }}
        >
          Engage kill switch
        </button>
        {engaged && (
          <button
            type="button"
            disabled={!active}
            onClick={() => {
              setDialog("clear");
            }}
          >
            Clear kill switch
          </button>
        )}
      </div>
      {engaged && <SessionNotice />}
      {dialog === "engage" && <EngageDialog run={props.run} onClose={close} onDone={done} />}
      {dialog === "clear" && <ClearDialog run={props.run} onClose={close} onDone={done} />}
    </section>
  );
}
