# Tree Review Assistant

A chat beside a map for the Maadi street tree survey. An AI assistant answers questions about the live tree layer
in ArcGIS Online and proposes corrections. It reaches the data only through an MCP server, and **nothing is saved
until a person approves it**.

Part 4 (the AI bonus) of the GIS Support Analyst Technical Assessment, both routes: the assistant finds records
that look wrong and proposes corrections for a reviewer to accept or reject (route A), and it works through an MCP
server that other AI clients, such as Claude Desktop, can use too (route B). The code was written with the help of
an AI assistant, which the brief allows for this part.

![The chat beside the map: the trees are coloured by condition and labelled, as the request asks](docs/demo.gif)

*One request, from the question to the styled map. It took 18 seconds; the GIF shows it in 10.*

![The page: the map coloured by condition, the chat, and a correction waiting for the reviewer](docs/app.jpg)

## Architecture

![Where the assistant sits in the survey workflow](docs/workflow.png)

![The page, the web server, the model, the MCP server and the two layer views](docs/architecture.png)

- **Reads:** the tree records, through six MCP tools and a view with editing off.
- **Writes:** proposals and log lines in a local file. Nothing in ArcGIS.
- **Edits:** only the web server, one field of one record, after the reviewer approves the card.
- **Logs:** every question, tool call, decision and edit. `python -m tree_mcp log` prints the log and checks it.

**Stack:** Python with the MCP SDK · React, Vite, Calcite and the ArcGIS Maps SDK for JavaScript · SQLite · Gemini

## Run

Copy `config.example.toml` to `config.toml` (your two layer views) and `.env.example` to `.env` (the keys). Both
files explain every line.

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
cd web
npm install
npm run build
cd ..
python -m tree_mcp web
```

Open `http://127.0.0.1:8787`. For Claude Desktop, `python -m tree_mcp desktop` is the same MCP server with one more
tool, which asks you in a window of its own before it saves.

Tests: `pip install -r requirements-dev.txt`, then `python -m pytest` (96 tests, against a mock of ArcGIS).
