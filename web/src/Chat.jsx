// The chat panel: questions, what the assistant did for each, approval cards and answers.
//
// One turn is one question and everything that came back for it:
//   { question, note, steps, texts, error, cards, charts, legends, busy, now, started, ended, stopped }
// A step is a thought ({ kind: "thought", part, text }) or a tool call ({ kind: "tool", id, name, arguments, result,
// failed }). texts holds the answer in the order the model wrote it: [{ part, text }]. Both grow while the model writes.
// now says in a few words what the model is doing. started and ended are moments in milliseconds.
// A card is an approval question ({ id, needsEvidence, proposal, closed }); "closed" holds the outcome once logged.
// A chart is what the server counted for show_chart: { id, title, group_by, counted, read_at, rows }.
// A legend is the colours the server gave the map for style_map: { id, color_by, colors }.
//
// The question box offers a question for the next turn when the model suggested one: Tab takes it. In an empty
// box the up arrow brings back the last question, and the arrows then walk through the ones asked from this tab.
import { useEffect, useRef, useState } from "react";
import Answer from "./Answer";
import ApprovalCard from "./ApprovalCard";
import Chart from "./Chart";
import Legend from "./Legend";
import McpInfo from "./McpInfo";
import Reasoning, { doing } from "./Reasoning";
import { ask } from "./api";

const STARTERS = [
  "What can you read and write here?",
  "Which districts have the most poor trees? Cite the tree IDs.",
  "Find records that look wrong.",
];

// Speech to text is the browser's own. Chrome and Edge have it.
const Recognition = window.SpeechRecognition ?? window.webkitSpeechRecognition;
const KEPT = 50; // the questions the up arrow can bring back
// A phone or a tablet has no Tab key: there the button that takes the suggested question says what a tap does.
const TOUCH = window.matchMedia("(hover: none) and (pointer: coarse)").matches;
const QUESTIONS = "tree-agent-questions"; // where this tab keeps them, so a reload does not lose them
const QUIET = 3000; // the microphone goes off after this many milliseconds without a word
const START = 8000; // and it waits this long for the first word
const SPOKEN = { "en-US": "EN", "ar-EG": "ع" };

function message(problem) {
  return problem instanceof Error ? problem.message : String(problem);
}

/** Add a piece to the last entry of a list when it belongs to the same part of the answer, or start a new entry. */
function grow(list, part, text, fresh) {
  const last = list.at(-1);
  if (part !== undefined && last?.part === part && last.kind === fresh.kind) {
    return [...list.slice(0, -1), { ...last, text: last.text + text }];
  }
  return [...list, { ...fresh, part, text }];
}

/** The questions asked from this tab, oldest first. */
function remembered() {
  try {
    const kept = JSON.parse(window.sessionStorage.getItem(QUESTIONS) ?? "[]");
    return Array.isArray(kept) ? kept.filter((one) => typeof one === "string" && one).slice(-KEPT) : [];
  } catch {
    return []; // not a list this page wrote
  }
}

/** Where the caret is in the question box: on its first line, on its last line. */
function caret(event, value) {
  const area = event.nativeEvent.composedPath?.()[0]; // the text area inside the Calcite component
  if (!(area instanceof HTMLTextAreaElement)) return { first: true, last: true };
  return {
    first: !value.slice(0, area.selectionStart).includes("\n"),
    last: !value.slice(area.selectionEnd).includes("\n"),
  };
}

