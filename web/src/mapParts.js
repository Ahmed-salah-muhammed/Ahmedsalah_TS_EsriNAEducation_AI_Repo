// What the page's two maps share: how the trees are coloured, how the assistant points at trees, and a
// pop-up that writes every value as text.
// The two maps are the built-in one (TreeMap.jsx) and the reviewer's own web map (OwnMap.jsx).
import { useEffect, useRef } from "react";
import Extent from "@arcgis/core/geometry/Extent";

// The built-in map's own style colours the trees by condition: green, yellow, orange, dark grey. They are the
// server's usual colours for condition (tree_mcp/colours.py), so this map and a list in the chat agree.
// Every other colouring comes from the server with the assistant's style_map call: the colour of each value.
const CONDITION = [
  { value: "Good", color: "#008a17" },
  { value: "Fair", color: "#f5d000" },
  { value: "Poor", color: "#f08a00" },
  { value: "Dead", color: "#4a4a4a" },
];
const NOT_SET = "#b0b0b0"; // a tree whose value is empty, or is not in the list
const TREE_ID = /^TR-\d{4}$/;
const COLOUR = /^#[0-9a-f]{6}$/i;

/** A colour is a code such as #1f77b4 and nothing else. The server sends only these: the page checks again. */
export const isColour = (text) => typeof text === "string" && COLOUR.test(text);

/** "date_palm" and "Date palm" are the same name. */
const plain = (name) => String(name).trim().toLowerCase().replaceAll("_", " ");

/** A light colour, such as yellow or white, gets a dark edge so the point still shows on a light basemap. */
function light(colour) {
  const [red, green, blue] = [1, 3, 5].map((at) => parseInt(colour.slice(at, at + 2), 16) / 255);
  return 0.2126 * red + 0.7152 * green + 0.0722 * blue > 0.62;
}

function marker(colour) {
  const edge = light(colour) ? "#4a4a4a" : "#ffffff";
  return { type: "simple-marker", color: colour, size: 10, outline: { color: edge, width: 1 } };
}

/**
 * How a layer draws the trees when they are coloured by one field.
 * field: the field's name in the layer. brief: what that field is in the brief.
 * values: [{ value, name }]: a value as the layer stores it, and the name people read.
 * sizeField: the layer's diameter field when thicker trunks get bigger points, or null.
 * colours: [{ value, color }] from the server: the colour of each name, in the order of the legend.
 *   Without it the trees are coloured by condition in the map's own colours.
 */
export function drawing({ field, brief, values, sizeField, colours }) {
  const palette = (colours ?? CONDITION).filter((each) => isColour(each.color));
  return {
    type: "unique-value",
    field,
    defaultSymbol: marker(NOT_SET),
    defaultLabel: brief === "district" ? "Other" : "Not set",
    uniqueValueInfos: palette.flatMap(({ value: name, color }) => {
      const stored = values.filter((each) => plain(each.name) === plain(name));
      // A name no tree has now is still in the legend.
      return (stored.length ? stored : [{ value: name }]).map((each) => ({
        value: each.value,
        label: name,
        symbol: marker(color),
      }));
    }),
    visualVariables: sizeField ? [sizeByDiameter(sizeField)] : [],
  };
}

/**
 * A label beside each tree. field: the layer's field that the label shows. unit: written after a number.
 * DomainName gives the name people read when the field holds a code, and the value itself when it does not.
 */
export function labels(field, unit = "") {
  const value = `$feature["${field}"]`;
  return [
    {
      labelExpressionInfo: {
        expression: unit ? `IIf(IsEmpty(${value}), "", ${value} + "${unit}")` : `DomainName($feature, "${field}")`,
      },
      labelPlacement: "above-center",
      symbol: { type: "text", color: "#141414", haloColor: "#ffffff", haloSize: 1.5, font: { size: 9 } },
    },
  ];
}

/** Bigger points for thicker trunks: 10 cm and less is the smallest point, 120 cm and more the biggest. */
export function sizeByDiameter(field) {
  return {
    type: "size",
    field,
    legendOptions: { title: "Trunk diameter (cm)" },
    stops: [
      { value: 10, size: 6 },
      { value: 120, size: 24 },
    ],
  };
}

// A pop-up is drawn inside the map component, where the page's style sheet does not reach: its styles are set here.
const CELL = "padding: 2px 8px; vertical-align: top; border-bottom: 1px solid var(--calcite-color-border-3);";

