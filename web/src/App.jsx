// The page: a header, the map, and the chat panel beside it. On a narrow screen, such as a phone held upright,
// the chat sits under the map.
import { useEffect, useState } from "react";
import Chat from "./Chat";
import OwnMap from "./OwnMap";
import TreeMap from "./TreeMap";
import { getStatus } from "./api";

// A narrow screen: upright and up to 900 pixels wide, or up to 560 wide however it is held. The same words are
// in app.css, where the height of the chat is set.
const NARROW = "(max-width: 900px) and (orientation: portrait), (max-width: 560px)";

/** Is the screen narrow now? Follows the window when it is resized or the phone is turned. */
function useNarrow() {
  const [narrow, setNarrow] = useState(() => window.matchMedia(NARROW).matches);
  useEffect(() => {
    const screen = window.matchMedia(NARROW);
    const changed = () => setNarrow(screen.matches);
    screen.addEventListener("change", changed);
    return () => screen.removeEventListener("change", changed);
  }, []);
  return narrow;
}

export default function App() {
  const [status, setStatus] = useState(null); // what GET /api/status answers
  const [problem, setProblem] = useState("");
  const [shown, setShown] = useState([]); // tree IDs the assistant points at
  // How the map draws the trees: set by the assistant's style_map tool, one part at a time.
  // colours is the server's list for colorBy: the colour of each value. null with the map's own colours.
  const [style, setStyle] = useState({ colorBy: "default", colours: null, sizeByDiameter: false, labelBy: "none" });
  const [mapProblem, setMapProblem] = useState(""); // why the reviewer's own web map cannot be drawn
  // Goes up when a card is answered or the assistant points at trees, so the map asks for the trees again.
  const [version, setVersion] = useState(0);
  const narrow = useNarrow();

  useEffect(() => {
    getStatus().then(setStatus, (error) =>
      setProblem(
        error.message.includes("address")
          ? error.message
          : "The server is not running. Start it with: python -m tree_mcp web",
      ),
    );
  }, []);

  let body;
  if (problem) {
    body = (
      <div className="centre">
        <calcite-notice open kind="danger" icon>
          <div slot="message">{problem}</div>
        </calcite-notice>
      </div>
    );
  } else if (!status) {
    body = (
      <div className="centre">
        <calcite-loader label="Loading" />
      </div>
    );
  } else {
    body = (
      <>
        {status.map && !mapProblem ? (
          <OwnMap own={status.map} shown={shown} version={version} style={style} onProblem={setMapProblem} />
        ) : (
          <TreeMap shown={shown} version={version} style={style} note={mapProblem || status.map_problem} />
        )}
        {/* The same panel in another place of the shell, so the conversation stays when the screen changes. */}
        <calcite-shell-panel
          slot={narrow ? "panel-bottom" : "panel-end"}
          position="end"
          layout={narrow ? "horizontal" : "vertical"}
          widthScale="l"
          heightScale="l"
          resizable
        >
          <Chat
            status={status}
            onShow={(ids) => {
              setShown(ids);
              setVersion((count) => count + 1); // the assistant read the layer just now: the map does the same
            }}
            onStyle={(change) => setStyle((now) => ({ ...now, ...change }))}
            onSaved={() => setVersion((count) => count + 1)}
          />
        </calcite-shell-panel>
      </>
    );
  }

  return (
    <calcite-shell>
      <calcite-navigation slot="header">
        <calcite-navigation-logo
          slot="logo"
          icon="tree"
          heading="Maadi street trees"
          description={status ? `Review assistant, ${status.candidate_id}` : "Review assistant"}
        />
      </calcite-navigation>
      {body}
    </calcite-shell>
  );
}
