// The assistant's answer: Markdown drawn as plain HTML with Tailwind classes. Each block takes its direction
// from its own first letter (dir="auto"), so an Arabic answer is set from the right and an English one from the left.
// A block of raw JSON inside an answer is drawn as a structure, like a tool's answer. A table has a button
// under it that downloads it as an Excel file.
import { useRef } from "react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import ExcelButton from "./ExcelButton";
import Output from "./Output";

/** The text inside a Markdown code block. */
function codeIn(children) {
  const code = Array.isArray(children) ? children[0] : children;
  return String(code?.props?.children ?? "").trim();
}

/** A table of the answer. The Excel file holds what the table shows: the text of each cell. */
function Table({ children }) {
  const table = useRef(null);
  const rows = () => [...table.current.rows].map((row) => [...row.cells].map((cell) => cell.textContent.trim()));
  return (
    <div className="my-2 rounded-sm border border-line bg-paper">
      <div className="overflow-x-auto">
        <table ref={table} dir="auto" className="w-full border-collapse text-start text-[13px] break-words">
          {children}
        </table>
      </div>
      <div className="flex justify-end bg-paper-2">
        <ExcelButton rows={rows} />
      </div>
    </div>
  );
}

const PARTS = {
  // Links open in a new tab.
  a: ({ href, children }) => (
    <a href={href} target="_blank" rel="noopener noreferrer" className="text-brand underline">
      {children}
    </a>
  ),
  h1: ({ children }) => <h3 dir="auto" className="mt-3 mb-1 text-[15px] font-semibold">{children}</h3>,
  h2: ({ children }) => <h3 dir="auto" className="mt-3 mb-1 text-[15px] font-semibold">{children}</h3>,
  h3: ({ children }) => <h4 dir="auto" className="mt-3 mb-1 text-sm font-semibold">{children}</h4>,
  p: ({ children }) => <p dir="auto" className="my-2">{children}</p>,
  ul: ({ children }) => <ul dir="auto" className="my-2 list-disc ps-5">{children}</ul>,
  ol: ({ children }) => <ol dir="auto" className="my-2 list-decimal ps-5">{children}</ol>,
  li: ({ children }) => <li className="my-0.5">{children}</li>,
  table: Table,
  th: ({ children }) => (
    <th className="border-b border-line bg-paper-2 px-2 py-1 font-medium whitespace-nowrap text-ink-2">{children}</th>
  ),
  // The first cell of a row is its name: it stays on one line.
  td: ({ children }) => <td className="border-b border-line px-2 py-1 align-top first:whitespace-nowrap">{children}</td>,
  pre: ({ children }) => {
    const text = codeIn(children);
    if (/^[[{]/.test(text)) {
      return (
        <div className="my-2 rounded-sm border border-line bg-paper p-2">
          <Output text={text} />
        </div>
      );
    }
    return (
      <pre className="my-2 rounded-sm border border-line bg-paper p-2 font-mono text-xs break-words whitespace-pre-wrap">
        {text}
      </pre>
    );
  },
  code: ({ children }) => <code className="font-mono text-[0.9em]">{children}</code>,
};

/** text: the answer so far, as Markdown. It grows while the model writes. */
export default function Answer({ text }) {
  return (
    <div className="bubble bubble--assistant">
      {/* No images: a picture address could carry data out of the page. */}
      <Markdown remarkPlugins={[remarkGfm]} disallowedElements={["img"]} components={PARTS}>
        {text}
      </Markdown>
    </div>
  );
}
