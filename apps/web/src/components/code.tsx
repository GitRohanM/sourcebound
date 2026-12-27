"use client";

import { useEffect, useState } from "react";
import type { ThemedToken } from "shiki/core";

async function pythonHighlighter() {
  const [{ createHighlighterCore }, { createJavaScriptRegexEngine }, theme, python] = await Promise.all([
    import("shiki/core"), import("shiki/engine/javascript"),
    import("shiki/themes/github-light.mjs"), import("shiki/langs/python.mjs"),
  ]);
  return createHighlighterCore({
    themes: [theme.default], langs: [python.default], engine: createJavaScriptRegexEngine(),
  });
}
let python: ReturnType<typeof pythonHighlighter> | undefined;

export default function Python({ code }: { code: string }) {
  const [lines, setLines] = useState<ThemedToken[][]>();
  useEffect(() => {
    let active = true;
    (python ??= pythonHighlighter()).then(highlighter => {
      if (active) setLines(highlighter.codeToTokens(code, { lang: "python", theme: "github-light" }).tokens);
    }).catch(() => { python = undefined; });
    return () => { active = false; };
  }, [code]);
  return <code>{lines ? lines.map((row, i) => <span key={i}>
    {i > 0 && "\n"}{row.map((token, j) => <span key={j} style={{ color: token.color }}>{token.content}</span>)}
  </span>) : code}</code>;
}
