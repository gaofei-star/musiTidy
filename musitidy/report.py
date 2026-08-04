"""Self-contained HTML report generation (dark, print-friendly).

One file, no assets — safe to open from NAS/SMB and to attach to issues.
"""
from __future__ import annotations

import html as _html

_CSS = """
body{font-family:-apple-system,'Segoe UI',Roboto,'PingFang SC',sans-serif;
background:#0f1115;color:#e6e6e6;padding:28px;line-height:1.6}
h1{color:#7fd1ff;border-bottom:1px solid #2a2f3a;padding-bottom:8px}
h2{color:#9fd8ff;margin-top:26px}
h3{color:#c9d4e0}
.card{background:#1a1d24;border:1px solid #2a2f3a;border-radius:10px;
padding:16px 18px;margin:12px 0}
.k{color:#9aa4b2;font-size:13px}.big{font-size:28px;color:#7fd1ff;font-weight:700}
table{border-collapse:collapse;width:100%;font-size:13px}
td,th{border-bottom:1px solid #2a2f3a;padding:5px 8px;text-align:left;word-break:break-all}
th{color:#9aa4b2;font-weight:600}
.warn{color:#ffb454}.ok{color:#7ee787}.bad{color:#ff7b72}
code{background:#222632;padding:1px 6px;border-radius:4px}
"""


def _esc(x):
    return _html.escape(str(x))


def render(title: str, cards: list, tables: dict | None = None,
           notes: list | None = None) -> str:
    """cards: list of (k, v) stats; tables: {heading: (cols, rows)};
    notes: list of strings rendered as bullet points."""
    out = [f"<!DOCTYPE html><html><head><meta charset=utf-8>"
           f"<title>{_esc(title)}</title><style>{_CSS}</style></head><body>",
           f"<h1>{_esc(title)}</h1>"]
    if cards:
        out.append('<div class="card">')
        for k, v in cards:
            out.append(f'<div class="k">{_esc(k)}</div><div class="big">'
                       f'{_esc(v)}</div>')
        out.append("</div>")
    for heading, (cols, rows) in (tables or {}).items():
        out.append(f"<h2>{_esc(heading)}</h2><div class='card'><table>"
                   f"<tr>{''.join(f'<th>{_esc(c)}</th>' for c in cols)}</tr>")
        for r in rows[:500]:
            out.append("<tr>" + "".join(f"<td>{_esc(c)}</td>" for c in r) + "</tr>")
        if len(rows) > 500:
            out.append(f"<tr><td colspan={len(cols)} class='k'>… "
                       f"另有 {len(rows) - 500} 行已省略</td></tr>")
        out.append("</table></div>")
    if notes:
        out.append("<div class='card'><ul>")
        out += [f"<li>{n}</li>" for n in notes]
        out.append("</ul></div>")
    out.append("</body></html>")
    return "\n".join(out)


def write(path: str, html_str: str):
    with open(path, "w", encoding="utf-8") as f:
        f.write(html_str)
    return path
