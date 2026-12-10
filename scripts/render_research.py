"""Render docs/PRODUCT_RESEARCH.md as one styled, readable HTML file.

No external dependencies: a small markdown converter covers the constructs
used in the report (headings, lists, tables, code, quotes, links, emphasis).
"""

from __future__ import annotations

import html
import re
import sys
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "docs" / "PRODUCT_RESEARCH.md"
TARGET = ROOT / "docs" / "PRODUCT_RESEARCH.html"


def inline(text: str) -> str:
    text = html.escape(text)
    text = re.sub(r"`([^`]+)`", r"<code>\1</code>", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', text)
    text = re.sub(r"(?<![\w*])\*([^*]+)\*(?![\w*])", r"<em>\1</em>", text)
    return text


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def is_table_separator(line: str) -> bool:
    return bool(re.match(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$", line))


def split_row(line: str) -> list[str]:
    line = line.strip().strip("|")
    return [cell.strip() for cell in line.split("|")]


def convert(markdown: str) -> tuple[str, list[tuple[str, str, int]]]:
    lines = markdown.splitlines()
    out: list[str] = []
    toc: list[tuple[str, str, int]] = []
    i = 0
    in_list: list[str] | None = None  # "ul" | "ol"

    def close_list() -> None:
        nonlocal in_list
        if in_list:
            out.append(f"</{in_list}>")
            in_list = None

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        if stripped.startswith("```"):
            close_list()
            language = stripped[3:].strip()
            code: list[str] = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code.append(lines[i])
                i += 1
            label = f' class="language-{html.escape(language)}"' if language else ""
            out.append(f"<pre><code{label}>{html.escape(chr(10).join(code))}</code></pre>")
            i += 1
            continue

        if not stripped:
            close_list()
            i += 1
            continue

        heading = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if heading:
            close_list()
            level = len(heading.group(1))
            text = heading.group(2).strip()
            anchor = slug(re.sub(r"[*`]", "", text))
            out.append(f'<h{level} id="{anchor}">{inline(text)}</h{level}>')
            if level in (2, 3):
                toc.append((anchor, re.sub(r"[*`]", "", text), level))
            i += 1
            continue

        if re.match(r"^\s*([-*_])\s*(\1\s*){2,}$", stripped):
            close_list()
            out.append("<hr />")
            i += 1
            continue

        if "|" in stripped and i + 1 < len(lines) and is_table_separator(lines[i + 1]):
            close_list()
            header = split_row(stripped)
            i += 2
            rows: list[list[str]] = []
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                rows.append(split_row(lines[i]))
                i += 1
            out.append("<div class='table-wrap'><table><thead><tr>")
            out.extend(f"<th>{inline(cell)}</th>" for cell in header)
            out.append("</tr></thead><tbody>")
            for row in rows:
                out.append("<tr>")
                out.extend(f"<td>{inline(cell)}</td>" for cell in row)
                out.append("</tr>")
            out.append("</tbody></table></div>")
            continue

        if stripped.startswith(">"):
            close_list()
            quote: list[str] = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                quote.append(lines[i].strip().lstrip(">").strip())
                i += 1
            out.append(f"<blockquote>{inline(' '.join(quote))}</blockquote>")
            continue

        bullet = re.match(r"^(\s*)[-*]\s+(.*)$", line)
        ordered = re.match(r"^(\s*)\d+[.)]\s+(.*)$", line)
        if bullet or ordered:
            kind = "ul" if bullet else "ol"
            indent = len((bullet or ordered).group(1))
            content = (bullet or ordered).group(2)
            if in_list != kind:
                close_list()
                out.append(f"<{kind}>")
                in_list = kind
            if indent >= 2:
                out.append(f"<li class='nested'>{inline(content)}</li>")
            else:
                out.append(f"<li>{inline(content)}</li>")
            i += 1
            continue

        close_list()
        paragraph: list[str] = []
        while i < len(lines) and lines[i].strip() and not re.match(
            r"^(#{1,6}\s|>|[-*]\s|\d+[.)]\s|```)", lines[i].strip()
        ) and "|" not in lines[i]:
            paragraph.append(lines[i].strip())
            i += 1
        out.append(f"<p>{inline(' '.join(paragraph))}</p>")

    close_list()
    return "\n".join(out), toc


TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>FinSight Product Research</title>
<style>
  :root {{
    --bg: #f7f7f4; --panel: #fcfcfa; --panel2: #ecece8; --line: #e2e2dd;
    --ink: #1c1e20; --muted: #5b626a; --faint: #6f767d; --brass: #8a6d2f;
    --sans: "IBM Plex Sans", "Segoe UI", system-ui, sans-serif;
    --mono: "IBM Plex Mono", Consolas, monospace;
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; background: var(--bg); color: var(--ink); font: 15px/1.7 var(--sans); }}
  .shell {{ display: grid; grid-template-columns: 260px minmax(0, 1fr); max-width: 1280px; margin: 0 auto; }}
  nav.toc {{ position: sticky; top: 0; align-self: start; max-height: 100vh; overflow-y: auto;
             padding: 40px 24px; border-right: 1px solid var(--line); font-size: 13px; }}
  nav.toc .brand {{ font-size: 17px; font-weight: 600; letter-spacing: -0.01em; margin-bottom: 4px; }}
  nav.toc .sub {{ color: var(--faint); font-size: 11px; margin-bottom: 20px; }}
  nav.toc a {{ display: block; color: var(--muted); text-decoration: none; padding: 3px 0; border-left: 2px solid transparent; padding-left: 10px; }}
  nav.toc a:hover {{ color: var(--ink); }}
  nav.toc a.lvl3 {{ padding-left: 22px; font-size: 12px; }}
  main {{ min-width: 0; padding: 48px 56px 96px; }}
  h1 {{ font-size: 28px; line-height: 1.2; margin: 0 0 8px; letter-spacing: -0.01em; }}
  h2 {{ font-size: 20px; margin: 44px 0 12px; padding-top: 20px; border-top: 1px solid var(--line); }}
  h3 {{ font-size: 16px; margin: 28px 0 8px; }}
  h4 {{ font-size: 14px; margin: 20px 0 6px; }}
  p {{ margin: 0 0 12px; max-width: 78ch; }}
  strong {{ font-weight: 600; }}
  em {{ color: var(--muted); }}
  a {{ color: var(--brass); }}
  code {{ font-family: var(--mono); font-size: 12.5px; background: var(--panel2); padding: 1px 5px; border-radius: 3px; }}
  pre {{ background: var(--panel); border: 1px solid var(--line); padding: 14px 16px; overflow-x: auto; border-radius: 4px; }}
  pre code {{ background: none; padding: 0; }}
  ul, ol {{ margin: 0 0 14px; padding-left: 22px; max-width: 78ch; }}
  li {{ margin: 3px 0; }}
  li.nested {{ list-style: none; margin-left: 18px; }}
  blockquote {{ margin: 16px 0; padding: 8px 16px; border-left: 3px solid var(--brass); color: var(--muted); background: var(--panel); }}
  hr {{ border: none; border-top: 1px solid var(--line); margin: 28px 0; }}
  .table-wrap {{ overflow-x: auto; margin: 16px 0 22px; }}
  table {{ border-collapse: collapse; width: 100%; font-size: 13.5px; background: var(--panel); }}
  th {{ text-align: left; font-weight: 500; color: var(--faint); font-size: 12px;
        padding: 8px 12px; border-bottom: 1px solid var(--brass); background: var(--panel2); white-space: nowrap; }}
  td {{ padding: 8px 12px; border-bottom: 1px solid var(--line); vertical-align: top; }}
  tr:last-child td {{ border-bottom: none; }}
  @media (max-width: 900px) {{
    .shell {{ grid-template-columns: 1fr; }}
    nav.toc {{ position: static; max-height: none; border-right: none; border-bottom: 1px solid var(--line); }}
    main {{ padding: 28px 20px 64px; }}
  }}
  @media print {{
    nav.toc {{ display: none; }}
    .shell {{ display: block; }}
    body {{ background: #fff; }}
  }}
</style>
</head>
<body>
<div class="shell">
  <nav class="toc" aria-label="Table of contents">
    <div class="brand">FinSight</div>
    <div class="sub">Product research · 2026-12-10</div>
    {toc}
  </nav>
  <main>
    {body}
  </main>
</div>
</body>
</html>
"""


def main() -> int:
    markdown = SOURCE.read_text(encoding="utf-8")
    body, toc = convert(markdown)
    toc_html = "\n".join(
        f'<a class="lvl{level}" href="#{anchor}">{html.escape(text)}</a>'
        for anchor, text, level in toc
    )
    TARGET.write_text(TEMPLATE.format(toc=toc_html, body=body), encoding="utf-8")
    print(f"wrote {TARGET} ({TARGET.stat().st_size:,} bytes)")
    webbrowser.open(TARGET.as_uri())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
