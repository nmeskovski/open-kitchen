// Reads factory/factory.yaml, factory/guardrails.yaml and the agent.md front matter
// into typed values. The parser covers the YAML these files use: nested maps and
// lists, quoted strings, comments, inline lists and folded or literal blocks.
// Anything it cannot read becomes an empty list, so the page can say so.

export type FactoryStage = { id: string; role: string; goal: string };
export type FactoryRole = { id: string; agent: string; model: string };
export type FactoryScorer = { id: string; kind: string; model: string };
export type FactoryRule = { id: string; tool: string; pattern: string; message: string };
export type AgentHead = { model: string; harness: string };

type Yaml = string | Yaml[] | { [key: string]: Yaml };
type Line = { indent: number; text: string; raw: string };

const KEY = /^("(?:[^"\\]|\\.)*"|'(?:[^']|'')*'|[^\s"'[\]{}#,][^:]*?)\s*:(?:\s+(.*))?$/;

/** Drops a trailing comment. A `#` inside quotes or inside a word is part of the value. */
function stripComment(text: string): string {
  let quote = "";
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (quote) {
      if (c === "\\" && quote === '"') i++;
      else if (c === quote) quote = "";
    } else if ((c === '"' || c === "'") && /^$|[\s[,:{-]$/.test(text.slice(0, i))) quote = c;
    else if (c === "#" && (i === 0 || /\s/.test(text[i - 1]))) return text.slice(0, i).trimEnd();
  }
  return text.trimEnd();
}

const ESCAPES: Record<string, string> = { n: "\n", t: "\t", r: "\r", "0": "\0" };

function scalar(text: string): string {
  const t = text.trim();
  if (t.length >= 2 && t[0] === "'" && t.endsWith("'")) return t.slice(1, -1).replace(/''/g, "'");
  if (t.length >= 2 && t[0] === '"' && t.endsWith('"')) return t.slice(1, -1).replace(/\\(.)/g, (_, c: string) => ESCAPES[c] ?? c);
  return t === "~" || t === "null" ? "" : t;
}

function inlineList(text: string): string[] {
  const items = text.slice(1, -1).match(/"(?:[^"\\]|\\.)*"|'(?:[^']|'')*'|[^,]+/g) ?? [];
  return items.map(scalar).filter(Boolean);
}

class Reader {
  private at = 0;
  private lines: Line[];

  constructor(content: string) {
    this.lines = content
      .replace(/^\uFEFF/, "")
      .split(/\r?\n/)
      .map((raw) => ({ raw, indent: raw.length - raw.trimStart().length, text: stripComment(raw.trimStart()) }));
  }

  read(): Yaml {
    return this.block(0);
  }

  private peek(): Line | undefined {
    while (this.at < this.lines.length && (!this.lines[this.at].text || /^(---|\.\.\.)$/.test(this.lines[this.at].raw.trimEnd()))) this.at++;
    return this.lines[this.at];
  }

  private block(min: number): Yaml {
    const first = this.peek();
    if (!first || first.indent < min) return "";
    if (/^-(\s|$)/.test(first.text)) return this.list(first.indent);
    if (KEY.test(first.text)) return this.map(first.indent);
    return this.plain(min, "");
  }

  private list(indent: number): Yaml[] {
    const out: Yaml[] = [];
    for (let line = this.peek(); line && line.indent === indent && /^-(\s|$)/.test(line.text); line = this.peek()) {
      const rest = line.text.slice(1).trimStart();
      if (!rest) {
        this.at++;
        out.push(this.block(indent + 1));
      } else if (KEY.test(rest)) {
        // `- id: x` starts a map whose keys line up with `id`.
        const inner = indent + line.text.length - rest.length;
        this.lines[this.at] = { ...line, indent: inner, text: rest };
        out.push(this.map(inner));
      } else {
        this.at++;
        out.push(this.value(rest, indent));
      }
    }
    return out;
  }

