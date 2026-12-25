// What the model did for one question: its thought summaries and its tool calls, as one block that folds.
// While the answer is being written the block is open, and its first line says what is happening now and for
// how long. When the answer is complete the block folds to that one line. A click opens or folds it at any time.
import { useEffect, useState } from "react";
import Output from "./Output";

// A tool call, in words for the first line.
const DOING = {
  describe_access: "Checking what it may read and write",
  query_trees: "Reading tree records",
  summarize_trees: "Counting trees",
  find_suspect_records: "Checking the records against the rules",
  propose_correction: "Writing a proposal",
  list_proposals: "Reading the proposals",
  apply_correction: "Waiting for your decision",
  show_on_map: "Showing the trees on the map",
  show_chart: "Drawing a chart",
  style_map: "Styling the map",
};

/** What one event from the server says the model is doing now. undefined when the event does not change it. */
export function doing(event) {
  switch (event.type) {
    case "thought":
    case "tool_result":
    case "approval_closed":
    case "again":
      return "Thinking";
    case "tool":
      return DOING[event.name] ?? `Running ${event.name}`;
    case "approval": // a card is in front of the reviewer, whichever tool led to it
      return "Waiting for your decision";
    case "text":
      return "Writing the answer";
    case "wait": // a model is busy, and another try follows: the server's own sentence
      return event.text;
  }
}

/** Seconds since a moment, counted while it is on screen. */
function Clock({ since }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const tick = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(tick);
  }, []);
  return <span>{Math.max(0, Math.round((now - since) / 1000))} s</span>;
}

/**
 * A thought summary, kept short: two lines, and a click shows all of it.
 * live: it is still being written, so its newest words are the ones shown.
 */
function Thought({ text, live }) {
  const [open, setOpen] = useState(false);
  const newest = text.length > 180 ? `… ${text.slice(-180).replace(/^\S*\s/, "")}` : text;
  return (
    <li className="flex items-start gap-2">
      <calcite-icon icon="lightbulb" scale="s" className="mt-0.5 flex-none text-ink-3" />
      <span
        dir="auto"
        className={`cursor-pointer break-words text-ink-2 italic ${open ? "" : "line-clamp-2"}`}
        title={open ? "Click to shorten" : "Click to read all of it"}
        onClick={() => setOpen(!open)}
      >
        {live && !open ? newest : text}
      </span>
    </li>
  );
}

/** What the model sent with a tool call, as short "name: value" tags. */
function Sent({ values }) {
  return Object.entries(values ?? {}).map(([name, value]) => {
    const said = Array.isArray(value) ? value.join(", ") : typeof value === "object" ? JSON.stringify(value) : String(value);
    return (
      <span key={name} className="rounded-sm border border-line bg-paper-2 px-1.5 text-[11px] leading-5 text-ink-2" title={said}>
        {name.replaceAll("_", " ")}: {said.length > 60 ? `${said.slice(0, 60)}…` : said}
      </span>
    );
  });
}

/** One tool call: its name, what was sent, and the answer behind a click. busy: the answer is still being written. */
function Tool({ step, busy }) {
  return (
    <li className="flex items-start gap-2">
      <calcite-icon icon="wrench" scale="s" className="mt-0.5 flex-none text-ink-3" />
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-1.5">
          <code className="font-mono text-ink">{step.name}</code>
          <Sent values={step.arguments} />
          {step.result === undefined &&
            (busy ? <calcite-loader inline label="Running" /> : <span className="text-ink-3">no answer</span>)}
        </div>
        {step.result !== undefined && (
          <details className="mt-1">
            <summary className={`cursor-pointer select-none ${step.failed ? "text-danger" : "text-ink-3"}`}>
              {step.failed ? "Refused or failed" : "Result"}
            </summary>
            <div className="mt-1 max-h-72 overflow-auto rounded-sm border border-line bg-paper-2 p-2">
              <Output text={step.result} />
            </div>
          </details>
        )}
      </div>
    </li>
  );
}

/**
 * steps: the thoughts and tool calls, in order. now: what is happening, in a few words.
 * busy: the answer is still being written. started, ended: the two moments, in milliseconds.
 * stopped: the reviewer pressed Stop.
 */
export default function Reasoning({ steps, now, busy, started, ended, stopped }) {
  const [chosen, setChosen] = useState(null); // the reviewer's own choice, once they click: open or folded
  const open = steps.length > 0 && (chosen ?? busy);
  const tools = steps.filter((step) => step.kind === "tool").length;
  const seconds = Math.max(0, Math.round(((ended ?? started) - started) / 1000));
  const summary = `${stopped ? "Stopped after" : "Worked for"} ${seconds} s${tools ? ` · ${tools} tool call${tools === 1 ? "" : "s"}` : ""}`;
  return (
    <div className="reasoning rounded-sm border border-line bg-paper text-xs leading-5">
      <button
        type="button"
        className="flex w-full cursor-pointer items-center gap-2 border-0 bg-transparent px-3 py-2 text-left font-[inherit] text-[13px] text-ink-2"
        aria-expanded={open}
        disabled={steps.length === 0}
        onClick={() => setChosen(!open)}
      >
        {busy ? (
          <calcite-loader inline label="Working" />
        ) : (
          <calcite-icon icon={stopped ? "circle-stop" : "check-circle"} scale="s" className="text-ink-3" />
        )}
        <span className="reasoning__now min-w-0 flex-1">
          {busy ? (
            <>
              {now ?? "Thinking"} · <Clock since={started} />
            </>
          ) : (
            summary
          )}
        </span>
        {steps.length > 0 && <calcite-icon icon={open ? "chevron-up" : "chevron-down"} scale="s" className="text-ink-3" />}
      </button>
      {open && (
        <ol className="m-0 flex list-none flex-col gap-2 border-t border-line px-3 py-2">
          {steps.map((step, index) =>
            step.kind === "thought" ? (
              <Thought key={index} text={step.text} live={busy && index === steps.length - 1} />
            ) : (
              <Tool key={index} step={step} busy={busy} />
            ),
          )}
        </ol>
      )}
    </div>
  );
}
