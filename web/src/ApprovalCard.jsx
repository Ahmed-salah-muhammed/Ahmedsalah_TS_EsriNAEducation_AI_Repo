// The question the assistant cannot answer itself: save this change or not?
import { useState } from "react";
import { decide } from "./api";

function show(value) {
  return value === null || value === undefined || value === "" ? "empty" : String(value);
}

/** card: { id, needsEvidence, proposal: { id, tree_id, field, current_value, proposed_value, reason } } */
export default function ApprovalCard({ card }) {
  const proposal = card.proposal;
  const [value, setValue] = useState(show(proposal.proposed_value));
  const [evidence, setEvidence] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");

  async function answer(accept) {
    setBusy(true);
    setProblem("");
    try {
      // On Approve the server saves this one field and checks it. The chat then replaces this card with the outcome.
      await decide(card.id, { accept, value, evidence });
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
      {card.needsEvidence && (
        <calcite-notice open kind="warning" icon scale="s" width="full">
          <div slot="message">The assistant has not seen this tree. Check the photo or the site before you approve.</div>
        </calcite-notice>
      )}
      <calcite-label scale="s">
        Value to save
        <calcite-input-text
          label="Value to save"
          value={value}
          disabled={busy}
          oncalciteInputTextInput={(event) => setValue(event.target.value)}
        />
      </calcite-label>
      <calcite-label scale="s">
        How did you check it?{card.needsEvidence ? "" : " (optional)"}
        <calcite-input-text
          label="How did you check it?"
          value={evidence}
          placeholder="Photo, site visit, call with the crew"
          maxLength={300}
          disabled={busy}
          oncalciteInputTextInput={(event) => setEvidence(event.target.value)}
        />
      </calcite-label>
      {problem && (
        <calcite-notice open kind="danger" icon scale="s" width="full">
          <div slot="message">{problem}</div>
        </calcite-notice>
      )}
      <div slot="footer-end" className="approval__buttons">
        <calcite-button appearance="outline" kind="danger" disabled={busy} onClick={() => void answer(false)}>
          Decline
        </calcite-button>
        <calcite-button kind="brand" loading={busy} disabled={busy} onClick={() => void answer(true)}>
          Approve and save
        </calcite-button>
      </div>
    </calcite-card>
  );
}
