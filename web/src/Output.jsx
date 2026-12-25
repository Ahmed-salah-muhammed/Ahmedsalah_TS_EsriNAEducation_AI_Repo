// A tool's answer drawn as a structure instead of raw JSON: names beside their values, a table for a list of
// records, and small tags for a list of words. Plain HTML with Tailwind classes. The colours are Calcite's.
// Every value is written as text, so words typed by a field crew are never read as HTML.
// A table has a button under it that downloads all its rows as an Excel file.
import { useState } from "react";
import ExcelButton from "./ExcelButton";

const ROWS = 20; // rows of a table shown before "Show all"
const DEEP = 3; // a record inside a record inside a record is as far as the drawing goes

const isRecord = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
const isPlain = (value) => value === null || typeof value !== "object";
/** "share_pct" reads better as "share pct". */
const words = (name) => String(name).replaceAll("_", " ");

function Plain({ value }) {
  if (value === null || value === undefined || value === "") return <span className="text-ink-3">empty</span>;
  if (typeof value === "boolean") return value ? "yes" : "no";
  return String(value);
}

/** A list of words or numbers. */
function Tags({ values }) {
  return (
    <span className="flex flex-wrap gap-1">
      {values.map((value, index) => (
        <span key={index} className="rounded-sm border border-line bg-paper-2 px-1.5 font-mono text-[11px] leading-5">
          <Plain value={value} />
        </span>
      ))}
    </span>
  );
}

/** How a table cell holds its value: a short one stays on one line, a long one wraps in a wide cell. */
function room(value) {
  if (!isPlain(value)) return "min-w-40";
  return String(value ?? "").length <= 28 ? "whitespace-nowrap" : "min-w-56";
}

/** A value as one cell of an Excel file: a number stays a number, a list is written out, a record is JSON. */
function inCell(value) {
  if (value === null || value === undefined) return "";
  if (typeof value === "boolean") return value ? "yes" : "no";
  if (isPlain(value)) return value;
  return Array.isArray(value) && value.every(isPlain) ? value.join(", ") : JSON.stringify(value);
}

/** A list of records: one row each, one column for every name any of them has. */
function Table({ rows, depth }) {
  const [all, setAll] = useState(false);
  const columns = [...new Set(rows.flatMap((row) => Object.keys(row)))];
  // For the Excel file: every row, also the ones that "Show all" still hides.
  const cells = () => [columns.map(words), ...rows.map((row) => columns.map((column) => inCell(row[column])))];
  return (
    <div className="rounded-sm border border-line bg-paper">
      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-left break-words">
          <thead>
            <tr>
              {columns.map((column) => (
                <th key={column} className="border-b border-line bg-paper-2 px-2 py-1 font-medium whitespace-nowrap text-ink-2">
                  {words(column)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {(all ? rows : rows.slice(0, ROWS)).map((row, index) => (
              <tr key={index} className="[&:last-child>td]:border-b-0">
                {columns.map((column) => (
                  <td key={column} className={`border-b border-line px-2 py-1 align-top ${room(row[column])}`}>
                    <Value value={row[column]} depth={depth + 1} />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="flex items-center justify-between border-t border-line bg-paper-2">
        {rows.length > ROWS ? (
          <button
            type="button"
            className="cursor-pointer border-0 bg-transparent px-2 py-1 text-left font-[inherit] text-xs text-brand"
            onClick={() => setAll(!all)}
          >
            {all ? "Show fewer" : `Show all ${rows.length}`}
          </button>
        ) : (
          <span />
        )}
        <ExcelButton rows={cells} />
      </div>
    </div>
  );
}

/** A record: each name beside its value. A value that is itself a table or a record gets the full width. */
function Fields({ record, depth }) {
  return (
    <dl className="m-0 grid grid-cols-[max-content_minmax(0,1fr)] gap-x-3 gap-y-1">
      {Object.entries(record).map(([name, value]) => {
        const wide = !isPlain(value) && !(Array.isArray(value) && value.every(isPlain));
        return (
          <div key={name} className={wide ? "col-span-2 flex flex-col gap-1" : "col-span-2 grid grid-cols-subgrid"}>
            <dt className="text-ink-3">{words(name)}</dt>
            <dd className={`m-0 min-w-0 break-words ${isRecord(value) ? "border-s-2 border-line ps-2" : ""}`}>
              <Value value={value} depth={depth + 1} />
            </dd>
          </div>
        );
      })}
    </dl>
  );
}

/** Any value of a tool's answer. */
function Value({ value, depth = 0 }) {
  if (isPlain(value)) return <Plain value={value} />;
  if (Array.isArray(value)) {
    if (value.length === 0) return <span className="text-ink-3">none</span>;
    if (value.every(isPlain)) return <Tags values={value} />;
    if (value.every(isRecord) && depth < DEEP) return <Table rows={value} depth={depth} />;
  } else if (depth < DEEP) {
    return <Fields record={value} depth={depth} />;
  }
  return <code className="font-mono text-[11px] break-all">{JSON.stringify(value)}</code>;
}

/** text: what a tool answered. JSON is drawn as a structure. Anything else is shown as the text it is. */
export default function Output({ text }) {
  let value = null;
  try {
    value = JSON.parse(text);
  } catch {
    // not JSON, or cut short: shown as text below
  }
  if (value === null || typeof value !== "object") {
    return <pre className="m-0 font-mono text-[11px] leading-5 break-words whitespace-pre-wrap">{text}</pre>;
  }
  return (
    <div className="text-xs leading-5 text-ink">
      <Value value={value} />
    </div>
  );
}
