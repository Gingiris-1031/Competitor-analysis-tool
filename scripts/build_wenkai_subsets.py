"""Per-page LXGW WenKai subsets for the Chinese static pages; English pages drop the font.

Download LXGWWenKai-Regular.ttf and LXGWWenKai-Medium.ttf (github.com/lxgw/LxgwWenKai releases)
into WENKAI_TTF_DIR, then run: python3 scripts/build_wenkai_subsets.py
Needs fonttools and brotli. Rerun whenever the copy of a Chinese page changes.
"""
import hashlib
import html
import os
import re
import subprocess
import sys
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "static"
TTF = Path(os.environ.get("WENKAI_TTF_DIR", Path.home() / "fonts"))
OUT = STATIC / "fonts" / "wenkai"
CDN = re.compile(r'<link href="https://cdn\.jsdelivr\.net/npm/lxgw-wenkai-webfont@[^"]+/lxgwwenkai-(?:regular|bold)\.css" rel="stylesheet"[^>]*/>')
FACES = re.compile(r'<link[^>]*id="wenkai-preload"[^>]*/>|<style id="wenkai-faces">.*?</style>', re.S)
# Pages that render report text, whose characters are unknown ahead of time: keep the CDN font, non-blocking.
DYNAMIC = {"growth-plan.html", "workspace.html", "growth-audit.html", "account.html"}
CDN_ASYNC = "".join(
    f'<link href="https://cdn.jsdelivr.net/npm/lxgw-wenkai-webfont@1.7.0/lxgwwenkai-{w}.css" rel="stylesheet" media="print" onload="this.media=\'all\'"/>'
    for w in ("regular", "bold"))
BOLD_TAGS = re.compile(r"<(h[1-6]|strong|b|button|summary|th|label)\b[^>]*>(.*?)</\1>", re.S)
BOLD_CLASS = re.compile(r'<(\w+)\b[^>]*class="[^"]*\bfont-(?:semibold|bold|extrabold)\b[^"]*"[^>]*>(.*?)</\1>', re.S)


def _strip(h: str) -> str:
    return re.sub(r"<script\b[^>]*>.*?</script>|<style\b[^>]*>.*?</style>|<!--.*?-->", "", h, flags=re.S)


def _cjk(text: str) -> set:
    return {c for c in text if ord(c) > 0x2000 and not c.isspace()}


def _chars(h: str) -> tuple[set, set]:
    body = _strip(h)
    attrs = " ".join(re.findall(r'(?:alt|title|placeholder|aria-label|content|value)="([^"]*)"', body))
    regular = _cjk(html.unescape(re.sub(r"<[^>]+>", " ", body) + " " + attrs))
    scripts = " ".join(re.findall(r"<script>(.*?)</script>", h, re.S))
    for src in re.findall(r'src="(/[^"?]+\.js)', h):
        p = STATIC / src.lstrip("/")
        if p.exists():
            scripts += p.read_text(encoding="utf-8")
    regular |= _cjk(scripts)
    bold_parts = [m[1] for m in BOLD_TAGS.findall(body)] + [m[1] for m in BOLD_CLASS.findall(body)]
    bold_parts += re.findall(r'<a\b[^>]*class="[^"]*btn[^"]*"[^>]*>(.*?)</a>', body, re.S)
    header = re.search(r"<!-- ac:header -->.*?<!-- /ac:header -->", h, re.S)
    bold = _cjk(html.unescape(re.sub(r"<[^>]+>", " ", " ".join(bold_parts) + (header.group(0) if header else ""))))
    return regular, bold


def _subset(ttf: str, chars: set, out: Path) -> str:
    txt = out.with_suffix(".txt")
    txt.write_text("".join(sorted(chars)) or "中", encoding="utf-8")
    subprocess.run(["pyftsubset", str(TTF / ttf), f"--text-file={txt}", "--flavor=woff2", f"--output-file={out}",
                    "--no-hinting", "--desubroutinize"], check=True)
    txt.unlink()
    return hashlib.sha256(out.read_bytes()).hexdigest()[:10]


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    for page in sorted(STATIC.rglob("*.html")):
        rel = page.relative_to(STATIC).as_posix()
        h = page.read_text(encoding="utf-8")
        if not CDN.search(h) and not FACES.search(h):
            continue
        zh = rel.startswith("zh/")
        leaf = rel[3:] if zh else rel
        h = FACES.sub("", h)
        first = (CDN.search(h) or re.search(r"</head>", h)).start()
        h = CDN.sub("", h)
        if leaf in DYNAMIC:
            h = h[:first] + CDN_ASYNC + h[first:]
        elif zh:
            slug = rel[:-5].replace("/", "-")
            regular, bold = _chars(h)
            faces = preload = ""
            for weight, ttf, chars in (("400", "LXGWWenKai-Regular.ttf", regular), ("700", "LXGWWenKai-Medium.ttf", bold)):
                out = OUT / f"{slug}-{weight}.woff2"
                v = _subset(ttf, chars, out)
                faces += (f"@font-face{{font-family:'LXGW WenKai';font-style:normal;font-weight:{weight};font-display:swap;"
                          f"src:url(/fonts/wenkai/{out.name}?v={v}) format('woff2')}}")
                if weight == "400":
                    preload = (f'<link as="font" crossorigin href="/fonts/wenkai/{out.name}?v={v}" '
                               f'id="wenkai-preload" rel="preload" type="font/woff2"/>')
            h = h[:first] + preload + f'<style id="wenkai-faces">{faces}</style>' + h[first:]
        page.write_text(h, encoding="utf-8")
        print(rel, "dynamic" if leaf in DYNAMIC else ("subset" if zh else "removed"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