/** A pop-up body: a table built with textContent, so text typed by a field crew is never read as HTML. */
export function plainTable(rows) {
  const table = document.createElement("table");
  table.style.cssText = "width: 100%; border-collapse: collapse;";
  for (const [name, value] of rows) {
    const row = table.insertRow();
    const label = row.insertCell();
    label.textContent = name;
    label.style.cssText = `${CELL} white-space: nowrap; color: var(--calcite-color-text-3);`;
    const cell = row.insertCell();
    cell.textContent = value === null || value === undefined ? "" : String(value);
    cell.style.cssText = `${CELL} overflow-wrap: anywhere;`; // a long word, such as a web address, wraps
  }
  return table;
}

/** A pop-up title. The map reads a title as HTML, so the value's special characters are written out. */
export function plainTitle(value) {
  return String(value ?? "").replace(/[&<>"']/g, (mark) => `&#${mark.charCodeAt(0)};`);
}

/**
 * A pop-up for a layer of the reviewer's own web map that writes every value as text. The web map's own
 * pop-up would read a value as HTML. It lists the fields that pop-up shows, or every field when it names none.
 * titleField: the field whose value is the title.
 */
export function plainPopup(layer, titleField) {
  const own = layer.popupTemplate;
  const parts = Array.isArray(own?.content) ? own.content.filter((part) => part.type === "fields") : [];
  const listed = [...(own?.fieldInfos ?? []), ...parts.flatMap((part) => part.fieldInfos ?? [])]
    .filter((info) => info.visible !== false)
    .map((info) => info.fieldName);
  const fields = layer.fields.filter((field) =>
    listed.length ? listed.includes(field.name) : !["oid", "global-id"].includes(field.type),
  );
  const said = (field, value) => {
    if (value === null || value === undefined) return "";
    const choice = layer.getFieldDomain(field.name)?.codedValues?.find((each) => each.code === value);
    if (choice) return choice.name;
    return field.type === "date" ? new Date(value).toLocaleDateString() : value;
  };
  const title = titleField ?? layer.displayField ?? layer.objectIdField;
  return {
    title: ({ graphic }) => plainTitle(graphic.attributes?.[title]),
    outFields: ["*"],
    content: ({ graphic }) =>
      plainTable(fields.map((field) => [field.alias || field.name, said(field, graphic.attributes?.[field.name])])),
  };
}

/** The box around every record of a layer, in the map's own coordinates. null when the layer has none. */
export async function boxAround(layer, view) {
  const found = await layer.queryFeatures({
    where: "1=1",
    outFields: [layer.objectIdField],
    returnGeometry: true,
    outSpatialReference: view.spatialReference,
  });
  let box = null;
  for (const { geometry } of found.features) {
    if (!geometry) continue;
    const { x, y, spatialReference } = geometry;
    const one = geometry.extent ?? new Extent({ xmin: x, ymin: y, xmax: x, ymax: y, spatialReference });
    box = box ? box.union(one) : one.clone();
  }
  return box;
}

/**
 * Open the map on a box: with some room around it, at once and without a flight. That place is also where
 * the Home button returns to. A box with no size is one tree: it is shown at street level.
 * home: the map's Home button.
 */
export async function openOn(view, box, home) {
  const target = box.width || box.height ? box.clone().expand(1.3) : { target: box.center, zoom: 17 };
  await view.goTo(target, { animate: false });
  if (home) home.viewpoint = view.viewpoint.clone();
}

/**
 * Highlight the trees the assistant points at, and zoom to them.
 * layer: the layer that holds the trees. field: its field with the tree ID. shown: the tree IDs.
 * Returns the highlight, so the map can take it away with the layer.
 */
export function usePointing(view, layer, field, shown) {
  const highlight = useRef(null);
  const zoomedTo = useRef(null); // the list of pointed trees the map last zoomed to
  const last = useRef(shown); // the list this map last took
  useEffect(() => {
    if (!view || !layer) return;
    highlight.current?.remove();
    highlight.current = null;
    const ids = shown.filter((id) => TREE_ID.test(id));
    // A new list that is empty: the assistant was asked to clear the selection. The pop-up of a tree the
    // reviewer clicked is a selection too, so it closes.
    if (!ids.length && shown !== last.current) view.closePopup?.();
    last.current = shown;
    if (!ids.length) return;
    let cancelled = false;
    void (async () => {
      const where = `${field} IN (${ids.map((id) => `'${id}'`).join(",")})`;
      const found = await layer.queryFeatures({ where, outFields: [layer.objectIdField], returnGeometry: true });
      if (cancelled || !found.features.length) return;
      const layerView = await view.whenLayerView(layer);
      if (cancelled) return;
      highlight.current = layerView.highlight(found.features);
      if (zoomedTo.current === shown) return; // the trees were only drawn again: stay where the reviewer is looking
      zoomedTo.current = shown;
      await view.goTo(found.features.length === 1 ? { target: found.features[0], zoom: 18 } : found.features);
    })().catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [view, layer, field, shown]);
  return highlight;
}
