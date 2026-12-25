// The question the assistant cannot answer itself: save this change or not? The answer is one of two buttons,
// and nothing is typed. What is saved is the proposal as the card shows it.
import { useEffect, useState } from "react";
import { decide } from "./api";

function show(value) {
  return value === null || value === undefined || value === "" ? "empty" : String(value);
}

/**
 * card: { id, checkFirst, proposal: { id, tree_id, field, current_value, proposed_value, reason } }
 * onDecided: called with the server's words once it has answered the decision.
 */
export default function ApprovalCard({ card, onDecided }) {
  const proposal = card.proposal;
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  // The buttons wake up a second after the card appears. Without this, a double click on one card would also
  // answer the card that takes its place, unread.
  const [awake, setAwake] = useState(false);
  useEffect(() => {
    const timer = setTimeout(() => setAwake(true), 1000);
    return () => clearTimeout(timer);
  }, []);

  async function answer(accept) {
    setBusy(true);
    setProblem("");
    try {
      // On Approve the server saves this one field and checks it. The chat then replaces this card with the outcome.
      const outcome = await decide(card.id, { accept });
      onDecided?.(outcome.message);
    } catch (error) {
      setProblem(error instanceof Error ? error.message : String(error));
      setBusy(false);
    }
  }

  return (
    <calcite-card className="approval" label="Approval needed">
      <span slot="heading">Save this change?</span>
      <span slot="description">
        {proposal.tree_id}, {proposal.field} (proposal {proposal.id})
      </span>
      <div className="approval__change">
        <div>
          <span>Now</span>
          <b>{show(proposal.current_value)}</b>
        </div>
        <div>
          <span>Proposed</span>
          <b>{show(proposal.proposed_value)}</b>
        </div>
      </div>
      <p className="approval__reason">
        <span>Reason given by the assistant (not checked)</span>
        {proposal.reason}
      </p>
      {card.checkFirst && (
        <calcite-notice open kind="warning" icon scale="s" width="full">
          <div slot="message">The assistant has not seen this tree. Check the photo or the site before you approve.</div>
        </calcite-notice>
      )}
      {problem && (
        <calcite-notice open kind="danger" icon scale="s" width="full">
          <div slot="message">{problem}</div>
        </calcite-notice>
      )}
      <div slot="footer-end" className="approval__buttons">
        <calcite-button appearance="outline" kind="danger" disabled={busy || !awake} onClick={() => void answer(false)}>
          Decline
        </calcite-button>
        <calcite-button kind="brand" loading={busy} disabled={busy || !awake} onClick={() => void answer(true)}>
          Approve and save
        </calcite-button>
      </div>
    </calcite-card>
  );
}
