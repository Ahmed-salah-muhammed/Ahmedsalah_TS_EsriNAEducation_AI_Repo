// The map beside the chat: the review view of the tree layer, coloured by condition.
import { useEffect, useRef, useState } from "react";
import FeatureLayer from "@arcgis/core/layers/FeatureLayer";

// The same colours as the review map: green, yellow, orange, dark grey.
const COLOURS = { good: "#35ac46", fair: "#e6c300", poor: "#f28c28", dead: "#4a4a4a" };
const TREE_ID = /^TR-\d{4}$/;

function marker(colour) {
  return { type: "simple-marker", color: colour, size: 10, outline: { color: "#ffffff", width: 1 } };
}

/** The pop-up body: a table built with textContent, so text typed by a field crew is never read as HTML. */
function fieldTable(fieldNames) {
  return ({ graphic }) => {
    const table = document.createElement("table");
    table.className = "popup-fields";
    for (const name of fieldNames) {
      const row = table.insertRow();
      row.insertCell().textContent = name;
      const value = graphic.attributes?.[name];
      row.insertCell().textContent = value === null || value === undefined ? "" : String(value);
    }
    return table;
  };
}

/**
 * status: what GET /api/status answers. shown: tree IDs the assistant points at.
 * version: goes up after every save, so the layer is drawn again.
 */
export default function TreeMap({ status, shown, version }) {
  const [view, setView] = useState(null);
  const [layer, setLayer] = useState(null);
  const [problem, setProblem] = useState("");
  const highlight = useRef(null);
  const treeId = status.fields.tree_id ?? "tree_id";
  const condition = status.fields.condition ?? "condition";

  // Add the review view once the map is ready.
  useEffect(() => {
    if (!view) return;
    const trees = new FeatureLayer({
      url: status.review_layer,
      apiKey: status.layer_token, // the layer is private: the server's sign-in goes with every request for it
      title: "Street trees",
      outFields: ["*"],
      renderer: {
        type: "unique-value",
        valueExpression: `Lower($feature["${condition}"])`, // the layer may store "good" or "Good"
        defaultSymbol: marker("#9e9e9e"),
        defaultLabel: "Not set",
        uniqueValueInfos: Object.entries(COLOURS).map(([value, colour]) => ({
          value,
          label: value[0].toUpperCase() + value.slice(1),
          symbol: marker(colour),
        })),
      },
      popupTemplate: { title: `{${treeId}}`, outFields: ["*"], content: fieldTable(Object.values(status.fields)) },
    });
    view.map?.add(trees);
    trees.when(
      () => {
        setLayer(trees);
        if (trees.fullExtent) void view.goTo(trees.fullExtent.clone().expand(1.3)).catch(() => undefined);
      },
      (error) => setProblem(error.message || "The layer did not load."),
    );
    return () => {
      setLayer(null);
      view.map?.remove(trees);
      trees.destroy();
    };
  }, [view, status.review_layer]);

  // Highlight the trees the assistant points at, and zoom to them.
  useEffect(() => {
    if (!view || !layer) return;
    highlight.current?.remove();
    highlight.current = null;
    const ids = shown.filter((id) => TREE_ID.test(id));
    if (!ids.length) return;
    let cancelled = false;
    void (async () => {
      const where = `${treeId} IN (${ids.map((id) => `'${id}'`).join(",")})`;
      const found = await layer.queryFeatures({ where, outFields: [layer.objectIdField], returnGeometry: true });
      if (cancelled || !found.features.length) return;
      const layerView = await view.whenLayerView(layer);
      highlight.current = layerView.highlight(found.features);
      await view.goTo(found.features.length === 1 ? { target: found.features[0], zoom: 18 } : found.features);
    })().catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [view, layer, shown]);

  // Draw the layer again after a save.
  useEffect(() => {
    if (version > 0) layer?.refresh();
  }, [layer, version]);

  return (
    <div className="map">
      <arcgis-map
        basemap="gray-vector"
        center={[31.28, 29.96]}
        zoom={13}
        onarcgisViewReadyChange={(event) => setView(event.target.view)}
      >
        <arcgis-zoom slot="top-left" />
        <arcgis-home slot="top-left" />
        <arcgis-expand slot="top-left" expandTooltip="Legend">
          <arcgis-legend />
        </arcgis-expand>
      </arcgis-map>
      {problem && (
        <calcite-notice open kind="warning" icon className="map__notice">
          <div slot="title">The tree layer is not on the map</div>
          <div slot="message">
            {problem} The chat and the approval cards still work.
          </div>
        </calcite-notice>
      )}
    </div>
  );
}
