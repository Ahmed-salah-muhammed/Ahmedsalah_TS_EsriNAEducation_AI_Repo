// The reviewer's own web map, in place of the built-in map. The page still holds no ArcGIS sign-in: the server
// read the web map and hands over its description, and the map component asks for the private layers through
// the server (/api/arcgis/...), which passes on the description of a layer and query, and nothing else.
// The chat moves this map, restyles its tree layer and, after a save, makes it read the trees again.
// The map opens on the trees, wherever the web map was saved.
// The basemap and the symbols are the web map's own. The pop-up of a layer that is read through the server
// is the app's: a plain table, because the web map's own pop-up would read a crew's text as HTML.
import { useEffect, useRef, useState } from "react";
import WebMap from "@arcgis/core/WebMap";
import * as urlUtils from "@arcgis/core/core/urlUtils";
import { getWebMap } from "./api";
import { boxAround, drawing, labels, openOn, plainPopup, sizeByDiameter, usePointing } from "./mapParts";

/** The values of a field: from its list of choices when it has one, from the layer's records when it has none. */
async function valuesOf(layer, field) {
  const choices = layer.getFieldDomain(field)?.codedValues;
  if (choices) return choices.map((choice) => ({ value: choice.code, name: choice.name }));
  const found = await layer.queryFeatures({ where: "1=1", outFields: [field], returnDistinctValues: true, returnGeometry: false });
  return found.features
    .map((feature) => feature.attributes[field])
    .filter((value) => value !== null && value !== "")
    .map((value) => ({ value, name: String(value) }));
}

/**
 * own: what the server says about the web map: { title, through, door, trees, fields }.
 *   through: the layers the map component reads through the server, and door: where on the server.
 *   trees: the address of the tree layer.
 *   fields: the tree layer's field for each name in the brief, for example { condition: "_Condition" }.
 * shown, version, style: as for the built-in map (TreeMap.jsx).
 * onProblem(words): the web map cannot be shown, and the page goes back to its built-in map.
 */
export default function OwnMap({ own, shown, version, style, onProblem }) {
  const [map, setMap] = useState(null);
  const [view, setView] = useState(null);
  const [trees, setTrees] = useState(null); // the web map's layer that holds the trees
  const original = useRef(null); // that layer's own style, to go back to
  const home = useRef(null); // the Home button
  const fitted = useRef(false); // the map has opened on the trees once
  usePointing(view, trees, own.fields.tree_id, shown);

  // Get the web map's description from the server, and send the map component's requests for the private
  // layers through the server too.
  useEffect(() => {
    let cancelled = false;
    for (const urlPrefix of own.through) {
      if (!urlUtils.getProxyRule(urlPrefix)) {
        urlUtils.addProxyRule({ urlPrefix, proxyUrl: `${window.location.origin}${own.door}` });
      }
    }
    getWebMap().then(
      (description) => {
        if (!cancelled) setMap(WebMap.fromJSON(description));
      },
      (error) => {
        if (!cancelled) onProblem(error.message);
      },
    );
    return () => {
      cancelled = true;
    };
  }, [own]);

  // Find the tree layer once the map is drawn.
  useEffect(() => {
    if (!view) return;
    let cancelled = false;
    void (async () => {
      const layers = view.map.allLayers.filter((layer) => layer.type === "feature").toArray();
      await Promise.allSettled(layers.map((layer) => layer.load()));
      if (cancelled) return;
      const address = (layer) => `${layer.url}/${layer.layerId}`.toLowerCase();
      const found = layers.find((layer) => layer.loaded && address(layer) === own.trees.toLowerCase());
      if (!found) return onProblem("Its tree layer could not be read through the server.");
      const through = own.through.map((each) => each.toLowerCase());
      for (const layer of layers) {
        if (!layer.loaded || !through.includes(address(layer))) continue;
        layer.popupTemplate = plainPopup(layer, layer === found ? own.fields.tree_id : undefined);
      }
      original.current = { renderer: found.renderer, labels: found.labelingInfo, labelled: found.labelsVisible };
      setTrees(found);
      // A web map opens where it was saved, which may be far out. The page opens on the trees, once.
      if (!fitted.current) {
        fitted.current = true;
        const box = await boxAround(found, view).catch(() => null);
        if (box && !cancelled) await openOn(view, box, home.current).catch(() => undefined);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [view]);

  // A card was answered, or the assistant pointed at trees: the layer reads the trees again, so a saved change shows.
  useEffect(() => {
    if (!view || !trees || version === 0) return;
    if (view.popup?.selectedFeature?.layer === trees) view.closePopup(); // it would go on showing the values from before
    trees.refresh();
  }, [version]);

  // The assistant asked for another style. "default" and "none" are what the web map was saved with.
  useEffect(() => {
    if (!trees) return;
    const said = own.fields[style.labelBy];
    trees.labelingInfo = said ? labels(said, style.labelBy === "diameter_cm" ? " cm" : "") : original.current.labels;
    trees.labelsVisible = said ? true : original.current.labelled;
    let cancelled = false;
    void (async () => {
      const sizeField = style.sizeByDiameter ? own.fields.diameter_cm : null;
      const field = own.fields[style.colorBy];
      let renderer = original.current.renderer;
      if (field) {
        const values = await valuesOf(trees, field);
        renderer = drawing({ field, brief: style.colorBy, values, sizeField, colours: style.colours });
      } else if (sizeField && renderer) {
        renderer = renderer.clone();
        renderer.visualVariables = [...(renderer.visualVariables ?? []), sizeByDiameter(sizeField)];
      }
      if (!cancelled) trees.renderer = renderer;
    })().catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [trees, style]);

  return (
    <div className="map">
      {map && (
        <arcgis-map
          map={map}
          onarcgisViewReadyChange={(event) => setView(event.target.view)}
          onarcgisLoadError={() => onProblem("The map component could not draw it.")}
        >
          <arcgis-zoom slot="top-left" />
          <arcgis-home slot="top-left" ref={home} />
          <arcgis-expand slot="top-left" expandTooltip="Legend" group="map-tools">
            <arcgis-legend />
          </arcgis-expand>
          {/* The basemap is the reviewer's to choose. It changes this page only, not the web map in ArcGIS. */}
          <arcgis-expand slot="top-left" expandTooltip="Basemap" expandIcon="basemap" group="map-tools">
            <arcgis-basemap-gallery />
          </arcgis-expand>
        </arcgis-map>
      )}
    </div>
  );
}
