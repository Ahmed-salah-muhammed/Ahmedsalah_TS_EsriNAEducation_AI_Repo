// The colours of the map, as a list in the chat. The server gave each value its colour when the assistant
// called style_map, and counted the trees in the live layer. The map draws exactly this list, so what the
// chat says and what the map shows cannot differ. A colour name is text beside the colour, never the colour
// of the text.
import { isColour } from "./mapParts";

/** legend: { color_by, colors: [{ value, color, name, trees, asked }] } from the server's "style" event. */
export default function Legend({ legend }) {
  const rows = legend.colors.filter((each) => isColour(each.color));
  const total = rows.reduce((sum, each) => sum + each.trees, 0);
  return (
    <figure className="legend m-0 rounded-sm border border-line bg-paper p-3 text-xs leading-5 text-ink">
      <figcaption className="mb-2 text-[13px] font-medium">Map colours, by {legend.color_by}</figcaption>
      <ul className="m-0 grid list-none grid-cols-[max-content_max-content_minmax(0,1fr)_max-content] items-center gap-x-2.5 gap-y-1.5 p-0">
        {rows.map((each) => (
          <li key={each.value} className="col-span-4 grid grid-cols-subgrid items-center">
            <span
              className="size-3.5 rounded-full ring-1 ring-line"
              style={{ backgroundColor: each.color }}
              aria-hidden="true"
            />
            <span dir="auto">{each.value}</span>
            <span className="text-ink-3">
              {each.name}
              {each.asked ? ", as you asked" : ""}
            </span>
            <span className="text-end tabular-nums text-ink-2">
              {each.trees} {each.trees === 1 ? "tree" : "trees"}
            </span>
          </li>
        ))}
      </ul>
      <p className="m-0 mt-2 text-ink-3">
        {total} trees, counted in the live layer. Only this page changed: nothing was saved to ArcGIS.
      </p>
    </figure>
  );
}
