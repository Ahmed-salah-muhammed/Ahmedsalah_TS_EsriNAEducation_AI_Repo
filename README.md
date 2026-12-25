# Tree Review Assistant

A chat beside a map for the Maadi street tree survey. An AI assistant answers questions about the live tree layer
in ArcGIS Online, finds records that look wrong and proposes corrections. It reaches the data only through an MCP
server, a small program that gives the model a fixed list of tools, and **nothing is saved until a person approves
it**.

Built for Part 4 (the AI bonus) of the GIS Support Analyst Technical Assessment, route B (MCP). The code was
written with the help of an AI assistant, which the brief allows for this part.

**Stack:** Python with the MCP SDK · React, Vite, Calcite and the ArcGIS Maps SDK for JavaScript · SQLite ·
Gemini or DeepSeek

## What it does

- **Answers from the live layer**, in English or Arabic, typed or spoken. The answer appears while it is
  written, with the assistant's steps, and **Stop** ends it at once.
- **Shows its work on the map.** It highlights the trees it talks about, draws charts, and colours, sizes or
  labels the trees, in the colours you name.
- **Finds records that look wrong** with fixed rules, such as a diameter out of range, a hazard with nothing
  written, or a duplicate ID.
- **Proposes, never edits.** Each correction is a card that you approve or decline.
- **Keeps you moving.** The question box offers a next question, which Tab takes, and the up arrow brings back
  your last one. Every table in the chat downloads as an Excel file.
- **Also** works on your own web map, on a narrow screen (the chat then sits under the map), and from
  Claude Desktop.

Try: "Which records look wrong, and why?" or "Colour the map by condition: good green, poor red".

## How it works

```mermaid
flowchart LR
  P[Page<br>chat and map] <-->|questions, cards, trees| W[Web server<br>agent loop, log]
  W <--> G[Gemini or DeepSeek]
  W <-->|MCP| S[MCP server<br>six tools, no edit code]
  S -->|query only| V[(Read view<br>editing off)]
  W -->|query only| V
  S -->|proposals| Q[(Queue and log<br>local SQLite)]
  W -->|after Approve: one field| E[(Review view<br>updates only)]
```

- **Page**, in your browser: the chat, the approval cards and the map. It never gets the ArcGIS sign-in.
- **Web server**, `python -m tree_mcp web`: signs in to ArcGIS, runs the conversation with the model, and saves
  an edit after you approve it.
- **MCP server**, started by the web server: six tools that read the layer and add proposals to a local queue.
  It has no code that edits.

## A person in charge of every edit

Part 4 of the brief asks for the three statements below.

### What the agent can read and write

| | Allowed | Not allowed |
|---|---|---|
| **Read** | The nine mapped fields, the object ID and the point of each tree. The proposal queue: what was proposed, its status and the value that was saved. | Any other field, such as who created a record. Photos. The reviewer's name in the queue. |
| **Write** | Proposals and log lines in a local file. | Anything in ArcGIS. |

### How it is stopped from editing without review

1. **No edit tool.** The model's tools read, propose, ask a person, or change what the page shows.
2. **No edit code within reach.** The MCP server asks ArcGIS only for the layer's description and `query`. It
   never loads `editor.py`, the only code that sends an edit.
3. **A person decides.** Each proposal comes to the reviewer as a card, built from the stored proposal, with two
   answers: **Approve** or **Decline**. The model cannot answer it. After Approve, the server saves the proposed
   value to one field of one record. For diameter, species, condition and hazard, the card reminds the reviewer
   that the assistant has not seen the tree.
4. **The read view is checked** on every read: the programs stop if it accepts edits.
5. **Every save is checked.** The live record is read again before the save, and nothing is saved if the field
   changed since the proposal. It is read once more after, and the log says `ok` only when the new value is
   there.
6. **The sign-in stays in the server.** It is never sent to the page or to the model. The page's requests for
   your own web map pass through the server, as reads only.

Turning editing off on a view is not enough by itself: Esri's help says that the layer owner and administrators
can still edit. That is why locks 1 to 3 exist.

### The log of every action

Every question, tool call, card, decision and edit is a line in the log, with its time and who did it: the
reviewer's name, or `agent` for the model. Failed and refused calls are lines too. Lines can only be added, and
each one holds the hash of the line before it, so a changed line is found. `python -m tree_mcp log` prints the
newest lines, checks the chain and writes a full copy as CSV.

## Tools

| Tool | What it does |
|---|---|
| `describe_access` | States what the agent can and cannot do |
| `query_trees` | Finds records by ID, district, species, condition, hazard, date or diameter |
| `summarize_trees` | Counts per group, with the share and the tree IDs behind each count |
| `find_suspect_records` | Runs the fixed rules and explains each finding |
| `propose_correction` | Adds one correction to the review queue |
| `list_proposals` | Shows what is waiting and what was decided |

In the page, a new proposal goes to the reviewer at once, as a card. The web server adds four requests of its
own: `show_on_map`, `show_chart` and `style_map` change only what the page shows, and `apply_correction` shows
the card of a proposal that is still waiting. Anything else is refused and logged.

## Run it

You need Python 3.11 or newer, Node 20.19 or newer to build the page once, a Gemini API key, and the tree layer
in ArcGIS Online.

1. **Install.**

   ```
   python -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements.txt
   cd web
   npm install
   npm run build
   cd ..
   ```

   On macOS and Linux the second line is `source .venv/bin/activate`.
