# Tree review assistant (MCP)

A web page with a chat beside a map, for the Maadi street tree survey. An AI assistant (Google Gemini) answers
questions about the live tree layer, finds records that look wrong and proposes corrections. It reads the data only
through an MCP server. Nothing is saved until the reviewer approves it on a card in the page.

Built for Part 4 of the GIS Support Analyst assessment, route B (MCP). The code was written with the help of an AI
assistant, which the brief allows for this part.

## How it works

```mermaid
flowchart LR
  P[Page: chat and map] <-->|questions, cards| W[Web server<br>agent loop, log]
  W <--> G[Gemini API]
  W <-->|MCP| S[MCP server<br>six tools]
  S -->|query only| V[(Read view<br>editing off)]
  S -->|proposals| Q[(Queue and log<br>local SQLite)]
  W -->|after Approve: one field| E[(Review view<br>updates only)]
```

Two Python programs run on your computer, and the page runs in your browser:

- **The web server** (`python -m tree_agent web`) reads the keys from the `.env` file and signs in to ArcGIS when it
  starts. It runs the conversation with Gemini, and saves an edit after you approve it.
- **The MCP server** offers the model six tools. The web server starts it by itself. It can read the layer and add
  proposals to a local queue, and it has no code that edits.
- **The page** shows the chat, the assistant's steps and the approval cards. The map draws the review view with the
  same sign-in.

| Request from the model | What happens |
|---|---|
| One of the six MCP tools | Runs directly. None of them changes the layer |
| `show_on_map` | The page highlights the trees. Nothing else |
| `apply_correction` | Stops. The page shows a card built from the stored proposal, and the reviewer approves or declines |
| Anything else | Refused and logged |

A switch on the page gives the model the MCP tools or takes them away. Changing it starts a new conversation, so with
MCP off the model has neither the tools nor the earlier answers.

## What the agent can read and write

| | Allowed | Not allowed |
|---|---|---|
| Read | The nine mapped fields, the object ID and the point of each tree. The proposal queue: what was proposed, its status and the value that was saved | Any other field, such as who created a record. Photos. The reviewer's name and note in the queue |
| Write | Proposals and log lines in a local file | Anything in ArcGIS |

## Tools

| Tool | What it does |
|---|---|
| `describe_access` | States what the agent can and cannot do |
| `query_trees` | Finds records by ID, district, species, condition, hazard, date or diameter |
| `summarize_trees` | Counts per group, with the share and the tree IDs behind each count |
| `find_suspect_records` | Runs fixed rules and explains each finding |
| `propose_correction` | Adds one correction to the review queue |
| `list_proposals` | Shows what is waiting and what was decided |

The rules look for: a diameter out of range or above the species review limit, a hazard with nothing written, hazard
details on a tree marked No, a dead tree with no hazard flag, missing or unknown choices, future or missing dates,
duplicate or malformed IDs, records with no point, and points outside the study area when `[study_area]` is set
in the config.

## How it is stopped from editing without review

1. **No tool.** The model's tools read, propose and ask. None of them edits the layer.
2. **No code where the model reaches.** The MCP server's ArcGIS client sends only the layer description and `query`,
   and it never loads `editor.py`, the only code that edits.
3. **A person presses Approve.** `apply_correction` only opens a card. The model cannot answer it: only the page opened
   with the address the server prints can. After Approve the server saves one field of one record, with the sign-in
   it made when it started.
4. **No open door.** On every read the programs check that the read view has editing turned off. If not, they stop.

Turning editing off on a view is not enough by itself: Esri's help says the layer owner and administrators can still
edit. That is why locks 1 to 3 exist.

Before the save, the server reads the live record again. If that field changed since the proposal, nothing is saved
and the proposal is closed. After the save it reads the record once more, and the log says `ok` only when the new
value is there. For diameter, species, condition and hazard, which the agent cannot judge from the record, the
reviewer must say how they checked. A card nobody answers closes after 10 minutes, and nothing is changed.

## The log

Every question, tool call, card, decision and edit is logged with its time and the reviewer's name, including failed
calls and calls to tools that do not exist. Lines can only be added, and each line holds the hash of the one before
it, so a changed line is found by `python -m tree_agent log`. The command also prints the newest hash. Note it
somewhere else: someone who rewrote the whole file could not make it match. A request without the page's key is
refused, and the first one of a run is logged.

## What goes to Google

The questions and the tool answers are sent to Google's Gemini API: tree records and the proposal queue, without the
reviewer's name or note, and never the ArcGIS sign-in or the keys in `.env`. Requests are sent with `store=False`, so they are not kept as
stored interactions. That setting does not change how Google may use the content: on the free tier, the Gemini API
terms let Google use it to improve its products, and human reviewers may read it. On the paid tier it is not used
that way. Read the terms for your key before you use real data.

## Run it

Needs Python 3.11 or newer. The page in `web/dist` is already built.

```
python -m venv .venv
.venv\Scripts\activate          (macOS and Linux: source .venv/bin/activate)
pip install -r requirements.txt
```

1. **The layers.** Create two hosted feature layer views of the tree layer: a read view with editing off, and a
   review view that allows attribute updates only. Neither has to be public. Copy `config.example.toml` to
   `config.toml` and put in the two addresses and the field names.
2. **The keys.** Copy `.env.example` to `.env` and fill it in. Git ignores `.env`, so the keys stay on your computer.
   Never put them in another file, and never commit `.env`.
   - `GEMINI_API_KEY`: from Google AI Studio.
   - `ARCGIS_CLIENT_ID` and `ARCGIS_CLIENT_SECRET`: from an OAuth credentials item in ArcGIS Online (next section).
