/** Parse reviewed inputs without silently collapsing duplicate or unrepresentable values. */
export function parseReviewedJson(text: string): unknown {
  if (new TextEncoder().encode(text).length > 1_048_576) throw new Error("Reviewed JSON is limited to 1 MiB.");
  let offset = 0, count = 0;
  const fail = (reason: string): never => { throw new Error(`${reason} at character ${offset + 1}.`); };
  const whitespace = () => { while (/[ \t\r\n]/.test(text[offset] ?? "\0")) offset++; };
  const unicode = (value: string) => {
    for (let index = 0; index < value.length; index++) {
      const code = value.charCodeAt(index);
      if (code >= 0xd800 && code <= 0xdbff) {
        const next = value.charCodeAt(++index);
        if (!(next >= 0xdc00 && next <= 0xdfff)) fail("A string contains an invalid Unicode pair");
      } else if (code >= 0xdc00 && code <= 0xdfff) fail("A string contains an invalid Unicode pair");
    }
    return value;
  };
  const string = () => {
    const start = offset++;
    while (offset < text.length) {
      const char = text[offset++];
      if (char === '"') {
        try { return unicode(JSON.parse(text.slice(start, offset)) as string); }
        catch { return fail("Invalid JSON string"); }
      }
      if (char === "\\") offset++;
    }
    return fail("Unterminated JSON string");
  };
  const value = (depth: number): unknown => {
    if (depth > 64 || ++count > 10_000) fail("Reviewed JSON exceeds the structural limit");
    whitespace();
    const char = text[offset];
    if (char === '"') return string();
    if (char === "{") {
      offset++; whitespace();
      const result: Record<string, unknown> = {};
      const keys = new Set<string>();
      if (text[offset] === "}") { offset++; return result; }
      while (offset < text.length) {
        whitespace();
        if (text[offset] !== '"') fail("Object keys must be JSON strings");
        const key = string();
        if (keys.has(key)) fail("Duplicate JSON object key");
        keys.add(key); whitespace();
        if (text[offset++] !== ":") fail("Expected a colon");
        Object.defineProperty(result, key, { value: value(depth + 1), enumerable: true, writable: true, configurable: true });
        whitespace();
        const next = text[offset++];
        if (next === "}") return result;
        if (next !== ",") fail("Expected a comma or closing brace");
      }
      return fail("Unterminated JSON object");
    }
    if (char === "[") {
      offset++; whitespace();
      const result: unknown[] = [];
      if (text[offset] === "]") { offset++; return result; }
      while (offset < text.length) {
        result.push(value(depth + 1)); whitespace();
        const next = text[offset++];
        if (next === "]") return result;
        if (next !== ",") fail("Expected a comma or closing bracket");
      }
      return fail("Unterminated JSON array");
    }
    for (const [literal, parsed] of [["true", true], ["false", false], ["null", null]] as const) {
      if (text.startsWith(literal, offset)) { offset += literal.length; return parsed; }
    }
    const token = /^-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?/.exec(text.slice(offset))?.[0];
    if (token) {
      offset += token.length;
      const number = Number(token);
      if (!Number.isFinite(number)) fail("JSON numbers must be finite");
      if (Number.isInteger(number) && !Number.isSafeInteger(number)) fail("This integer cannot be represented exactly in the browser");
      return number;
    }
    return fail("Expected a JSON value");
  };
  const result = value(0); whitespace();
  if (offset !== text.length) fail("Unexpected content after the JSON value");
  return result;
}

export function parseReviewedObject(text: string): Record<string, unknown> {
  const value = parseReviewedJson(text);
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("Enter a JSON object.");
  return value as Record<string, unknown>;
}
