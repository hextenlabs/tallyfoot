import argparse
import datetime
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

SITE = Path(__file__).resolve().parent.parent
GUIDES = SITE / "_guides"
BRIEF = Path(__file__).resolve().parent / "guide-brief.md"
APP_REPO = Path(os.environ.get("TALLYFOOT_APP_REPO", r"C:\Data\Repos\Tallyfoot"))
SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
FRONT = re.compile(r"\A---\n(.*?)\n---\n(.*)\Z", re.S)
HYPE = re.compile(
    r"\b(revolutionary|game[- ]changer|ultimate|best-in-class|seamless(ly)?|effortless(ly)?|"
    r"unlock|supercharge|elevate|delve|must-have|cutting-edge|world-class|amazing|incredible)\b",
    re.I,
)
ROBOTIC_SELF_REF = re.compile(r"\b(its|the)\s+app\s+store\s+listing\s+says\b", re.I)
EMOJI = re.compile("[\u2600-\u27bf\U0001f000-\U0001faff]")
INLINE_HTTPS = re.compile(r"\]\((https://[^)\s]+)\)")
MD_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")
LIQUID_TAG = re.compile(r"\{\{.*?\}\}|\{%.*?%\}")
CT_ATTR = re.compile(r"(?:\bct=|^\s*ct:\s*)([a-z0-9-]+)", re.M)
YAML_UNSAFE_START = ("- ", "? ", ": ", "[", "{", ">", "|", "*", "&", "!", "%", "@", "`", ",", "#")
MIN_WORDS, MAX_WORDS = 500, 1500
MAX_TITLE_LEN = 70
MAX_TALLYFOOT_MENTIONS = 2
STATIC_CT_FILES = ("index.html", "press.html", "apple-watch-step-counter.html", "guides/index.html")


def parse_yaml_scalar(raw: str, key: str) -> str:
    if not raw:
        return ""
    if raw[0] == '"':
        if len(raw) < 2 or not raw.endswith('"'):
            raise ValueError(f"{key}: unterminated double-quoted YAML value")
        inner = raw[1:-1]
        out: list[str] = []
        i = 0
        while i < len(inner):
            ch = inner[i]
            if ch == "\\":
                if i + 1 >= len(inner):
                    raise ValueError(f"{key}: trailing backslash in quoted YAML value")
                nxt = inner[i + 1]
                escapes = {'"': '"', "\\": "\\", "n": "\n", "t": "\t", "/": "/"}
                if nxt not in escapes:
                    raise ValueError(f"{key}: unsupported escape \\{nxt} in quoted YAML value")
                out.append(escapes[nxt])
                i += 2
            elif ch == '"':
                raise ValueError(f"{key}: unescaped double quote inside double-quoted YAML value")
            else:
                out.append(ch)
                i += 1
        return "".join(out)
    if raw[0] == "'":
        if len(raw) < 2 or not raw.endswith("'"):
            raise ValueError(f"{key}: unterminated single-quoted YAML value")
        inner = raw[1:-1]
        if re.search(r"(?<!')'(?!')", inner):
            raise ValueError(f"{key}: unescaped single quote inside single-quoted YAML value")
        return inner.replace("''", "'")
    if any(raw.startswith(p) for p in YAML_UNSAFE_START):
        raise ValueError(f"{key}: unquoted YAML value starts with indicator character; wrap in double quotes")
    if ": " in raw or raw.endswith(":"):
        raise ValueError(f"{key}: unquoted YAML value contains ':' which breaks Jekyll; wrap in double quotes")
    if " #" in raw:
        raise ValueError(f"{key}: unquoted YAML value contains ' #' (YAML comment); wrap in double quotes")
    if '"' in raw:
        raise ValueError(f"{key}: unquoted YAML value contains a double quote; wrap and escape it")
    return raw


def yaml_scalar(value: str) -> str:
    needs_quotes = (
        not value
        or value != value.strip()
        or any(value.startswith(p) for p in YAML_UNSAFE_START)
        or ": " in value
        or value.endswith(":")
        or " #" in value
        or '"' in value
        or "'" in value
    )
    if not needs_quotes:
        return value
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def front_matter(text: str) -> tuple[dict, str]:
    m = FRONT.match(text.replace("\r\n", "\n"))
    if not m:
        raise ValueError("no front matter block")
    meta: dict = {}
    key = None
    for raw_line in m.group(1).split("\n"):
        if not raw_line.strip() or raw_line.lstrip().startswith("#"):
            continue
        list_match = re.match(r"^\s*-\s+(.*)$", raw_line)
        if list_match and key:
            item = parse_yaml_scalar(list_match.group(1).strip(), f"{key}[]")
            if not isinstance(meta.get(key), list):
                raise ValueError(f"{key}: unexpected list item under scalar key")
            meta[key].append(item)
        elif ":" in raw_line and not raw_line.startswith(" "):
            key, _, value = raw_line.partition(":")
            key = key.strip()
            value = value.strip()
            meta[key] = parse_yaml_scalar(value, key) if value else []
        else:
            raise ValueError(f"unsupported or malformed front matter line: {raw_line!r}")
    return meta, m.group(2)