  private map(indent: number): { [key: string]: Yaml } {
    const out: { [key: string]: Yaml } = {};
    for (let line = this.peek(); line && line.indent === indent; line = this.peek()) {
      const match = line.text.match(KEY);
      if (!match) break;
      this.at++;
      const next = match[2] ? undefined : this.peek();
      // A list may sit at the same indent as the key that owns it.
      const sameIndentList = next?.indent === indent && /^-(\s|$)/.test(next.text);
      out[scalar(match[1])] = match[2] ? this.value(match[2], indent) : this.block(sameIndentList ? indent : indent + 1);
    }
    return out;
  }

  private value(text: string, indent: number): Yaml {
    if (/^[>|][+-]?\d?[+-]?$/.test(text)) return this.blockText(text[0] === ">", indent);
    if (text.startsWith("[") && text.endsWith("]")) return inlineList(text);
    return this.plain(indent + 1, text);
  }

  /** A plain or quoted scalar, with any deeper continuation lines joined by a space. */
  private plain(min: number, first: string): string {
    const parts = first ? [first] : [];
    for (let line = this.peek(); line && line.indent >= min; line = this.peek()) {
      parts.push(line.text);
      this.at++;
    }
    return scalar(parts.join(" "));
  }

  /** `>` folds lines into one paragraph, `|` keeps them. `#` is text in both. */
  private blockText(fold: boolean, parent: number): string {
    const raw: string[] = [];
    while (this.at < this.lines.length) {
      const line = this.lines[this.at];
      if (line.raw.trim() && line.indent <= parent) break;
      raw.push(line.raw);
      this.at++;
    }
    const base = Math.min(...raw.filter((l) => l.trim()).map((l) => l.length - l.trimStart().length));
    const text = raw.map((l) => l.slice(base).trimEnd()).join("\n").trim();
    return fold ? text.replace(/\n+/g, (n) => (n.length === 1 ? " " : n.slice(1))) : text;
  }
}

function parse(content: string): { [key: string]: Yaml } {
  const doc = new Reader(content).read();
  // A file that is only a list, with no `rules:` key above it, is a list of rules.
  if (Array.isArray(doc)) return { rules: doc };
  return typeof doc === "object" ? doc : {};
}

const str = (v: Yaml | undefined) => (typeof v === "string" ? v : "");

/** List entries as maps. A bare `- name` or `[a, b]` entry counts as `{ id: name }`. */
function entries(v: Yaml | undefined): { [key: string]: Yaml }[] {
  if (!Array.isArray(v)) return [];
  return v
    .map((e) => (typeof e === "string" ? { id: e } : Array.isArray(e) ? {} : e) as { [key: string]: Yaml })
    .filter((e) => str(e.id));
}

export function parseStages(content: string): FactoryStage[] {
  return entries(parse(content).stages).map((e) => ({ id: str(e.id), role: str(e.role), goal: str(e.goal) }));
}

export function parseRoles(content: string): FactoryRole[] {
  const roles = parse(content).roles;
  if (typeof roles !== "object" || Array.isArray(roles)) return [];
  return Object.entries(roles).map(([id, r]) => {
    const role = typeof r === "object" && !Array.isArray(r) ? r : {};
    return { id, agent: str(role.agent), model: str(role.model) };
  });
}

export function parseScorers(content: string): FactoryScorer[] {
  return entries(parse(content).scorers).map((e) => ({ id: str(e.id), kind: str(e.kind), model: str(e.model) }));
}

export function parseRules(content: string): FactoryRule[] {
  return entries(parse(content).rules).map((e) => ({
    id: str(e.id),
    tool: Array.isArray(e.tool) ? e.tool.map(str).filter(Boolean).join(", ") : str(e.tool),
    pattern: str(e.pattern),
    message: str(e.message),
  }));
}

/** The front matter of an agent.md: which model and harness run this role. */
export function parseAgentHead(content: string): AgentHead {
  const front = content.match(/^\uFEFF?---\r?\n([\s\S]*?)\r?\n---/)?.[1] ?? "";
  const head = parse(front);
  return { model: str(head.model), harness: str(head.harness) };
}
