// The window about MCP, opened by the information button beside the MCP switch: a simple picture of how
// the parts fit together, and the tools the model has, each in the words of the server that offers it.

// The four numbers in the picture.
const STEPS = [
  "You ask a question in the chat.",
  "The web server sends it to the model. The model answers, or asks for a tool.",
  "The MCP server runs the tool: it reads the trees, or adds a proposal to a local queue.",
  "To save a proposal, a card asks you. Only after Approve, the web server saves one field of one record.",
];

// The label beside each of the app's own tools.
const APP_TOOL = {
  apply_correction: { chip: "Asks you first", kind: "brand" },
  show_on_map: { chip: "Moves the map", kind: "neutral" },
  show_chart: { chip: "Draws a chart", kind: "neutral" },
  style_map: { chip: "Restyles the map", kind: "neutral" },
};

/** A fat arrow, straight up or straight down, that fades in from nothing. */
function Arrow({ x, from, to }) {
  const down = to > from;
  const neck = down ? to - 12 : to + 12; // where the head begins
  const outline = [[x - 3, from], [x + 3, from], [x + 3, neck], [x + 8, neck], [x, to], [x - 8, neck], [x - 3, neck]];
  return <polygon fill={`url(#arch-${down ? "down" : "up"})`} points={outline.join(" ")} />;
}

/** The number of a step, beside its arrow. */
function Disc({ x, y, step }) {
  return (
    <g className="arch__disc">
      <circle cx={x} cy={y} r="9" />
      <text x={x} y={y + 4}>
        {step}
      </text>
    </g>
  );
}

/** One part of the app: a box with its name and a few words about it. focus: the part this window is about. */
function Part({ x, y, width, name, note, focus }) {
  const middle = x + width / 2;
  return (
    <g className={focus ? "arch__part arch__part--focus" : "arch__part"}>
      <rect x={x} y={y} width={width} height="54" rx="6" />
      <text className="arch__name" x={middle} y={y + 24}>
        {name}
      </text>
      <text x={middle} y={y + 41}>
        {note}
      </text>
    </g>
  );
}

/**
 * How the parts fit together, drawn like the flow diagrams in Esri's developer documentation.
 * on: the model has its tools. When it does not, everything it reaches through them is greyed.
 * tools: how many tools the MCP server offers.
 */
function Picture({ on, tools, maker }) {
  const words =
    "The page talks to the web server. The web server talks to the model and to the MCP server. " +
    "The MCP server reads the read view in ArcGIS Online. Only after Approve, the web server saves to the review view.";
  return (
    <svg className="arch" viewBox="0 0 440 426" role="img" aria-label={words}>
      <defs>
        <linearGradient id="arch-down" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopOpacity="0" />
          <stop offset="0.45" stopOpacity="1" />
        </linearGradient>
        <linearGradient id="arch-up" x1="0" y1="1" x2="0" y2="0">
          <stop offset="0" stopOpacity="0" />
          <stop offset="0.45" stopOpacity="1" />
        </linearGradient>
      </defs>

      <Part x={20} y={10} width={180} name="The page" note="chat + map" />
      <Part x={240} y={10} width={180} name={maker} note="the model" />
      <Arrow x={98} from={66} to={124} />
      <Arrow x={122} from={124} to={66} />
      <Disc x={148} y={95} step={1} />
      <Arrow x={318} from={124} to={66} />
      <Arrow x={342} from={66} to={124} />
      <Disc x={368} y={95} step={2} />
      <Part x={20} y={126} width={400} name="Web server" note="runs the agent loop on your computer" />

      <g className={on ? undefined : "arch__idle"}>
        <Arrow x={98} from={182} to={240} />
        <Arrow x={122} from={240} to={182} />
        <Disc x={148} y={211} step={3} />
        <Part x={20} y={242} width={180} name="MCP server" note={`${tools} tools: read, propose`} focus />
        <Arrow x={110} from={298} to={352} />
        <text className="arch__label" x={126} y={328}>
          reads
        </text>
        <Arrow x={330} from={182} to={352} />
        <Disc x={356} y={262} step={4} />
        <text className="arch__label arch__label--end" x={316} y={266}>
          only after Approve
        </text>

        <rect className="arch__group" x="8" y="342" width="424" height="68" rx="10" />
        <rect className="arch__view" x="30" y="354" width="160" height="40" rx="4" />
        <text className="arch__name" x="110" y="371">
          Read view
        </text>
        <text x="110" y="386">
          editing off
        </text>
        <rect className="arch__view" x="250" y="354" width="160" height="40" rx="4" />
        <text className="arch__name" x="330" y="371">
          Review view
        </text>
        <text x="330" y="386">
          updates only
        </text>
        <rect className="arch__cover" x="164" y="402" width="112" height="16" />
        <text className="arch__name" x="220" y="415">
          ArcGIS Online
        </text>
      </g>
    </svg>
  );
}