export default function Chat({ status, onShow, onStyle, onSaved }) {
  const [turns, setTurns] = useState([]);
  const [text, setText] = useState("");
  const [mcp, setMcp] = useState(status.mcp.connected);
  const [note, setNote] = useState(""); // shown above the next question
  const [about, setAbout] = useState(false); // the window about MCP is open: the architecture and the tools
  const [spoken, setSpoken] = useState(() => window.sessionStorage.getItem("tree-agent-speech") ?? "en-US");
  const [listening, setListening] = useState(false);
  const [next, setNext] = useState(""); // the question the assistant suggests for the next turn
  const chat = useRef(crypto.randomUUID());
  const bottom = useRef(null);
  const box = useRef(null); // the question box
  // A question was sent and its answer is not complete. Unlike "busy" below, this is known at once.
  const answering = useRef(false);
  const stopper = useRef(null); // stops the answer that is being written
  const ear = useRef(null); // the speech recognition that is listening
  const past = useRef(null); // the questions asked from this tab, oldest first
  past.current ??= remembered();
  const at = useRef(null); // while the arrows walk through them: which one is in the box
  const wasBusy = useRef(false);
  const busy = turns.at(-1)?.busy ?? false;
  const side = /^\s*[\u0590-\u08FF]/.test(text || next) ? "rtl" : "ltr"; // Arabic and Hebrew start on the right

  // Keep the newest message in view. Calcite components get their height a moment after they appear,
  // so scroll once now and once more shortly after.
  useEffect(() => {
    const down = () => void bottom.current?.scrollIntoView({ block: "end" });
    down();
    const later = window.setTimeout(down, 300);
    return () => window.clearTimeout(later);
  }, [turns]);

  // When an answer is complete the question box takes the keyboard again, unless something else has it:
  // Tab then takes the suggested question and the up arrow brings back the last one, without a click first.
  useEffect(() => {
    const free = !document.activeElement || document.activeElement === document.body;
    const back = wasBusy.current && !busy && free;
    wasBusy.current = busy;
    if (!back) return undefined;
    const soon = focusBox();
    return () => window.clearTimeout(soon);
  }, [busy]);

  /** Give the question box the keyboard, a moment from now: by then it is enabled and drawn again. */
  function focusBox() {
    return window.setTimeout(() => void box.current?.setFocus(), 60);
  }

  /**
   * One conversation has one setting. Changing the switch starts a new conversation, so with MCP off
   * the model really has nothing from the layer: not the tools, and not the earlier answers.
   */
  function switchMcp(on) {
    setMcp(on);
    setNext(""); // a suggestion belonged to the conversation that ends here
    chat.current = crypto.randomUUID();
    setNote(`MCP switched ${on ? "on" : "off"}. A new conversation starts here: the assistant no longer has the earlier answers.`);
  }

  /** Change the turn that is being answered. */
  function change(edit) {
    setTurns((all) => all.map((turn, index) => (index === all.length - 1 ? edit(turn) : turn)));
  }

  /** The answer is complete, stopped or failed: the turn rests, and its clock stops. */
  function rest() {
    answering.current = false;
    change((t) => ({ ...t, busy: false, ended: t.ended ?? Date.now() }));
  }

  /** One event from the server's stream. The list of event types is in api.js. */
  function onEvent(event) {
    const now = doing(event);
    if (now) change((t) => ({ ...t, now }));
    switch (event.type) {
      case "thought":
        return change((t) => ({ ...t, steps: grow(t.steps, event.part, event.text, { kind: "thought" }) }));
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
      case "chart":
        return change((t) => ({ ...t, charts: [...t.charts, event] }));
      case "style": {
        const next = {}; // what the event leaves out stays as it is
        if (event.color_by !== undefined) {
          next.colorBy = event.color_by;
          next.colours = event.colors ?? null; // the colour of each value, as the server decided it
        }
        if (event.size_by_diameter !== undefined) next.sizeByDiameter = event.size_by_diameter;
        if (event.label_by !== undefined) next.labelBy = event.label_by;
        onStyle(next);
        // The same list goes into the chat, so the reviewer sees which colour stands for which value.
        if (event.colors) change((t) => ({ ...t, legends: [...t.legends, event] }));
        return;
      }
      case "approval":
        setAbout(false); // a card is waiting: it must be seen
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
        return change((t) => ({ ...t, texts: grow(t.texts, event.part, event.text, {}) }));
      case "again": // the stream broke off: this part is sent once more, whole
        return change((t) => ({
          ...t,
          steps: t.steps.filter((step) => !(step.kind === "thought" && step.part === event.part)),
          texts: t.texts.filter((piece) => piece.part !== event.part),
        }));
      case "suggestion": // a question for the next turn: the question box offers it
        return setNext(event.text);
      case "error":
        return change((t) => ({ ...t, error: event.message }));
      case "done":
        return rest();
    }
  }

  async function send(question) {
    const asked = question.trim();
    if (!asked || answering.current) return;
    answering.current = true;
    setText("");
    // The box itself is emptied too. Its own notice of the last key can arrive after Enter, and without this
    // the sent question would stay in the box and run into the next one.
    if (box.current) box.current.value = "";
    setNote("");
    setNext(""); // the suggestion was for this turn
    // The up arrow brings this question back. The same question twice in a row is kept once.
    if (past.current.at(-1) !== asked) past.current = [...past.current, asked].slice(-KEPT);
    at.current = null;
    try {
      window.sessionStorage.setItem(QUESTIONS, JSON.stringify(past.current));
    } catch {
      // no room, or no storage: the questions stay in this page's memory
    }
    const stop = new AbortController();
    stopper.current = stop;
    ear.current?.abort(); // the microphone goes off, and what it has not written yet is dropped
    setTurns((all) => [
      ...all,
      { question: asked, note, steps: [], texts: [], cards: [], charts: [], legends: [], busy: true, started: Date.now() },
    ]);
    try {
      await ask({ chat: chat.current, message: asked, mcp }, onEvent, stop.signal);
    } catch (problem) {
      if (stop.signal.aborted) {
        // The server closes a card nobody answered. A decision that was already sent reports its own outcome.
        const unanswered = "Stopped. Nothing was changed, and the proposal is still waiting.";
        change((t) => ({
          ...t,
          stopped: true,
          cards: t.cards.map((card) => (card.closed === undefined ? { ...card, closed: unanswered } : card)),
        }));
        onSaved(); // the map reads the trees again, in case a save went through just before
      } else {
        change((t) => ({ ...t, error: message(problem) }));
      }
    } finally {
      rest();
    }
  }

  /** Put words in the question box. */
  function write(words) {
    setText(words);
    if (box.current) box.current.value = words; // the box itself too, so the next key finds them there
  }

  /**
   * Keys in the question box. Enter sends. Tab takes the suggested question. In an empty box the up arrow brings
   * back the last question, and the arrows then walk through the earlier ones until the text is changed.
   */
  function onKey(event) {
    const value = event.currentTarget.value; // the box itself, so the last key typed is never lost
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void send(value);
      return;
    }
    if (event.nativeEvent.isComposing || event.shiftKey || event.altKey || event.ctrlKey || event.metaKey) return;
    if (event.key === "Tab" && next && !value) {
      event.preventDefault();
      write(next);
      return;
    }
    if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
    const walking = at.current !== null && value === past.current[at.current]; // an earlier question, unchanged
    const { first, last } = caret(event, value);
    if (event.key === "ArrowUp" && (walking || !value) && first) {
      const to = walking ? at.current - 1 : past.current.length - 1;
      if (to < 0) return; // nothing earlier
      event.preventDefault();
      at.current = to;
      write(past.current[to]);
    } else if (event.key === "ArrowDown" && walking && last) {
      event.preventDefault();
      at.current = at.current + 1 < past.current.length ? at.current + 1 : null;
      write(at.current === null ? "" : past.current[at.current]);
    }
  }

  /** The outcome of a card, in the server's own words. It wins over what the page assumed when Stop was pressed. */
  function decided(id, words) {
    setTurns((all) =>
      all.map((turn) => ({
        ...turn,
        cards: turn.cards.map((card) => (card.id === id ? { ...card, closed: words } : card)),
      })),
    );
  }

  /**
   * Start or stop the microphone. What is heard goes into the question box, after what is already there.
   * A pause does not end it: it goes on listening, and goes off by itself after three seconds without a word.
   */
  function listen() {
    if (listening) return ear.current?.stop();
    const heard = new Recognition();
    const typed = text.trim();
    let silence = 0; // the timer that turns the microphone off
    const wait = (time) => {
      window.clearTimeout(silence);
      silence = window.setTimeout(() => heard.stop(), time);
    };
    heard.lang = spoken;
    heard.interimResults = true;
    heard.continuous = true; // left to itself the browser stops at the first pause
    heard.onresult = (event) => {
      if (answering.current) return; // heard after the question was sent: too late for the box
      wait(QUIET);
      const said = [...event.results].map((result) => result[0].transcript).join("");
      setText(typed ? `${typed} ${said}` : said);
    };
    heard.onerror = (event) => {
      if (event.error === "not-allowed") setNote("The browser did not allow the microphone.");
    };
    heard.onend = () => {
      window.clearTimeout(silence);
      setListening(false);
    };
    ear.current = heard;
    setListening(true);
    heard.start();
    wait(START);
  }

  function speakIn(language) {
    window.sessionStorage.setItem("tree-agent-speech", language);
    setSpoken(language);
  }

  return (
    <calcite-panel heading="Review assistant" description="Reads and proposes. You approve every change.">
      <div slot="header-actions-end" className="mcp-switch">
        <calcite-action
          icon="information"
          scale="s"
          text="About MCP: the architecture and the tools"
          title="About MCP: the architecture and the tools"
          onClick={() => setAbout(true)}
        />
        <calcite-label layout="inline" scale="s">
          MCP
          <calcite-switch
            label="Use the MCP tools"
            checked={mcp}
            disabled={!status.mcp.connected || busy}
            oncalciteSwitchChange={(event) => switchMcp(event.target.checked)}
          />
        </calcite-label>
      </div>

      <calcite-dialog
        open={about}
        modal
        widthScale="m"
        heading="MCP"
        description="How the parts fit together, and the tools the model has"
        oncalciteDialogClose={() => setAbout(false)}
      >
        {about && <McpInfo status={status} on={mcp} />}
      </calcite-dialog>

      <div className="chat">
        {!status.has_key && (
          <calcite-notice open kind="warning" icon scale="s" width="full">
            <div slot="message">The .env file has no GEMINI_API_KEY and no DEEPSEEK_API_KEY.</div>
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
            <div className="bubble bubble--user" dir="auto">
              {turn.question}
            </div>
            {(turn.busy || turn.steps.length > 0) && (
              <Reasoning
                steps={turn.steps}
                now={turn.now}
                busy={turn.busy}
                started={turn.started}
                ended={turn.ended}
                stopped={turn.stopped}
              />
            )}
            {turn.charts.map((chart) => (
              <Chart key={chart.id} chart={chart} />
            ))}
            {turn.legends.map((legend) => (
              <Legend key={legend.id} legend={legend} />
            ))}
            {turn.cards.map((card) =>
              card.closed === undefined ? (
                <ApprovalCard key={card.id} card={card} onDecided={(words) => decided(card.id, words)} />
              ) : (
                <calcite-notice
                  key={card.id}
                  open
                  icon
                  scale="s"
                  width="full"
                  kind={card.closed.startsWith("Saved") ? "success" : card.closed.startsWith("Not saved") ? "warning" : "info"}
                >
                  <div slot="message">{card.closed}</div>
                </calcite-notice>
              ),
            )}
            {turn.texts.length > 0 && <Answer text={turn.texts.map((piece) => piece.text).join("\n\n")} />}
            {turn.error && (
              <calcite-notice open kind="danger" icon scale="s" width="full">
                <div slot="message">{turn.error}</div>
              </calcite-notice>
            )}
            {turn.stopped && <p className="chat__note">Stopped.</p>}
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
          <div className="entry__box" dir={side}>
            <calcite-text-area
              label="Your question"
              placeholder={next || "Ask about the trees"}
              rows={2}
              resize="none"
              ref={box}
              dir={side}
              value={text}
              disabled={busy}
              oncalciteTextAreaInput={(event) => {
                if (!answering.current) setText(event.target.value); // a notice that arrives after Enter is too late
              }}
              onKeyDown={onKey}
            />
            {next && !text && !busy && (
              <button
                type="button"
                className="entry__take"
                aria-label={TOUCH ? "Use the suggested question" : "Tab: use the suggested question"}
                title={TOUCH ? "Use the suggested question" : "Tab takes the suggested question"}
                onMouseDown={(event) => event.preventDefault()} // the keyboard stays where it is
                onClick={() => {
                  write(next);
                  focusBox();
                }}
              >
                {TOUCH ? "Use" : "Tab"}
              </button>
            )}
          </div>
          {Recognition && (
            <div className="entry__speech">
              <calcite-button
                appearance={listening ? "solid" : "outline"}
                kind={listening ? "danger" : "neutral"}
                iconStart="microphone"
                label={listening ? "Stop listening" : "Speak your question"}
                disabled={busy}
                onClick={listen}
              />
              <calcite-button
                appearance="transparent"
                kind="neutral"
                scale="s"
                label="The language you speak"
                disabled={busy || listening}
                onClick={() => speakIn(spoken === "en-US" ? "ar-EG" : "en-US")}
              >
                {SPOKEN[spoken]}
              </calcite-button>
            </div>
          )}
          {busy ? (
            <calcite-button kind="neutral" appearance="outline" iconStart="circle-stop" onClick={() => stopper.current?.abort()}>
              Stop
            </calcite-button>
          ) : (
            <calcite-button
              iconStart="send"
              disabled={!text.trim()}
              onClick={() => void send(box.current?.value ?? text)}
            >
              Ask
            </calcite-button>
          )}
        </div>
      </div>
    </calcite-panel>
  );
}
