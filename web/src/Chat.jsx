// The chat panel: questions, the assistant's steps, approval cards and answers.
//
// One turn is one question and everything that came back for it:
//   { question, note, steps, answer, error, cards, busy }
// A step is a thought ({ kind: "thought", text }) or a tool call ({ kind: "tool", id, name, arguments, result, failed }).
// A card is an approval question ({ id, needsEvidence, proposal, closed }); "closed" holds the outcome once logged.
import { useEffect, useRef, useState } from "react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import ApprovalCard from "./ApprovalCard";
import { ask } from "./api";

const STARTERS = [
  "What can you read and write here?",
  "Which districts have the most poor trees? Cite the tree IDs.",
  "Find records that look wrong.",
];

function message(problem) {
  return problem instanceof Error ? problem.message : String(problem);
}

function Steps({ steps }) {
  return (
    <calcite-accordion appearance="transparent" scale="s" selectionMode="multiple">
      <calcite-accordion-item heading={`Steps (${steps.length})`} iconStart="list-check" expanded>
        <ol className="steps">
          {steps.map((step, index) =>
            step.kind === "thought" ? (
              <li key={index} className="step step--thought">
                <calcite-icon icon="lightbulb" scale="s" />
                <span>{step.text}</span>
              </li>
            ) : (
              <li key={index} className="step">
                <calcite-icon icon="wrench" scale="s" />
                <div className="step__body">
                  <code>{step.name}</code>
                  <span className="step__arguments">{JSON.stringify(step.arguments)}</span>
                  {step.result === undefined ? (
                    <calcite-loader inline label="Running" />
                  ) : (
                    <details>
                      <summary className={step.failed ? "step__failed" : undefined}>
                        {step.failed ? "Refused or failed" : "Answer"}
                      </summary>
                      <pre>{step.result}</pre>
                    </details>
                  )}
                </div>
              </li>
            ),
          )}
        </ol>
      </calcite-accordion-item>
    </calcite-accordion>
  );
}