def reserved_cts() -> dict[str, Path]:
    seen: dict[str, Path] = {}
    for rel in STATIC_CT_FILES:
        p = SITE / rel
        if p.is_file():
            text = p.read_text(encoding="utf-8")
            for m in CT_ATTR.finditer(text):
                seen.setdefault(m.group(1), p.resolve())
    for f in sorted(GUIDES.glob("*.md")):
        try:
            meta, _ = front_matter(f.read_text(encoding="utf-8"))
            if isinstance(meta.get("ct"), str) and meta["ct"]:
                seen.setdefault(meta["ct"], f.resolve())
        except ValueError:
            pass
    return seen


def body_prose(body: str) -> str:
    text = MD_LINK.sub(r"\1", body)
    text = LIQUID_TAG.sub("", text)
    return text


def check_file(path: Path, seen_ct: dict[str, Path]) -> list[str]:
    problems: list[str] = []
    try:
        meta, body = front_matter(path.read_text(encoding="utf-8"))
    except ValueError as e:
        return [str(e)]
    slug = path.stem
    if not SLUG.match(slug):
        problems.append(f"file name {slug!r} is not a lowercase-hyphen slug")
    if meta.get("layout") != "guide":
        problems.append("layout must be guide")
    for key in ("title", "description", "lede", "ct", "date"):
        if not isinstance(meta.get(key), str) or not meta.get(key):
            problems.append(f"missing {key}")
    title = meta.get("title") if isinstance(meta.get("title"), str) else ""
    if title and len(title) > MAX_TITLE_LEN:
        problems.append(f"title is {len(title)} chars; keep it at most {MAX_TITLE_LEN}")
    desc = meta.get("description") if isinstance(meta.get("description"), str) else ""
    if desc and not 50 <= len(desc) <= 160:
        problems.append(f"description is {len(desc)} chars; keep it 50-160")
    ct = meta.get("ct") if isinstance(meta.get("ct"), str) else ""
    if ct:
        if not re.fullmatch(r"guide-[a-z0-9-]+", ct) or len(ct) > 30:
            problems.append(f"ct {ct!r} must match guide-[a-z0-9-]+ and be at most 30 chars")
        if ct in seen_ct and seen_ct[ct] != path:
            problems.append(f"ct {ct!r} is also used by {seen_ct[ct].name}")
        seen_ct[ct] = path
    pub_date = None
    try:
        pub_date = datetime.date.fromisoformat(str(meta.get("date", "")))
    except ValueError:
        problems.append("date must be YYYY-MM-DD")
    if "updated" in meta:
        try:
            upd_date = datetime.date.fromisoformat(str(meta["updated"]))
            if pub_date and upd_date < pub_date:
                problems.append("updated date cannot be earlier than date")
        except ValueError:
            problems.append("updated must be YYYY-MM-DD")
    sources = meta.get("sources")
    valid_sources = (
        isinstance(sources, list)
        and bool(sources)
        and all(isinstance(s, str) and re.fullmatch(r"https://[^\s/]+\.[^\s/]+\S*", s) for s in sources)
    )
    if not valid_sources:
        problems.append("sources must list at least one https URL")
    else:
        for s in sources:
            if "/tutorials/data/documentation/" in s and s.endswith(".json"):
                problems.append(f"sources uses internal DocC json endpoint ({s}); use public doc URL")
        source_set = set(sources)
        for url in INLINE_HTTPS.findall(body):
            if "apps.apple.com" in url:
                continue
            if url not in source_set:
                problems.append(f"inline link not listed in sources: {url}")
    if "STORE_URL" not in body:
        problems.append("body never links Tallyfoot as [Tallyfoot](STORE_URL)")
    if "apps.apple.com" in body:
        problems.append("body hard-codes an App Store link; use STORE_URL")
    if re.search(r"\]\(/", body):
        problems.append("body links a bare /path; use {{ \"/path\" | relative_url }}")
    if re.search(r"^# ", body, re.M):
        problems.append("body has a # heading; the page prints the title")
    if re.search(r"^```", body, re.M):
        problems.append("body contains a fenced code block (possible leftover draft fence)")
    if "!" in re.sub(r"!\[", "", body):
        problems.append("body has an exclamation mark")
    prose = body_prose(body)
    if ROBOTIC_SELF_REF.search(prose):
        problems.append("body says 'App Store listing says'; write in Tallyfoot's own voice")
    tf_mentions = len(re.findall(r"\btallyfoot\b", prose, re.I))
    if tf_mentions > MAX_TALLYFOOT_MENTIONS:
        problems.append(f"body mentions Tallyfoot {tf_mentions} times; keep it to at most {MAX_TALLYFOOT_MENTIONS}")
    for word in sorted({m.group(0).lower() for m in HYPE.finditer(prose)}):
        problems.append(f"hype word: {word}")
    if EMOJI.search(prose):
        problems.append("body has an emoji")
    words = len(re.findall(r"[A-Za-z0-9']+", prose))
    if not MIN_WORDS <= words <= MAX_WORDS:
        problems.append(f"body is {words} words; keep it {MIN_WORDS}-{MAX_WORDS}")
    return problems


