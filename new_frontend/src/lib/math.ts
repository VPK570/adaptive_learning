/** remark-math understands $…$ and $$…$$; rewrite the \(…\) and \[…\] forms models also emit.
 *  Code spans and fenced blocks are left untouched. */
export function normalizeMath(text: string) {
  return text
    .split(/(```[\s\S]*?(?:```|$)|`[^`\n]*`)/g)
    .map((part, i) => (i % 2 === 1 ? part : part
      .replace(/\\\[([\s\S]+?)\\\]/g, (_, m: string) => `\n$$\n${m.trim()}\n$$\n`)
      .replace(/\\\(([\s\S]+?)\\\)/g, (_, m: string) => `$${m.trim()}$`)))
    .join('');
}
