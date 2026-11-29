import json
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

DOMAIN = "https://tallyfoot.com"
REF = re.compile(r'(?:href|src)="([^"#]+)"')
SRCSET = re.compile(r'srcset="([^"]+)"')
LOC = re.compile(r"<loc>([^<]+)</loc>")
JSON_LD = re.compile(r'<script type="application/ld\+json">(.*?)</script>', re.S)
CANONICAL = re.compile(r'<link rel="canonical" href="([^"]+)"')
CUSTOM_PAGES = {"/", "/press", "/apple-watch-step-counter", "/guides/"}


def resolve(root: Path, path: str) -> Path | None:
    rel = path.lstrip("/")
    target = root / rel
    candidates = [target / "index.html"] if path.endswith("/") or not rel else [target, root / f"{rel}.html"]
    return next((c for c in candidates if c.is_file()), None)


def site_path(root: Path, page: Path) -> str:
    rel = page.relative_to(root).as_posix()
    if rel.endswith("index.html"):
        return "/" + rel[: -len("index.html")]
    return "/" + rel[: -len(".html")] if rel.endswith(".html") else "/" + rel


def extract_refs(html: str) -> list[str]:
    refs = REF.findall(html)
    for srcset in SRCSET.findall(html):
        for candidate in srcset.split(","):
            url = candidate.strip().split(" ", 1)[0]
            if url:
                refs.append(url)
    return refs


def main() -> int:
    root = Path(sys.argv[1]).resolve()
    problems: list[str] = []
    pages = sorted(root.rglob("*.html"))
    if not pages:
        print(f"no html under {root}")
        return 1
    jsonld_count = 0
    for page in pages:
        base = site_path(root, page)
        base_dir = base if base.endswith("/") else base.rsplit("/", 1)[0] + "/"
        html = page.read_text(encoding="utf-8")
        for ref in extract_refs(html):
            ref = ref.replace("&amp;", "&")
            if ref.startswith(DOMAIN):
                ref = ref[len(DOMAIN):] or "/"
            elif ref.startswith(("http:", "https:", "mailto:")):
                continue
            path = urlsplit(ref).path
            if not path.startswith("/"):
                path = base_dir + (path[2:] if path.startswith("./") else path)
            if resolve(root, path) is None:
                problems.append(f"MISSING {base} -> {ref}")
        for idx, block in enumerate(JSON_LD.findall(html), 1):
            jsonld_count += 1
            try:
                json.loads(block)
            except json.JSONDecodeError as e:
                problems.append(f"BAD JSON-LD {base} block #{idx}: {e}")
        if base in CUSTOM_PAGES or base.startswith("/guides/"):
            m = CANONICAL.search(html)
            expected = DOMAIN + base
            if not m or m.group(1) != expected:
                got = m.group(1) if m else "(none)"
                problems.append(f"CANONICAL {base}: expected {expected}, got {got}")
    sitemap = root / "sitemap.xml"
    locs = LOC.findall(sitemap.read_text(encoding="utf-8")) if sitemap.is_file() else []
    if not locs:
        problems.append("MISSING sitemap.xml lists no pages")
    for loc in locs:
        path = loc[len(DOMAIN):] if loc.startswith(DOMAIN) else None
        if path is None or resolve(root, path or "/") is None:
            problems.append(f"MISSING sitemap -> {loc}")
    for line in problems:
        print(line)
    print(f"checked {len(pages)} pages, {len(locs)} sitemap entries, {jsonld_count} JSON-LD blocks, {len(problems)} problems")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