def verify_source_urls(path: Path) -> list[str]:
    problems: list[str] = []
    meta, _ = front_matter(path.read_text(encoding="utf-8"))
    for url in meta.get("sources") or []:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                final = r.geturl()
                if r.status >= 400:
                    problems.append(f"source HTTP {r.status}: {url}")
                elif "verify-human" in final:
                    print(f"     note: {url} redirects automated fetches to human-verification gate")
        except urllib.error.HTTPError as e:
            problems.append(f"source HTTP {e.code}: {url}")
        except Exception as e:
            problems.append(f"source error ({type(e).__name__}): {url}")
    return problems


def cmd_check(args: argparse.Namespace) -> int:
    files = [Path(p) for p in args.files] or sorted(GUIDES.glob("*.md"))
    if not files:
        print("no guides to check")
        return 1
    seen = reserved_cts()
    failed = 0
    for f in files:
        resolved = f.resolve()
        problems = check_file(resolved, seen)
        if not problems and getattr(args, "verify_sources", False):
            problems.extend(verify_source_urls(resolved))
        print(f"{'FAIL' if problems else 'ok  '} {f.name}")
        for p in problems:
            print(f"     - {p}")
        failed += bool(problems)
    return 1 if failed else 0


def ct_for(slug: str, ct: str | None = None) -> str:
    if ct:
        return ct
    token = "guide-" + slug
    if len(token) > 30:
        raise SystemExit(f"{token!r} is over 30 chars; pass --ct guide-<short-name>")
    return token


def scaffold(slug: str, title: str, ct: str | None) -> str:
    return (
        "---\n"
        "layout: guide\n"
        f"title: {yaml_scalar(title)}\n"
        "description: \n"
        "lede: \n"
        f"ct: {ct_for(slug, ct)}\n"
        f"date: {datetime.date.today().isoformat()}\n"
        "sources:\n"
        "  - https://\n"
        "---\n"
        "## \n\n"
        "[Tallyfoot](STORE_URL)\n"
    )


def cmd_new(args: argparse.Namespace) -> int:
    if not SLUG.match(args.slug):
        print(f"slug {args.slug!r} must be lowercase words joined by hyphens")
        return 2
    path = GUIDES / f"{args.slug}.md"
    if path.exists():
        print(f"{path} already exists")
        return 1
    GUIDES.mkdir(exist_ok=True)
    path.write_text(scaffold(args.slug, args.title, args.ct), encoding="utf-8", newline="\n")
    print(path)
    return 0


def app_doc(rel: str) -> str:
    subprocess.run(["git", "-C", str(APP_REPO), "fetch", "-q", "origin", "main"], check=True)
    return subprocess.run(
        ["git", "-C", str(APP_REPO), "show", f"origin/main:{rel}"],
        check=True, capture_output=True, text=True, encoding="utf-8",
    ).stdout


def product_facts() -> str:
    listing = app_doc("docs/store/listing.md")
    head = listing.split("## What's New", 1)[0].strip()
    review_notes = ""
    if "## App Review notes" in listing:
        notes_part = listing.split("## App Review notes", 1)[1].split("## Copyright", 1)[0]
        idx = notes_part.find("1. Purpose and audience:")
        if idx >= 0:
            review_notes = notes_part[idx:].strip()
    support = (SITE / "support.md").read_text(encoding="utf-8").strip()
    privacy = (SITE / "privacy.md").read_text(encoding="utf-8").strip()
    parts = [
        "### App Store listing\n\n" + head,
        "### Verified app behavior (from App Review notes)\n\n" + review_notes if review_notes else "",
        "### Support page facts\n\n" + support,
        "### Privacy policy facts\n\n" + privacy,
    ]
    return "\n\n".join(p for p in parts if p)


