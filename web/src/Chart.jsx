// A bar chart in the chat: one bar for each group, the longest first. The server counted the trees in the
// live layer, so the numbers are not the model's. There is one series, so there is one colour: the length of
// a bar carries its value, and the number sits at its tip.
import { useState } from "react";

/** What was counted, in words: the server's own record of the filters, not the model's title. */
function counted(chart) {
  const { conditions, hazard } = chart.counted ?? {};
  const only = [
    Array.isArray(conditions) && `condition ${conditions.join(" or ")}`,
    hazard && hazard !== "all" && `hazard ${hazard}`,
  ].filter(Boolean);
  return `${only.length ? `Trees with ${only.join(" and ")}` : "All trees"}, by ${chart.group_by}`;
}

/** chart: { title, group_by, counted, read_at, rows: [{ label, value, of }] } from the server's "chart" event. */
export default function Chart({ chart }) {
  const [over, setOver] = useState(null); // the row under the pointer, or the one with the keyboard focus
  const most = Math.max(1, ...chart.rows.map((row) => row.value));
  const total = chart.rows.reduce((sum, row) => sum + row.value, 0);
  const at = new Date(chart.read_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const row = over === null ? null : chart.rows[over];
  return (
    <figure className="chart m-0 rounded-sm border border-line bg-paper p-3 text-xs leading-5 text-ink">
      <figcaption className="mb-2">
        <div className="text-[13px] font-medium" dir="auto">
          {chart.title || counted(chart)}
        </div>
        {chart.title && <div className="text-ink-3">{counted(chart)}</div>}
      </figcaption>
      <div className="grid grid-cols-[max-content_minmax(0,1fr)] items-center gap-x-3 gap-y-1.5" role="list">
        {chart.rows.map((each, index) => (
          <div
            key={each.label}
            role="listitem"
            tabIndex={0}
            aria-label={`${each.label}: ${each.value} of ${each.of} trees`}
            className="col-span-2 grid grid-cols-subgrid items-center outline-offset-2"
            onPointerEnter={() => setOver(index)}
            onPointerLeave={() => setOver(null)}
            onFocus={() => setOver(index)}
            onBlur={() => setOver(null)}
          >
            <span className="text-ink-2" dir="auto">
              {each.label}
            </span>
            <span className="flex min-w-0 items-center gap-2">
              {/* Square at the baseline, rounded at the end that carries the value. Room is kept for the number. */}
              <span
                className={`h-4 rounded-e-sm bg-brand ${over === index ? "opacity-75" : ""}`}
                style={{ width: `calc((100% - 2.5rem) * ${each.value / most})` }}
              />
              <span className="tabular-nums">{each.value}</span>
            </span>
          </div>
        ))}
      </div>
      {chart.rows.length === 0 && <p className="m-0 text-ink-3">No trees to count.</p>}
      <p className="chart__readout m-0 mt-2 text-ink-3">
        {row
          ? `${row.label}: ${row.value} of ${row.of} trees${row.of ? ` (${Math.round((100 * row.value) / row.of)}%)` : ""}`
          : `${total} trees in ${chart.rows.length} groups. Counted in the live layer at ${at}.`}
      </p>
    </figure>
  );
}
