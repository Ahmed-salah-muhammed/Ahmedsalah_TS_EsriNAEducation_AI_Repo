// The button under a table in the chat: it downloads that table as an Excel file. The file is made here in
// the browser (xlsx.js), so nothing is sent anywhere.
import { download } from "./xlsx";

/** rows(): the table as lists of cells, the heading first. It is asked for when the button is pressed. */
export default function ExcelButton({ rows }) {
  return (
    <button
      type="button"
      className="inline-flex cursor-pointer items-center gap-1 border-0 bg-transparent px-2 py-1 font-[inherit] text-xs text-brand"
      title="Download this table as an Excel file"
      onClick={() => {
        const table = rows();
        if (table.length) download(table);
      }}
    >
      <calcite-icon icon="file-excel" scale="s" />
      Excel
    </button>
  );
}
