// Calls to the Python server. The page never talks to Gemini, to the MCP server or to the tree layer itself.
// With a web map of the reviewer's own, the map component reads its private layers through the server too.
//
// POST /api/chat answers with a stream of events, one per line, until "done":
//   thought         { part, text }                  a piece of a thought summary, as the model writes it
//   tool            { id, name, arguments }         the model asked for a tool
//   tool_result     { id, name, text, failed }      what the tool answered
//   map             { tree_ids }                    highlight these trees
//   chart           { id, title, group_by, counted, read_at, rows }   draw these counts as bars
//   style           { id, color_by, colors, size_by_diameter, label_by }  draw the map's trees this way: only
//                   what changes. colors comes with a field in color_by: [{ value, color, name, trees, asked }]
//   approval        { id, check_first, proposal }   ask the reviewer: save this proposal, yes or no?
//   approval_closed { id, message }                 the outcome of that question
//   text            { part, text }                  a piece of the model's answer (Markdown)
//   again           { part }                        forget what this part showed: it comes once more
//   wait            { part, text }                  a model is busy and another try follows: said in a sentence
//   suggestion      { text }                        a question for the next turn: the question box offers it
//   error           { message }
//   done

// Every request carries a header of this page. A page of another site cannot send it, so the server answers
// this page and not the other sites that are open in the browser.
// With the page key switched on in the config, the server prints an address that ends in #key. The page keeps
// that key for this browser tab and shows it in the header: the server then answers nothing else on the
// computer. Only a plain key is taken: letters, digits, - and _.
const fromAddress = window.location.hash.slice(1);
if (/^[\w-]+$/.test(fromAddress)) {
  window.sessionStorage.setItem("tree-agent-key", fromAddress);
  window.history.replaceState(null, "", window.location.pathname + window.location.search);
}
const OURS = {
  "Content-Type": "application/json",
  "X-Tree-Agent": window.sessionStorage.getItem("tree-agent-key") ?? "page",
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

async function get(path) {
  const response = await fetch(path, { headers: OURS });
  if (!response.ok) throw await failure(response);
  return response.json();
}

/** What the page needs to start: the candidate ID, the model, MCP and its tools, and the reviewer's name. */
export function getStatus() {
  return get("/api/status");
}

/** The trees for the map, as the server read them: the fields in the brief, lon, lat and object_id for each. */
export function getTrees() {
  return get("/api/trees");
}

/**
 * The reviewer's own web map, as the server read it: the description the map component builds the map from.
 * The map component then reads the web map's private layers at the "door" that the status names. It cannot
 * add a header, so there a key is part of the address: a key of the map's own, which opens nothing else.
 */
export function getWebMap() {
  return get("/api/webmap");
}

/**
 * Ask one question: { chat, message, mcp }. Calls onEvent for every event until the answer is complete.
 * stop: an AbortSignal. When it fires, the request ends and the server stops the answer.
 */
export async function ask(question, onEvent, stop) {
  const response = await fetch("/api/chat", {
    method: "POST",
    headers: OURS,
    body: JSON.stringify(question),
    signal: stop,
  });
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
 * The reviewer's answer to an approval card: { accept }, true for Approve and false for Decline.
 * On Approve the server saves the one field and checks it. The answer says what happened.
 */
export function decide(id, answer) {
  return post(`/api/approvals/${encodeURIComponent(id)}/decision`, answer);
}
