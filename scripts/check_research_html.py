import re
from pathlib import Path

html = Path("docs/PRODUCT_RESEARCH.html").read_text(encoding="utf-8")
print("tables:", html.count("<table>"))
print("h2:", html.count("<h2"))
print("h3:", html.count("<h3"))
print("code blocks:", html.count("<pre>"))
print("unconverted table separators:", len(re.findall(r"\|-{2,}", html)))
print("stray markdown headings:", len(re.findall(r"<p>#", html)))
print("toc links:", html.count('class="lvl'))
