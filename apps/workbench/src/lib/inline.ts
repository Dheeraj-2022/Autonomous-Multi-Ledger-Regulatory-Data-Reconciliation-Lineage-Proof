/**
 * Tokenise the inline Markdown used in docs/STATUS.md cells: `code` and **bold** only.
 * The result is rendered as elements, never as HTML, so no markup in a source file can
 * reach the DOM.
 */
export interface InlineToken {
  kind: "text" | "code" | "bold";
  text: string;
}

export function tokenizeInline(source: string): InlineToken[] {
  const tokens: InlineToken[] = [];
  const pattern = /`([^`]+)`|\*\*([^*]+)\*\*/g;
  let last = 0;
  for (const m of source.matchAll(pattern)) {
    if (m.index > last) tokens.push({ kind: "text", text: source.slice(last, m.index) });
    if (m[1] !== undefined) tokens.push({ kind: "code", text: m[1] });
    else if (m[2] !== undefined) tokens.push({ kind: "bold", text: m[2] });
    last = m.index + m[0].length;
  }
  if (last < source.length) tokens.push({ kind: "text", text: source.slice(last) });
  return tokens;
}

/** Strip the markers: for plain-text contexts such as titles. */
export function plainInline(source: string): string {
  return tokenizeInline(source).map((t) => t.text).join("");
}

export function capitalize(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}
