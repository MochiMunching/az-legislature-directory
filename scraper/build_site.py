"""Wrap site/body.html in a full HTML document and write index.html at the repo root
(the file GitHub Pages serves). Run after editing site/body.html or anything in prompts/.

The drafting prompts in prompts/ (rules, outreach policy, SBDC messaging and the
document templates) are embedded in the page so the Advisor's document drafter
always uses the current wording."""
import json
from pathlib import Path

root = Path(__file__).resolve().parent.parent
body = (root / "site" / "body.html").read_text(encoding="utf-8")

prompts = {}
pdir = root / "prompts"
if pdir.exists():
    for f in sorted(pdir.rglob("*.md")):
        prompts[f.relative_to(pdir).as_posix()] = f.read_text(encoding="utf-8")
# Safe inside a <script> tag: no "</" can end it early.
prompt_json = json.dumps(prompts, ensure_ascii=False).replace("</", "<\\/")
prompt_tag = f'<script id="prompt-data" type="application/json">{prompt_json}</script>'

head_end = body.index("</style>") + len("</style>")
html = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
{body[:head_end]}
</head>
<body>
{prompt_tag}
{body[head_end:].strip()}
</body>
</html>
"""
(root / "index.html").write_text(html, encoding="utf-8")
print(f"wrote index.html ({len(prompts)} prompt files embedded)")
