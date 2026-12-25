// The built-in map beside the chat: the trees as the server read them, coloured by condition.
// The layer is made here from the server's list. It has no address, so the page never asks ArcGIS for the
// trees and never holds the ArcGIS sign-in.
import { useEffect, useRef, useState } from "react";
import * as reactiveUtils from "@arcgis/core/core/reactiveUtils";
import FeatureLayer from "@arcgis/core/layers/FeatureLayer";
import { getTrees } from "./api";
import { drawing, labels, openOn, plainTable, plainTitle, usePointing } from "./mapParts";

// What the server sends for each tree, under the names in the brief. Only the diameter is a number.
const NAMES = ["tree_id", "species", "diameter_cm", "condition", "hazard", "district", "survey_date", "hazard_details", "notes"];
const FIELDS = [
  { name: "object_id", type: "oid" },
  ...NAMES.map((name) => ({ name, type: name === "diameter_cm" ? "double" : "string" })),
];
/** The labels beside the trees, or none. */
function written(style) {
  return style.labelBy === "none" ? null : labels(style.labelBy, style.labelBy === "diameter_cm" ? " cm" : "");
}

/**
 * How the layer draws these trees. style: { colorBy, colours, sizeByDiameter, labelBy }, set by the assistant's
 * style_map tool. "default" is by condition, in the map's own colours.
 */
function drawn(style, records) {
  const own = style.colorBy === "default";
  const brief = own ? "condition" : style.colorBy;
  const names = [...new Set(records.map((tree) => tree[brief]))].filter(Boolean);
  return drawing({
    field: brief,
    brief,
    values: names.map((name) => ({ value: name, name })),
    sizeField: style.sizeByDiameter ? "diameter_cm" : null,
    colours: own ? null : style.colours,
  });
}

/** A layer made from the server's list of trees. A record without a point cannot be drawn and is left out. */
function treeLayer(records, style) {
  return new FeatureLayer({
    title: "Street trees",
    source: records
      .filter((tree) => tree.lon !== null && tree.lat !== null)
      .map((tree) => ({ geometry: { type: "point", longitude: tree.lon, latitude: tree.lat }, attributes: tree })),
    fields: FIELDS,
    objectIdField: "object_id",
    geometryType: "point",
    spatialReference: { wkid: 4326 },
    outFields: ["*"],
    renderer: drawn(style, records),
    labelingInfo: written(style),
    // The pop-up writes every value as text: nothing typed by a field crew is read as HTML.
    popupTemplate: {
      title: ({ graphic }) => plainTitle(graphic.attributes?.tree_id),
      outFields: ["*"],
      content: ({ graphic }) => plainTable(NAMES.map((name) => [name, graphic.attributes?.[name]])),
    },
  });
}

/**
 * shown: tree IDs the assistant points at.
 * version: goes up when a card is answered or the assistant points at trees, so the trees are asked for again.
 * style: how the trees are drawn: { colorBy, colours, sizeByDiameter, labelBy }.
 * note: why the reviewer's own web map is not shown in place of this map, when one was named.
 */
export default function TreeMap({ shown, version, style, note }) {
  const [view, setView] = useState(null);
  const [layer, setLayer] = useState(null);
  const [problem, setProblem] = useState("");
  const now = useRef({ style, records: [] }); // the style in use, and the trees of the layer on the map
  const fitted = useRef(false); // the map has opened on all trees once
  const home = useRef(null); // the Home button
  const highlight = usePointing(view, layer, "tree_id", shown);

  // Ask the server for the trees and draw them: once the map is ready, and again when the version goes up.
  useEffect(() => {
    if (!view) return;
    let cancelled = false;
    let waiting = null; // a layer that is on the map but not drawn yet
    void (async () => {
      const records = await getTrees();
      if (cancelled) return;
      now.current.records = records;
      const trees = treeLayer(records, now.current.style);
      waiting = trees;
      view.map?.add(trees);
      // The layer before stays until this one is drawn, so the trees never vanish for a moment.
      const drawing = await view.whenLayerView(trees);
      await reactiveUtils.whenOnce(() => !drawing.updating);
      if (cancelled) return;
      waiting = null;
      setLayer(trees); // the layer that was there before is taken away below
      setProblem("");
      if (!fitted.current && trees.fullExtent) {
        fitted.current = true;
        void openOn(view, trees.fullExtent, home.current).catch(() => undefined);
      }
    })().catch((error) => {
      if (cancelled) return; // a newer read took over: its layer is the one that counts
      const words = error instanceof TypeError ? "The server did not answer." : error.message;
      setProblem(words || "The trees could not be drawn.");
    });
    return () => {
      cancelled = true;
      if (!waiting) return;
      view.map?.remove(waiting);
      waiting.destroy();
    };
  }, [view, version]);

  // When a newer layer takes its place, or the page closes, the older layer goes, and its highlight with it.
  useEffect(() => {
    if (!view || !layer) return;
    return () => {
      highlight.current?.remove();
      highlight.current = null;
      // An open pop-up of this layer would go on showing the values from before.
      if (view.popup?.selectedFeature?.layer === layer) view.closePopup();
      view.map?.remove(layer);
      layer.destroy();
    };
  }, [view, layer]);

  // The assistant asked for another style: the layer on the map is drawn again, without a new read.
  useEffect(() => {
    now.current.style = style;
    if (!layer) return;
    layer.renderer = drawn(style, now.current.records);
    layer.labelingInfo = written(style);
  }, [layer, style]);

  return (
    <div className="map">
      <arcgis-map
        basemap="gray-vector"
        center={[31.28, 29.96]}
        zoom={13}
        onarcgisViewReadyChange={(event) => setView(event.target.view)}
      >
        <arcgis-zoom slot="top-left" />
        <arcgis-home slot="top-left" ref={home} />
        <arcgis-expand slot="top-left" expandTooltip="Legend" group="map-tools">
          <arcgis-legend />
        </arcgis-expand>
        {/* The basemap is the reviewer's to choose. It changes this page only. */}
        <arcgis-expand slot="top-left" expandTooltip="Basemap" expandIcon="basemap" group="map-tools">
          <arcgis-basemap-gallery />
        </arcgis-expand>
      </arcgis-map>
      {(problem || note) && (
        <div className="map__notice">
          {note && (
            <calcite-notice open closable kind="info" icon>
              <div slot="title">This is the built-in map, not your web map</div>
              <div slot="message">{note}</div>
            </calcite-notice>
          )}
          {problem && (
            <calcite-notice open kind="warning" icon>
              <div slot="title">{layer ? "The map could not be updated" : "The trees are not on the map"}</div>
              <div slot="message">
                {problem}
                {layer ? " The map shows the trees as they were read before." : ""}
              </div>
            </calcite-notice>
          )}
        </div>
      )}
    </div>
  );
}
