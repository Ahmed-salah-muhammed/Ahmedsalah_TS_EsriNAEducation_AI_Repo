// The page: a header, the map, and the chat panel beside it.
import { useEffect, useState } from "react";
import Chat from "./Chat";
import TreeMap from "./TreeMap";
import { getStatus } from "./api";

export default function App() {
  const [status, setStatus] = useState(null); // what GET /api/status answers
  const [problem, setProblem] = useState("");
  const [shown, setShown] = useState([]); // tree IDs the assistant points at
  const [version, setVersion] = useState(0); // goes up after every save, so the map draws the layer again

  useEffect(() => {
    getStatus().then(setStatus, (error) =>
      setProblem(
        error.message.includes("address")
          ? error.message
          : "The server is not running. Start it with: python -m tree_agent web",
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
        <TreeMap status={status} shown={shown} version={version} />
        <calcite-shell-panel slot="panel-end" position="end" widthScale="l" resizable>
          <Chat status={status} onShow={setShown} onSaved={() => setVersion((count) => count + 1)} />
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
