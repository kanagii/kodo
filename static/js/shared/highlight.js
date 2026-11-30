/* ==========================================================================
   kodo — small Python syntax highlighter (no dependencies)
   location: static/js/shared/highlight.js

   Splits Python source into tokens and wraps each one in
   <span class="tok tok--TYPE">. Colors live in the theme variables
   (--syn-*) in shared/base.css; the .tok--* rules are in tracer.css.

   window.KodoHighlight.toHtml(code)   -> one HTML string
   window.KodoHighlight.toLines(code)  -> array of HTML strings, one per line
   ========================================================================== */
(function () {
  const KEYWORDS = new Set([
    "and", "as", "assert", "async", "await", "break", "class", "continue",
    "def", "del", "elif", "else", "except", "finally", "for", "from",
    "global", "if", "import", "in", "is", "lambda", "nonlocal", "not", "or",
    "pass", "raise", "return", "try", "while", "with", "yield",
  ]);
  const BOOLEANS = new Set(["True", "False"]);
  const NONE_LIKE = new Set(["None", "Ellipsis", "NotImplemented"]);
  const SELF_LIKE = new Set(["self", "cls"]);
  const BUILTINS = new Set([
    "abs", "all", "any", "ascii", "bin", "bool", "breakpoint", "bytearray",
    "bytes", "callable", "chr", "classmethod", "compile", "complex",
    "delattr", "dict", "dir", "divmod", "enumerate", "eval", "exec",
    "filter", "float", "format", "frozenset", "getattr", "globals",
    "hasattr", "hash", "help", "hex", "id", "input", "int", "isinstance",
    "issubclass", "iter", "len", "list", "locals", "map", "max", "memoryview",
    "min", "next", "object", "oct", "open", "ord", "pow", "print", "property",
    "range", "repr", "reversed", "round", "set", "setattr", "slice", "sorted",
    "staticmethod", "str", "sum", "super", "tuple", "type", "vars", "zip",
    "__import__",
  ]);

  // Order matters: the first rule that matches at the current position wins.
  const RULES = [
    ["space", /[ \t\r\n\f\v]+/y],
    ["comment", /#[^\r\n]*/y],
    // triple-quoted strings may span lines; an unclosed one runs to the end
    ["string", /(?:[rRbBuUfF]{1,2})?(?:"""[\s\S]*?(?:"""|$)|'''[\s\S]*?(?:'''|$))/y],
    // single-line strings; an unclosed one stops at the end of the line
    ["string", /(?:[rRbBuUfF]{1,2})?(?:"(?:\\.|[^"\\\r\n])*"?|'(?:\\.|[^'\\\r\n])*'?)/y],
    ["number", /(?:0[xX][0-9a-fA-F_]+|0[bB][01_]+|0[oO][0-7_]+|(?:\d[\d_]*(?:\.[\d_]*)?|\.\d[\d_]*)(?:[eE][+-]?\d[\d_]*)?[jJ]?)/y],
    ["name", /[A-Za-z_À-￿][A-Za-z0-9_À-￿]*/y],
    ["decorator", /@(?=[A-Za-z_])/y],
    ["operator", /\*\*=?|\/\/=?|<<=?|>>=?|->|:=|[-+*\/%&|^~<>!=@]=?/y],
    ["punct", /[()[\]{}:,.;\\]/y],
    ["text", /[\s\S]/y],
  ];

  function lex(code) {
    const raw = [];
    let pos = 0;
    while (pos < code.length) {
      for (const [type, re] of RULES) {
        re.lastIndex = pos;
        const m = re.exec(code);
        if (m && m[0].length) {
          raw.push({ type: type, text: m[0] });
          pos += m[0].length;
          break;
        }
      }
    }
    return raw;
  }

  function nextSignificant(tokens, i) {
    for (let j = i + 1; j < tokens.length; j++) {
      if (tokens[j].type !== "space") return tokens[j];
    }
    return null;
  }

  // Turn raw "name" tokens into keyword / function / class / builtin / ...
  function classify(tokens) {
    let prev = null;          // previous significant token
    let afterDecorator = false;
    let paramDepth = 0;       // > 0 while inside the ( ) of a def line
    let defPending = false;   // saw "def name", waiting for its "("
    let lineStart = true;     // nothing significant yet on this line

    tokens.forEach(function (tok, i) {
      if (tok.type === "space") {
        if (/[\r\n]/.test(tok.text)) lineStart = true;
        return;
      }
      if (tok.type === "comment") return;
      const firstOnLine = lineStart;
      lineStart = false;

      if (tok.type === "punct") {
        if (tok.text === "(" && defPending) { paramDepth = 1; defPending = false; }
        else if (paramDepth && (tok.text === "(" || tok.text === "[" || tok.text === "{")) paramDepth++;
        else if (paramDepth && (tok.text === ")" || tok.text === "]" || tok.text === "}")) paramDepth--;
      }

      if (tok.type === "decorator") {
        if (firstOnLine) afterDecorator = true;
        else tok.type = "operator";   // a @ b is matrix multiplication
        prev = tok;
        return;
      }

      if (tok.type === "name") {
        const word = tok.text;
        const next = nextSignificant(tokens, i);
        const called = next && next.text === "(";
        const prevText = prev ? prev.text : "";

        if (afterDecorator) tok.type = "decorator";
        else if (KEYWORDS.has(word) && prevText !== ".") tok.type = "keyword";
        else if (BOOLEANS.has(word)) tok.type = "bool";
        else if (NONE_LIKE.has(word)) tok.type = "none";
        else if (prevText === "def") { tok.type = "function"; defPending = true; }
        else if (prevText === "class") tok.type = "class";
        else if (SELF_LIKE.has(word)) tok.type = "self";
        else if (paramDepth === 1 && /^(\(|,|\*|\*\*)$/.test(prevText)) tok.type = "param";
        else if (prevText === "." && !called) tok.type = "property";
        else if (called && BUILTINS.has(word) && prevText !== ".") tok.type = "builtin";
        else if (called && /^[A-Z]/.test(word) && /[a-z]/.test(word)) tok.type = "class";
        else if (called) tok.type = "function";
        else if (/^[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]*)*$/.test(word)) tok.type = "class";
        else tok.type = "variable";

        afterDecorator = afterDecorator && next && next.text === ".";
      }
      prev = tok;
    });
    return tokens;
  }

  function escapeHtml(s) {
    return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  }

  function wrap(tok, text) {
    if (tok.type === "space" || tok.type === "text") return escapeHtml(text);
    return '<span class="tok tok--' + tok.type + '">' + escapeHtml(text) + "</span>";
  }

  function tokenize(code) {
    return classify(lex(code || ""));
  }

  function toHtml(code) {
    return tokenize(code).map(function (t) { return wrap(t, t.text); }).join("");
  }

  // One HTML string per source line. A token that spans lines (a
  // triple-quoted string) is split so every line closes its own spans.
  function toLines(code) {
    const lines = [""];
    tokenize(code).forEach(function (t) {
      const parts = t.text.split(/\r\n|\r|\n/);
      parts.forEach(function (part, k) {
        if (k > 0) lines.push("");
        if (part) lines[lines.length - 1] += wrap(t, part);
      });
    });
    return lines;
  }

  window.KodoHighlight = { tokenize: tokenize, toHtml: toHtml, toLines: toLines };
})();
