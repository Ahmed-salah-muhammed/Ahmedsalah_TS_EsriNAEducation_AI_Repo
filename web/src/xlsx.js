// Makes an Excel file (.xlsx) from the rows of a table, here in the browser, and hands it to the reviewer as a
// download. Nothing is sent anywhere. An .xlsx file is a zip of a few XML files: this file writes both, so the
// page needs no library for it.
//
// Every text cell is written as text. Excel therefore reads no cell as a formula, also when words typed by a
// field crew begin with "=".

const XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n';
const MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main";
const RELS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";
const PACK = "http://schemas.openxmlformats.org/package/2006";
const KIND = "application/vnd.openxmlformats-officedocument.spreadsheetml";
const LONGEST = 32000; // characters in one cell. Excel takes 32,767

/** Text as XML may hold it: no markup, and none of the control characters XML does not allow. */
function plain(text) {
  return String(text)
    .slice(0, LONGEST)
    .replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F\uFFFE\uFFFF]/g, "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;");
}

/** The name of a cell: A1, B1 ... Z1, AA1. column and row count from 0. */
function cellName(column, row) {
  let letters = "";
  for (let n = column + 1; n > 0; n = Math.floor((n - 1) / 26)) {
    letters = String.fromCharCode(65 + ((n - 1) % 26)) + letters;
  }
  return letters + (row + 1);
}

/**
 * The number in a cell, so Excel can add it up. null when the cell is text. Text that only looks like a number
 * stays text when it begins with a zero, as an ID may.
 */
function numberIn(value) {
  if (typeof value === "number") return Number.isFinite(value) ? value : null;
  return typeof value === "string" && /^-?(0|[1-9]\d{0,14})(\.\d{1,10})?$/.test(value) ? Number(value) : null;
}

/** The one sheet: a heading in bold that stays in view, and columns about as wide as their longest cell. */
function sheet(rows) {
  const width = Math.max(1, ...rows.map((row) => row.length));
  // A table whose heading is Arabic or Hebrew starts at the right, as it does in the chat.
  const fromRight = rows[0].some((cell) => /[\u0590-\u08FF]/.test(String(cell ?? "")));
  const columns = Array.from({ length: width }, (_, column) => {
    const longest = Math.max(...rows.map((row) => String(row[column] ?? "").length));
    return `<col min="${column + 1}" max="${column + 1}" width="${Math.min(60, Math.max(8, longest + 2))}" customWidth="1"/>`;
  });
  const lines = rows.map((row, at) => {
    const cells = row.map((value, column) => {
      if (value === null || value === undefined || value === "") return "";
      const name = cellName(column, at);
      const bold = at === 0 ? ' s="1"' : "";
      const number = at === 0 ? null : numberIn(value);
      return number === null
        ? `<c r="${name}"${bold} t="inlineStr"><is><t xml:space="preserve">${plain(value)}</t></is></c>`
        : `<c r="${name}"><v>${number}</v></c>`;
    });
    return `<row r="${at + 1}">${cells.join("")}</row>`;
  });
  return (
    `${XML}<worksheet xmlns="${MAIN}"><sheetViews><sheetView workbookViewId="0"${fromRight ? ' rightToLeft="1"' : ""}>` +
    `<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>` +
    `<cols>${columns.join("")}</cols><sheetData>${lines.join("")}</sheetData></worksheet>`
  );
}

/** The files of the workbook, by their names inside the zip. */
function parts(rows) {
  return {
    "[Content_Types].xml":
      `${XML}<Types xmlns="${PACK}/content-types">` +
      `<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>` +
      `<Default Extension="xml" ContentType="application/xml"/>` +
      `<Override PartName="/xl/workbook.xml" ContentType="${KIND}.sheet.main+xml"/>` +
      `<Override PartName="/xl/worksheets/sheet1.xml" ContentType="${KIND}.worksheet+xml"/>` +
      `<Override PartName="/xl/styles.xml" ContentType="${KIND}.styles+xml"/></Types>`,
    "_rels/.rels":
      `${XML}<Relationships xmlns="${PACK}/relationships">` +
      `<Relationship Id="rId1" Type="${RELS}/officeDocument" Target="xl/workbook.xml"/></Relationships>`,
    "xl/workbook.xml":
      `${XML}<workbook xmlns="${MAIN}" xmlns:r="${RELS}"><bookViews><workbookView/></bookViews>` +
      `<sheets><sheet name="Table" sheetId="1" r:id="rId1"/></sheets></workbook>`,
    "xl/_rels/workbook.xml.rels":
      `${XML}<Relationships xmlns="${PACK}/relationships">` +
      `<Relationship Id="rId1" Type="${RELS}/worksheet" Target="worksheets/sheet1.xml"/>` +
      `<Relationship Id="rId2" Type="${RELS}/styles" Target="styles.xml"/></Relationships>`,
    // Two fonts, plain and bold, and the two cell styles that use them. The heading is style 1.
    "xl/styles.xml":
      `${XML}<styleSheet xmlns="${MAIN}">` +
      `<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font>` +
      `<font><b/><sz val="11"/><name val="Calibri"/></font></fonts>` +
      `<fills count="2"><fill><patternFill patternType="none"/></fill>` +
      `<fill><patternFill patternType="gray125"/></fill></fills>` +
      `<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>` +
      `<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>` +
      `<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>` +
      `<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/></cellXfs></styleSheet>`,
    "xl/worksheets/sheet1.xml": sheet(rows),
  };
}