3. **Start.** `python -m tree_agent web`. The server signs in, checks the read view and prints how many trees it
   holds. Open the address it prints. It looks like `http://127.0.0.1:8787/#...`, and the part after `#` is new at
   every start: without it the page is refused. The sign-in lasts 8 hours.

### The two ways to sign in to ArcGIS

**As the app, with a client ID and secret.** The app signs in as itself (OAuth 2.0 client credentials). No person
types a password, and the token can do only what the credentials item allows. To make the item, in ArcGIS Online:

1. Content > My content > New item > Developer credentials > OAuth 2.0 credentials.
2. Choose "Private application with selected privileges and access". Do not choose the type that gives all of the
   owner's privileges.
3. Item access: "Grant access to specific items", and tick only the read view and the review view.
4. Privileges: General privileges > Features > Edit. Not "Edit with full control", which ignores the view's
   update-only setting.
5. Leave the referrer URLs empty. Give the item a title that carries your candidate ID, and create it.
6. On the item page, under Credentials, copy the Client ID and the Client Secret into `.env`.

This needs a Creator user type and the role privilege "Assign privileges to OAuth 2.0 applications". Of the default
roles only Administrator has it. If steps 3 and 4 do not appear, ask an administrator for that privilege, or use
the second way.

The app's token carries no person. The name in the log is then the one under `[reviewer]` in `config.toml`.

**As yourself.** Leave the two `ARCGIS_` lines in `.env` empty. The server then asks for your ArcGIS username and
password in the terminal. The password is used for one request and kept nowhere, and the log holds the username
that ArcGIS confirmed. Esri's guide to editing features names this way, user authentication, for editing a feature
service that is not public with an ArcGIS Online account. So if ArcGIS refuses a save made with the app's
credentials, use this way.

### Settings

- **The model.** `GEMINI_MODEL` in `.env` picks another model (default `gemini-4-hydrogen`). `GEMINI_THINKING` sets
  the thinking level: `low`, `medium`, `high` or `xhigh`. If answers are slow, use `low`.
- **Changing the page.** It needs Node 20.19 or newer. Run `npm install` once in `web/`, then `npm run build` after
  each change.

## Tests

```
pip install -r requirements-dev.txt
python -m pytest
```

43 tests run against a mock of the ArcGIS REST API (`tests/mock_arcgis.py`), so they never touch the real layers,
the real keys or `.env`. They cover the tools through a real MCP client, the refusals, both ways to sign in, the
log, and the web server: a stand-in plays the model, and the test plays the reviewer.

## Files

| File | What it does |
|---|---|
| `tree_agent/__main__.py` | The commands: web (reads `.env`, signs in, then starts the page), log, server |
| `tree_agent/config.py` | Reads `config.toml`, or the file named in `TREE_AGENT_CONFIG` |
| `tree_agent/server.py` | The MCP server and its six tools |
| `tree_agent/arcgis.py` | Talks to ArcGIS: the two ways to sign in, and a layer class that can only read |
| `tree_agent/editor.py` | The only code that edits the layer. Called after Approve, never loaded by the MCP server |
| `tree_agent/trees.py` | Turns layer records into plain tree records, and checks a proposed value |
| `tree_agent/checks.py` | The fixed rules behind `find_suspect_records` |
| `tree_agent/store.py` | The proposal queue and the log, in one SQLite file |
| `tree_agent/brain.py` | Builds one request to Gemini and sorts the reply into thought summaries, text and tool calls |
| `tree_agent/agent.py` | The loop: each tool request goes to MCP, to the map or to a person. Also the decision and the save |
| `tree_agent/web.py` | Starts the MCP server, checks the page key, passes events to the page and takes the reviewer's answers |
| `web/src/App.jsx` | Loads the status, lays out the map and the chat |
| `web/src/Chat.jsx` | Sends a question and shows the steps, cards and answer. Holds the MCP switch |
| `web/src/ApprovalCard.jsx` | The card that asks the reviewer to approve or decline |
| `web/src/TreeMap.jsx` | Draws the review view and highlights the trees the assistant points at |
| `web/src/api.js` | The three calls to the server, the page key, and the list of events the server sends |
| `web/src/main.jsx` | Loads the styles and the Calcite and map components, then starts the page |
| `web/vite.config.js` | Build settings, and the dev server that passes `/api` on |
| `tests/mock_arcgis.py` | A mock of the ArcGIS REST API with test trees. Used by the tests only |
| `.env.example` | The names of the three keys. The real values go in `.env`, which git ignores |

## Limits, and what would change for production

- The queue and log are a local file. In production they would be a hosted table with its own permissions.
- Signing in as yourself uses a username and password in the terminal. In production it would be an OAuth sign-in
  page, which also supports multifactor sign-in.
- With the app's credentials, ArcGIS does not know which person approved a change. Only the local log does.
- One sign-in serves reading and saving. In production the MCP server would read with credentials of its own that
  cannot edit.
- The program reads every record on each question. That suits 10 to 100 trees. For thousands, the layer should do the
  counting with `outStatistics`.
- The species limits are starting points for review, not biological maximums. A local arborist should set them.

Species limits come from the World Agroforestry database (neem, *Ficus religiosa*), FAO Ecocrop (*Acacia nilotica*),
and NParks Singapore and the American University of Beirut plant database (date palm).
