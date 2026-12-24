// Calls to the Python server. The page never talks to Gemini or to the MCP server itself.
//
// POST /api/chat answers with a stream of events, one per line, until "done":
//   thought         { text }                        a thought summary from the model
//   tool            { id, name, arguments }         the model asked for a tool
//   tool_result     { id, name, text, failed }      what the tool answered
//   map             { tree_ids }                    highlight these trees
//   approval        { id, needs_evidence, proposal } ask the reviewer: save this proposal?
//   approval_closed { id, message }                 the outcome of that question
//   text            { text }                        the model's answer (Markdown)
//   error           { message }
//   done

// The server prints an address that ends in #key. The page keeps that key for this browser tab and shows it
// on every request, so the server answers this page and nothing else on the computer.
// Only a plain key is taken. An ArcGIS sign-in can come back with its own text after #, and that is left alone.
const fromAddress = window.location.hash.slice(1);
if (/^[\w-]+$/.test(fromAddress)) {
  window.sessionStorage.setItem("tree-agent-key", fromAddress);
  window.history.replaceState(null, "", window.location.pathname + window.location.search);
}
const OURS = {
  "Content-Type": "application/json",
  "X-Tree-Agent": window.sessionStorage.getItem("tree-agent-key") ?? "",
};

async function failure(response) {
  const answer = await response.json().catch(() => ({}));
  return new Error(answer.error ?? `The server answered ${response.status}.`);
}

async function post(path, body) {
  const response = await fetch(path, { method: "POST", headers: OURS, body: JSON.stringify(body) });
  if (!response.ok) throw await failure(response);
  return response.json();
}

/** What the page needs to start: the model, MCP, the reviewer's name, the review layer and the sign-in to draw it. */
export async function getStatus() {
  const response = await fetch("/api/status", { headers: OURS });
  if (!response.ok) throw await failure(response);
  return response.json();
}

/** Ask one question: { chat, message, mcp }. Calls onEvent for every event until the answer is complete. */
export async function ask(question, onEvent) {
  const response = await fetch("/api/chat", { method: "POST", headers: OURS, body: JSON.stringify(question) });
  if (!response.ok || !response.body) throw await failure(response);
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let waiting = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    waiting += value;
    for (let end = waiting.indexOf("\n\n"); end >= 0; end = waiting.indexOf("\n\n")) {
      const line = waiting.slice(0, end);
      waiting = waiting.slice(end + 2);
      if (line.startsWith("data: ")) onEvent(JSON.parse(line.slice(6)));
    }
  }
}

/**
 * The reviewer's answer to an approval card: { accept, value, evidence }.
 * On Approve the server saves the one field and checks it. The answer says what happened.
 */
export function decide(id, answer) {
  return post(`/api/approvals/${encodeURIComponent(id)}/decision`, answer);
}