const CRC = Array.from({ length: 256 }, (_, n) => {
  let c = n;
  for (let bit = 0; bit < 8; bit += 1) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
  return c >>> 0;
});

/** The checksum a zip file keeps for each file in it. */
function crc32(bytes) {
  let c = 0xffffffff;
  for (const byte of bytes) c = CRC[(c ^ byte) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}

/** A zip file with its files stored as they are, without compression: a table of the chat is small. */
function zip(files, when) {
  const encoder = new TextEncoder();
  const time = (when.getHours() << 11) | (when.getMinutes() << 5) | (when.getSeconds() >> 1);
  const date = ((when.getFullYear() - 1980) << 9) | ((when.getMonth() + 1) << 5) | when.getDate();
  const stored = []; // each file: a header, its name, its bytes
  const listed = []; // the list at the end of the zip: an entry and the name, for each file
  let offset = 0;
  for (const [name, text] of Object.entries(files)) {
    const title = encoder.encode(name);
    const bytes = encoder.encode(text);
    const sum = crc32(bytes);
    const header = new DataView(new ArrayBuffer(30));
    header.setUint32(0, 0x04034b50, true);
    header.setUint16(4, 20, true); // the version of zip that is needed to read it
    header.setUint16(6, 0x0800, true); // names are UTF-8
    header.setUint16(10, time, true);
    header.setUint16(12, date, true);
    header.setUint32(14, sum, true);
    header.setUint32(18, bytes.length, true);
    header.setUint32(22, bytes.length, true);
    header.setUint16(26, title.length, true);
    const entry = new DataView(new ArrayBuffer(46));
    entry.setUint32(0, 0x02014b50, true);
    entry.setUint16(4, 20, true);
    entry.setUint16(6, 20, true);
    entry.setUint16(8, 0x0800, true);
    entry.setUint16(12, time, true);
    entry.setUint16(14, date, true);
    entry.setUint32(16, sum, true);
    entry.setUint32(20, bytes.length, true);
    entry.setUint32(24, bytes.length, true);
    entry.setUint16(28, title.length, true);
    entry.setUint32(42, offset, true); // where this file begins in the zip
    stored.push(new Uint8Array(header.buffer), title, bytes);
    listed.push(new Uint8Array(entry.buffer), title);
    offset += 30 + title.length + bytes.length;
  }
  const count = listed.length / 2;
  const end = new DataView(new ArrayBuffer(22));
  end.setUint32(0, 0x06054b50, true);
  end.setUint16(8, count, true);
  end.setUint16(10, count, true);
  end.setUint32(12, listed.reduce((size, part) => size + part.length, 0), true);
  end.setUint32(16, offset, true);
  return new Blob([...stored, ...listed, new Uint8Array(end.buffer)], { type: `${KIND}.sheet` });
}

/**
 * The rows of a table as an Excel file. rows: lists of cells, and the first list is the heading.
 * A cell is text or a number. An empty one is "", null or undefined.
 */
export function workbook(rows, when = new Date()) {
  return zip(parts(rows), when);
}

/** Hand the table to the reviewer as a download, named for the moment: trees-2026-12-25-134930.xlsx. */
export function download(rows, when = new Date()) {
  const two = (n) => String(n).padStart(2, "0");
  const day = `${when.getFullYear()}-${two(when.getMonth() + 1)}-${two(when.getDate())}`;
  const link = document.createElement("a");
  link.href = URL.createObjectURL(workbook(rows, when));
  link.download = `trees-${day}-${two(when.getHours())}${two(when.getMinutes())}${two(when.getSeconds())}.xlsx`;
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(link.href), 10000); // the browser has taken the file by then
}