2. **The layers.** Create two hosted feature layer views of the tree layer: a read view with editing off, and a
   review view that allows attribute updates only. Copy `config.example.toml` to `config.toml` and put in the
   two addresses and your field names.
3. **The keys.** Copy `.env.example` to `.env` and fill in `GEMINI_API_KEY`, `ARCGIS_CLIENT_ID` and
   `ARCGIS_CLIENT_SECRET`.
4. **Start.** Run `python -m tree_mcp web` and open `http://127.0.0.1:8787`.

Git ignores `.env`, `config.toml` and `data/`, which holds the log. A zip or a copy of the folder does not:
delete `.env` and `data/` before you send the folder to anyone.

### Signing in to ArcGIS

- **As the app.** In ArcGIS Online, create an OAuth 2.0 credentials item (New item > Developer credentials) of
  the type "Private application with selected privileges and access". Give it access to the two views only, and
  the privilege Features > Edit, not "Edit with full control". Copy its client ID and secret into `.env`. Your
  role must be allowed to assign privileges to OAuth 2.0 applications.
- **As yourself.** Leave the two `ARCGIS_` lines empty. The server asks for your ArcGIS username and password
  in the terminal. The password is used for one request and kept nowhere.

The sign-in lasts 8 hours. The app edits by the review view's own editing options: if that view lets editors
edit only the features they added themselves, ArcGIS refuses the app's saves. Allow all features there, under
"What features can editors edit", or sign in as yourself.

### Settings

Both example files explain every line. Two worth knowing:

- **Your own web map.** Put its item ID in `webmap` under `[map]` in `config.toml`. The page shows it in place of
  the built-in map, read through the server. With the app's credentials, give the credentials item access to it.
- **The model.** The app asks `gemini-3.5-flash-lite`, and `gemini-4-hydrogen` when that one is busy.
  `GEMINI_MODEL` and `GEMINI_FALLBACK_MODEL` in `.env` name other models, and with `DEEPSEEK_API_KEY` the app
  asks DeepSeek instead.

## From Claude Desktop

`python -m tree_mcp desktop` is the same MCP server for a desktop AI client, with one more tool. Add it in
Claude Desktop under Settings > Developer > Edit Config, then restart Claude Desktop:

```json
{
  "mcpServers": {
    "tree-review": {
      "command": "C:\\path\\to\\this\\folder\\.venv\\Scripts\\python.exe",
      "args": ["-m", "tree_mcp", "desktop"],
      "env": { "PYTHONPATH": "C:\\path\\to\\this\\folder" }
    }
  }
}
```

No key goes in that file. The server signs in by itself, as the app, with the two `ARCGIS_` lines of `.env`.

The extra tool, `apply_correction`, takes a proposal number and nothing else, so the model cannot pass in a yes
or a value. The server opens a window of its own on your screen, built from the stored proposal:
**Save**, **Don't save**, or close it to leave the proposal waiting. The question comes from the server and not
from the chat, so nothing in the conversation can answer it, and "always allow" in the client cannot switch it
off. The same checks run around the save.

## What leaves your computer

- Your questions and the tool answers go to the model's maker: Google, DeepSeek, or Anthropic from Claude
  Desktop. They hold tree records and the proposal queue without the reviewer's name, and never the
  ArcGIS sign-in or the keys. On the free tier of the Gemini API, Google's terms let it use the content to
  improve its products, so read your provider's terms before you use real data.
- The microphone uses the browser's speech recognition, and some browsers send the sound to their maker's
  service. The basemaps come from ArcGIS Online, without a sign-in.

## Tests

```
pip install -r requirements-dev.txt
python -m pytest
```

96 tests run against a mock of the ArcGIS REST API, so they never touch the real layers, the real keys or `.env`.

## Project layout

```
tree_mcp/
  server.py               MCP server: the six tools, no code that edits
  desktop.py, confirm.py  MCP server for Claude Desktop, and its confirmation window
  editor.py               The only code that edits the layer, with the checks around every save
  agent.py, brain.py      The agent loop, and the calls to Gemini or DeepSeek
  web.py, webmap.py       The web server behind the page, and the read-only door to your web map
  arcgis.py, trees.py     Sign-in, a layer class that can only read, and plain tree records
  checks.py, colours.py   The rules behind find_suspect_records, and the colours of the map
  store.py, config.py     The proposal queue and the log in one SQLite file, and the settings
web/src/                  The page: React, Calcite and the ArcGIS map components
tests/                    The tests, and the mock of the ArcGIS REST API
```

## Limits

- **Local, for one reviewer.** The queue and the log are a SQLite file, and one sign-in serves reading and
  saving. In production they would be a hosted table with its own permissions, and the MCP server would read
  with credentials that cannot edit.
- **Who approved.** With the app's credentials this is not checked: ArcGIS sees only the app, and the log
  holds the name written in `config.toml`.
- **Size.** Every question reads all the records, which suits 10 to 100 trees. For thousands, the layer should
  do the counting with `outStatistics`.
- **This computer is trusted.** The server listens only on this computer and answers its own page, not other
  websites. Another program on the same computer could still call it. With `key = true` under `[page]` in
  `config.toml`, the address ends in a key that is new at every start, and the server answers nothing without
  it.
- **Scope of the locks.** They cover what an AI client can do through these programs. A client that is also
  given a shell, or control of the screen, on the same computer is outside them.
- **Testing.** The tests use a mock of ArcGIS and stand-ins for the model's API. Try your own web map, and one
  save from Claude Desktop, before a demonstration.
- **Species limits.** Starting points for review, not biological maximums. Their sources are noted in
  `config.example.toml`.