def extract_draft_markdown(raw: str) -> str | None:
    text = raw.replace("\r\n", "\n").strip()
    start = text.find("---\nlayout: guide")
    if start < 0:
        return None
    doc = text[start:].strip()
    doc = re.sub(r"\n+```\s*$", "", doc)
    return doc + "\n"


def existing_titles() -> list[str]:
    titles = ["How to put a step counter on your Apple Watch face (/apple-watch-step-counter)"]
    for f in sorted(GUIDES.glob("*.md")):
        try:
            titles.append(f"{front_matter(f.read_text(encoding='utf-8'))[0].get('title')} (/guides/{f.stem})")
        except ValueError:
            pass
    return titles


def cmd_draft(args: argparse.Namespace) -> int:
    if not SLUG.match(args.slug):
        print(f"slug {args.slug!r} must be lowercase words joined by hyphens")
        return 2
    path = GUIDES / f"{args.slug}.md"
    if path.exists() and not args.force:
        print(f"{path} already exists; pass --force to replace it")
        return 1
    token = ct_for(args.slug, args.ct)
    seen = reserved_cts()
    if token in seen and seen[token] != path.resolve():
        print(f"ct {token!r} is already used by {seen[token].name}; pass --ct guide-<other>")
        return 2
    facts = product_facts()
    today = datetime.date.today().isoformat()
    prompt = f"""You are writing one guide page for tallyfoot.com, the site for Tallyfoot, our free step-goal app for Apple Watch and iPhone.

Topic: {args.topic}

Follow this brief exactly:

{BRIEF.read_text(encoding="utf-8")}

## Verified Tallyfoot product facts (the only source for claims about Tallyfoot)

{facts}

## Guides that already exist (do not repeat them; link one with {{ "/path" | relative_url }} where helpful)

{chr(10).join("- " + t for t in existing_titles())}

## Research

Use WebSearch and WebFetch now to confirm every claim about Apple Watch, iPhone, Apple Health, and any other app you name. Prefer support.apple.com and each app's own App Store page or site. Leave out anything you cannot confirm.

## Output

Reply with the finished Markdown file and nothing else: no preamble, no code fence. It must start with this front matter, filled in (wrap any value containing ': ' or '#' in YAML double quotes):

---
layout: guide
title: <the question, phrased as a search would phrase it, under 65 characters>
description: <50-160 characters>
lede: <one or two sentences that answer the question>
ct: {token}
date: {today}
sources:
  - <each public https URL you fetched and relied on, one per line>
---
"""
    print(f"== drafting {path.name} with claude (web research on, no file access)", file=sys.stderr)
    result = subprocess.run(
        ["claude", "-p", "--output-format", "text", "--allowedTools", "WebSearch", "WebFetch"],
        input=prompt, capture_output=True, text=True, encoding="utf-8", timeout=args.timeout,
    )
    if result.returncode != 0:
        print(result.stderr or result.stdout)
        return result.returncode
    doc = extract_draft_markdown(result.stdout)
    if doc is None:
        print("draft has no front matter; raw output follows\n")
        print(result.stdout.strip())
        return 1
    GUIDES.mkdir(exist_ok=True)
    path.write_text(doc, encoding="utf-8", newline="\n")
    print(path)
    return cmd_check(argparse.Namespace(files=[str(path)], verify_sources=args.verify_sources))


def main() -> int:
    parser = argparse.ArgumentParser(prog="guide", description="Write and check tallyfoot.com guides.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("new", help="scaffold an empty guide")
    p.add_argument("slug")
    p.add_argument("--title", required=True)
    p.add_argument("--ct", help="campaign token, guide-<name>, at most 30 chars")
    p.set_defaults(func=cmd_new)
    p = sub.add_parser("draft", help="have claude research and write a guide")
    p.add_argument("slug")
    p.add_argument("--topic", required=True)
    p.add_argument("--force", action="store_true")
    p.add_argument("--ct", help="campaign token, guide-<name>, at most 30 chars")
    p.add_argument("--timeout", type=int, default=1200)
    p.add_argument("--verify-sources", action="store_true", help="HTTP-check every source URL after drafting")
    p.set_defaults(func=cmd_draft)
    p = sub.add_parser("check", help="lint guides (all of them by default)")
    p.add_argument("files", nargs="*")
    p.add_argument("--verify-sources", action="store_true", help="HTTP-check every source URL")
    p.set_defaults(func=cmd_check)
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