export default function Chat({ status, onShow, onSaved }) {
  const [turns, setTurns] = useState([]);
  const [text, setText] = useState("");
  const [mcp, setMcp] = useState(status.mcp.connected);
  const [note, setNote] = useState(""); // shown above the next question
  const chat = useRef(crypto.randomUUID());
  const bottom = useRef(null);
  const busy = turns.at(-1)?.busy ?? false;

  // Keep the newest message in view. Calcite components get their height a moment after they appear,
  // so scroll once now and once more shortly after.
  useEffect(() => {
    const down = () => void bottom.current?.scrollIntoView({ block: "end" });
    down();
    const later = window.setTimeout(down, 300);
    return () => window.clearTimeout(later);
  }, [turns]);

  /**
   * One conversation has one setting. Changing the switch starts a new conversation, so with MCP off
   * the model really has nothing from the layer: not the tools, and not the earlier answers.
   */
  function switchMcp(on) {
    setMcp(on);
    chat.current = crypto.randomUUID();
    setNote(`MCP switched ${on ? "on" : "off"}. A new conversation starts here: the assistant no longer has the earlier answers.`);
  }

  /** Change the turn that is being answered. */
  function change(edit) {
    setTurns((all) => all.map((turn, index) => (index === all.length - 1 ? edit(turn) : turn)));
  }

  /** One event from the server's stream. The list of event types is in api.js. */
  function onEvent(event) {
    switch (event.type) {
      case "thought":
        return change((t) => ({ ...t, steps: [...t.steps, { kind: "thought", text: event.text }] }));
      case "tool":
        return change((t) => ({
          ...t,
          steps: [...t.steps, { kind: "tool", id: event.id, name: event.name, arguments: event.arguments }],
        }));
      case "tool_result":
        return change((t) => ({
          ...t,
          steps: t.steps.map((s) =>
            s.kind === "tool" && s.id === event.id ? { ...s, result: event.text, failed: event.failed } : s,
          ),
        }));
      case "map":
        return onShow(event.tree_ids);
      case "approval":
        return change((t) => ({
          ...t,
          cards: [...t.cards, { id: event.id, needsEvidence: event.needs_evidence, proposal: event.proposal }],
        }));
      case "approval_closed":
        onSaved();
        return change((t) => ({
          ...t,
          cards: t.cards.map((card) => (card.id === event.id ? { ...card, closed: event.message } : card)),
        }));
      case "text":
        return change((t) => ({ ...t, answer: t.answer ? `${t.answer}\n\n${event.text}` : event.text }));
      case "error":
        return change((t) => ({ ...t, error: event.message }));
      case "done":
        return change((t) => ({ ...t, busy: false }));
    }
  }

  async function send(question) {
    const asked = question.trim();
    if (!asked || busy) return;
    setText("");
    setNote("");
    setTurns((all) => [...all, { question: asked, note, steps: [], answer: "", cards: [], busy: true }]);
    try {
      await ask({ chat: chat.current, message: asked, mcp }, onEvent);
    } catch (problem) {
      change((t) => ({ ...t, error: message(problem) }));
    } finally {
      change((t) => ({ ...t, busy: false }));
    }
  }

  return (
    <calcite-panel heading="Review assistant" description={`${status.model}, reviewer: ${status.reviewer}`}>
      <calcite-label slot="header-actions-end" layout="inline" scale="s" className="mcp-switch">
        MCP
        <calcite-switch
          label="Use the MCP tools"
          checked={mcp}
          disabled={!status.mcp.connected || busy}
          oncalciteSwitchChange={(event) => switchMcp(event.target.checked)}
        />
      </calcite-label>

      <div className="chat">
        {!status.has_key && (
          <calcite-notice open kind="warning" icon scale="s" width="full">
            <div slot="message">GEMINI_API_KEY is missing from the .env file.</div>
          </calcite-notice>
        )}
        {status.mcp.error && (
          <calcite-notice open kind="danger" icon scale="s" width="full">
            <div slot="title">The MCP server did not start</div>
            <div slot="message">{status.mcp.error}</div>
          </calcite-notice>
        )}

        {turns.length === 0 && (
          <div className="starters">
            {STARTERS.map((starter) => (
              <calcite-button key={starter} appearance="outline" scale="s" onClick={() => void send(starter)}>
                {starter}
              </calcite-button>
            ))}
          </div>
        )}

        {turns.map((turn, index) => (
          <div key={index} className="turn">
            {turn.note && <p className="chat__note">{turn.note}</p>}
            <div className="bubble bubble--user">{turn.question}</div>
            {turn.steps.length > 0 && <Steps steps={turn.steps} />}
            {turn.cards.map((card) =>
              card.closed === undefined ? (
                <ApprovalCard key={card.id} card={card} />
              ) : (
                <calcite-notice
                  key={card.id}
                  open
                  icon
                  scale="s"
                  width="full"
                  kind={card.closed.startsWith("Saved") ? "success" : "info"}
                >
                  <div slot="message">{card.closed}</div>
                </calcite-notice>
              ),
            )}
            {turn.answer && (
              <div className="bubble bubble--assistant">
                {/* No images: a picture address could carry data out of the page. Links open in a new tab. */}
                <Markdown
                  remarkPlugins={[remarkGfm]}
                  disallowedElements={["img"]}
                  components={{
                    a: ({ href, children }) => (
                      <a href={href} target="_blank" rel="noopener noreferrer">
                        {children}
                      </a>
                    ),
                  }}
                >
                  {turn.answer}
                </Markdown>
              </div>
            )}
            {turn.error && (
              <calcite-notice open kind="danger" icon scale="s" width="full">
                <div slot="message">{turn.error}</div>
              </calcite-notice>
            )}
            {turn.busy && turn.cards.every((card) => card.closed !== undefined) && (
              <calcite-loader inline label="Working" text="Thinking" />
            )}
          </div>
        ))}
        {note && <p className="chat__note">{note}</p>}
        <div ref={bottom} />
      </div>

      <div slot="footer" className="entry">
        <p className="entry__scope">
          {mcp
            ? "MCP is on: the assistant reads the tree data and files proposals without asking. Saving a change always asks you first."
            : "MCP is off: the assistant has no tools and cannot read the tree data."}
        </p>
        <div className="entry__row">
          <calcite-text-area
            label="Your question"
            placeholder="Ask about the trees"
            rows={2}
            resize="none"
            value={text}
            disabled={busy}
            oncalciteTextAreaInput={(event) => setText(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.shiftKey) {
                event.preventDefault();
                void send(event.currentTarget.value); // the box itself, so the last key typed is never lost
              }
            }}
          />
          <calcite-button iconStart="send" loading={busy} disabled={busy || !text.trim()} onClick={() => void send(text)}>
            Ask
          </calcite-button>
        </div>
      </div>
    </calcite-panel>
  );
}