/** What a tool does: the first paragraph of its description. The rest is advice for the model. */
function purpose(description) {
  return String(description ?? "").split(/\n\s*\n/)[0].replace(/\s+/g, " ").trim();
}

/** tool: { name, description, inputs }. chip: a word or two on what the tool touches. */
function Tool({ tool, chip, kind }) {
  return (
    <div className="tool">
      <div className="tool__head">
        <code>{tool.name}</code>
        {chip && (
          <calcite-chip
            scale="s"
            kind={kind}
            appearance={kind === "brand" ? "solid" : "outline-fill"}
            label={chip}
            value={chip}
          >
            {chip}
          </calcite-chip>
        )}
      </div>
      <p>{purpose(tool.description)}</p>
      <p className="tool__inputs">{tool.inputs.length > 0 ? `Inputs: ${tool.inputs.join(", ")}` : "No inputs"}</p>
    </div>
  );
}

/** status: what GET /api/status answers. on: the MCP switch of this conversation. */
export default function McpInfo({ status, on }) {
  const { connected, error, tools = [] } = status.mcp;
  const own = status.app_tools ?? [];
  let state = { kind: "danger", title: "The MCP server did not start", message: error };
  if (connected && on) {
    state = {
      kind: "success",
      title: "MCP is on",
      message: "The model can use the tools below. Saving a change always asks you first.",
    };
  } else if (connected) {
    state = {
      kind: "info",
      title: "MCP is off",
      message: "In this conversation the model has no tools: it cannot read the tree data, propose or save.",
    };
  }
  return (
    <div className="mcp">
      <div className="mcp__state">
        <calcite-notice open icon scale="s" width="full" kind={state.kind}>
          <div slot="title">{state.title}</div>
          <div slot="message">{state.message}</div>
        </calcite-notice>
        <p>
          Model: {status.model}
          {status.fallback ? `, or ${status.fallback} when it is busy` : ""}. Reviewer: {status.reviewer}.
        </p>
      </div>

      <calcite-block heading="Architecture" description="Five parts, four steps" collapsible expanded>
        <Picture on={connected && on} tools={tools.length} maker={status.maker ?? "Gemini"} />
        <ol className="mcp__steps">
          {STEPS.map((step) => (
            <li key={step}>{step}</li>
          ))}
        </ol>
        <p className="mcp__note">Every question, tool call and decision is written to a local log.</p>
      </calcite-block>

      <calcite-block
        heading={`MCP tools (${tools.length})`}
        description="The model calls them on its own. None of them changes the layer."
        collapsible
        expanded
      >
        {tools.map((tool) => (
          <Tool
            key={tool.name}
            tool={tool}
            chip={tool.reads_only ? "Read only" : "Adds a proposal"}
            kind={tool.reads_only ? "neutral" : "brand"}
          />
        ))}
        {tools.length === 0 && <p className="mcp__note">No tools: the MCP server is not connected.</p>}
      </calcite-block>

      <calcite-block
        heading={`The app's own tools (${own.length})`}
        description="The web server runs them. They are not part of the MCP server."
        collapsible
        expanded
      >
        {own.map((tool) => (
          <Tool key={tool.name} tool={tool} chip={APP_TOOL[tool.name]?.chip} kind={APP_TOOL[tool.name]?.kind} />
        ))}
      </calcite-block>
    </div>
  );
}
