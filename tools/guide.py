import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))
import factcheck  # noqa: E402

SITE = TOOLS_DIR.parent
GUIDES = SITE / "_guides"
BRIEF = TOOLS_DIR / "guide-brief.md"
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
INDEXNOW_HOST = "tallyfoot.com"
INDEXNOW_KEY = "afcdebadf7bcc8bfa1d9f8a2f3df7721"
INDEXNOW_ENDPOINT = "https://api.indexnow.org/indexnow"
BASH_FALLBACKS = (
    Path(r"C:\Program Files\Git\bin\bash.exe"),
    Path(r"C:\Program Files\Git\usr\bin\bash.exe"),
)


def main_repo_root(repo: Path = SITE) -> Path:
    proc = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--path-format=absolute", "--git-common-dir"],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if proc.returncode == 0 and proc.stdout.strip():
        return Path(proc.stdout.strip()).resolve().parent
    return repo.resolve()


def queue_path(override: str | None = None) -> Path:
    if override:
        return Path(override).resolve()
    env = os.environ.get("TALLYFOOT_QUEUE")
    if env:
        return Path(env).resolve()
    return main_repo_root() / "marketing" / "topics" / "queue.json"


def find_cli(name: str) -> str:
    exe = shutil.which(name)
    if not exe:
        raise SystemExit(f"{name!r} CLI not found on PATH")
    return exe


def find_bash() -> str:
    exe = shutil.which("bash")
    if exe:
        return exe
    for candidate in BASH_FALLBACKS:
        if candidate.is_file():
            return str(candidate)
    raise SystemExit("bash not found on PATH or standard Git Bash locations")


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


def reserved_cts(site_root: Path = SITE) -> dict[str, Path]:
    seen: dict[str, Path] = {}
    for rel in STATIC_CT_FILES:
        p = site_root / rel
        if p.is_file():
            text = p.read_text(encoding="utf-8")
            for m in CT_ATTR.finditer(text):
                seen.setdefault(m.group(1), p.resolve())
    guides_dir = site_root / "_guides"
    if guides_dir.is_dir():
        for f in sorted(guides_dir.glob("*.md")):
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


def prose_word_count(body: str) -> int:
    return len(re.findall(r"[A-Za-z0-9']+", body_prose(body)))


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
            if re.match(r"^https://(?:www\.)?tallyfoot\.com(?:/|$)", s):
                problems.append(f"sources lists internal tallyfoot.com URL ({s}); cite external sources only")
            if "support.apple.com/en-euro/" in s:
                problems.append(f"sources uses regional /en-euro/ Apple Support URL ({s}); use canonical US/default URL")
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
    words = prose_word_count(body)
    if not MIN_WORDS <= words <= MAX_WORDS:
        problems.append(f"body is {words} words; keep it {MIN_WORDS}-{MAX_WORDS}")
    return problems


def verify_source_urls(path: Path) -> list[str]:
    problems: list[str] = []
    meta, _ = front_matter(path.read_text(encoding="utf-8"))
    for item in factcheck.fetch_sources(meta.get("sources") or []):
        if item["fetch_status"] == "error":
            problems.append(f"source error ({item['note']}): {item['url']}")
        elif item["fetch_status"] == "gated":
            print(f"     note: {item['url']} redirects automated fetches to human-verification gate")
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


def app_doc(rel: str, fetch: bool = True) -> str:
    if fetch:
        subprocess.run(["git", "-C", str(APP_REPO), "fetch", "-q", "origin", "main"], check=True)
    return subprocess.run(
        ["git", "-C", str(APP_REPO), "show", f"origin/main:{rel}"],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout


def product_facts(site_root: Path = SITE) -> str:
    listing = app_doc("docs/store/listing.md", fetch=True)
    head = listing.split("## What's New", 1)[0].strip()
    review_notes = ""
    if "## App Review notes" in listing:
        notes_part = listing.split("## App Review notes", 1)[1].split("## Copyright", 1)[0]
        idx = notes_part.find("1. Purpose and audience:")
        if idx >= 0:
            review_notes = notes_part[idx:].strip()
    overview = ""
    try:
        ov_text = app_doc("docs/OVERVIEW.md", fetch=False)
        m = re.search(r"(\*\*Platform limits\*\*.*?)(?:\n\*\*App Review|\Z)", ov_text, re.S)
        if m:
            overview = m.group(1).strip()
    except subprocess.CalledProcessError:
        pass
    support = (site_root / "support.md").read_text(encoding="utf-8").strip()
    privacy = (site_root / "privacy.md").read_text(encoding="utf-8").strip()
    parts = [
        "### App Store listing\n\n" + head,
        "### Verified app behavior (from App Review notes)\n\n" + review_notes if review_notes else "",
        "### Developer-measured platform behavior (from Tallyfoot engineering notes)\n\n" + overview if overview else "",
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


def existing_titles(site_root: Path = SITE) -> list[str]:
    titles = ["How to put a step counter on your Apple Watch face (/apple-watch-step-counter)"]
    guides_dir = site_root / "_guides"
    if guides_dir.is_dir():
        for f in sorted(guides_dir.glob("*.md")):
            try:
                titles.append(f"{front_matter(f.read_text(encoding='utf-8'))[0].get('title')} (/guides/{f.stem})")
            except ValueError:
                pass
    return titles


def run_claude_writer(prompt: str, timeout: int = 1200) -> str:
    exe = find_cli("claude")
    result = subprocess.run(
        [exe, "-p", "--output-format", "text", "--allowedTools", "WebSearch", "WebFetch"],
        input=prompt,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    if result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout).strip() or f"claude exited {result.returncode}")
    doc = extract_draft_markdown(result.stdout)
    if doc is None:
        raise RuntimeError("draft has no front matter:\n" + result.stdout.strip()[:1200])
    return doc


def build_draft_prompt(
    topic: str,
    token: str,
    today: str,
    facts: str,
    existing: list[str],
    notes: str = "",
) -> str:
    notes_block = f"\n## Editorial angle & focus notes\n\n{notes.strip()}\n" if notes.strip() else ""
    return f"""You are writing one guide page for tallyfoot.com, the site for Tallyfoot, our free step-goal app for Apple Watch and iPhone.

Topic: {topic}
{notes_block}
Follow this brief exactly:

{BRIEF.read_text(encoding="utf-8")}

## Verified Tallyfoot product facts (the only source for claims about Tallyfoot)

{facts}

## Guides that already exist (do not repeat them; link one with {{ "/path" | relative_url }} where helpful)

{chr(10).join("- " + t for t in existing)}

## Research

Use WebSearch and WebFetch now to confirm every claim about Apple Watch, iPhone, Apple Health, and any other app you name. Prefer support.apple.com and each app's own App Store page or site. Avoid citing pages behind human-verification gates when official support.apple.com pages cover the same point. Leave out anything you cannot confirm.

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


def build_revision_prompt(
    current_doc: str,
    issues: list[str],
    facts: str,
    reason: str,
) -> str:
    issue_lines = "\n".join(f"- {item}" for item in issues)
    return f"""Revise this draft guide for tallyfoot.com to fix EVERY issue listed below ({reason}).

Follow this brief strictly:

{BRIEF.read_text(encoding="utf-8")}

## Verified Tallyfoot product facts

{facts}

## Issues to fix

{issue_lines}

## Current Draft

{current_doc}

## Instructions

Use WebSearch and WebFetch only if needed to confirm a claim or replace a weak source. Narrow or delete any claim you cannot directly back up from a fetched public source or the verified Tallyfoot facts above. Keep the same `ct` and `date` front matter values.

Reply with the complete revised Markdown file and nothing else: no preamble, no code fence.
"""


def draft_and_lint(
    path: Path,
    topic: str,
    token: str,
    site_root: Path,
    facts: str,
    notes: str = "",
    timeout: int = 1200,
) -> list[str]:
    today = datetime.date.today().isoformat()
    prompt = build_draft_prompt(
        topic=topic,
        token=token,
        today=today,
        facts=facts,
        existing=existing_titles(site_root),
        notes=notes,
    )
    print(f"== drafting {path.name} with claude (web research on, no file access)", file=sys.stderr)
    doc = run_claude_writer(prompt, timeout=timeout)
    path.parent.mkdir(exist_ok=True)
    path.write_text(doc, encoding="utf-8", newline="\n")

    problems = check_file(path.resolve(), reserved_cts(site_root))
    if problems:
        print(f"== lint found {len(problems)} issue(s); running 1 automatic lint-repair pass", file=sys.stderr)
        repair_prompt = build_revision_prompt(doc, problems, facts, reason="lint failures")
        doc = run_claude_writer(repair_prompt, timeout=timeout)
        path.write_text(doc, encoding="utf-8", newline="\n")
        problems = check_file(path.resolve(), reserved_cts(site_root))
    return problems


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
    try:
        problems = draft_and_lint(
            path=path,
            topic=args.topic,
            token=token,
            site_root=SITE,
            facts=facts,
            notes=args.notes or "",
            timeout=args.timeout,
        )
    except RuntimeError as e:
        print(e)
        return 1
    print(path)
    if problems:
        print(f"FAIL {path.name}")
        for p in problems:
            print(f"     - {p}")
        return 1
    return cmd_check(argparse.Namespace(files=[str(path)], verify_sources=args.verify_sources))


def run_factcheck_file(
    path: Path,
    facts: str,
    reviewer: str = "codex",
    timeout: int = 600,
) -> tuple[dict, list[dict], str]:
    text = path.read_text(encoding="utf-8")
    meta, _ = front_matter(text)
    urls = meta.get("sources") or []
    print(f"== fetching {len(urls)} source URL(s) for adversarial fact-check", file=sys.stderr)
    fetched = factcheck.fetch_sources(urls)
    prompt = factcheck.build_factcheck_prompt(text, facts, fetched)
    print(f"== running fresh-context adversarial fact-check with {reviewer}", file=sys.stderr)
    result = factcheck.run_reviewer(prompt, reviewer=reviewer, timeout=timeout)
    report_md = factcheck.format_markdown_report(result, fetched, reviewer)
    return result, fetched, report_md


def cmd_factcheck(args: argparse.Namespace) -> int:
    path = Path(args.file).resolve()
    if not path.is_file():
        print(f"file not found: {path}")
        return 2
    facts = product_facts()
    try:
        result, fetched, report_md = run_factcheck_file(
            path=path,
            facts=facts,
            reviewer=args.reviewer,
            timeout=args.timeout,
        )
    except Exception as e:
        print(f"fact-check failed: {e}", file=sys.stderr)
        return 1
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    if args.md_out:
        Path(args.md_out).write_text(report_md, encoding="utf-8")
    print(report_md)
    return 0 if result["verdict"] == "PASS" else 1


def load_queue(qpath: Path) -> dict:
    if not qpath.is_file():
        raise SystemExit(f"topic queue not found: {qpath}")
    return json.loads(qpath.read_text(encoding="utf-8"))


def save_queue(qpath: Path, data: dict) -> None:
    qpath.parent.mkdir(parents=True, exist_ok=True)
    qpath.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def published_slugs_from_git(repo_root: Path) -> set[str]:
    proc = subprocess.run(
        ["git", "-C", str(repo_root), "ls-tree", "--name-only", "origin/main", "_guides/"],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    slugs: set[str] = set()
    if proc.returncode == 0:
        for line in proc.stdout.splitlines():
            p = Path(line.strip())
            if p.suffix == ".md":
                slugs.add(p.stem)
    return slugs


def sync_queue_data(data: dict, published_slugs: set[str]) -> bool:
    changed = False
    for item in data.get("topics", []):
        if item.get("slug") in published_slugs and item.get("status") != "published":
            item["status"] = "published"
            changed = True
    return changed


def select_next_topic(data: dict, slug: str | None = None) -> dict:
    topics = data.get("topics", [])
    if slug:
        for item in topics:
            if item.get("slug") == slug:
                return item
        raise SystemExit(f"slug {slug!r} not found in queue")
    queued = [t for t in topics if t.get("status") == "queued"]
    if not queued:
        raise SystemExit("no queued topics remaining in queue.json")
    queued.sort(key=lambda t: (t.get("priority", 999), t.get("slug", "")))
    return queued[0]


def cmd_queue(args: argparse.Namespace) -> int:
    qpath = queue_path(args.queue)
    data = load_queue(qpath)
    if args.sync:
        repo_root = main_repo_root()
        subprocess.run(["git", "-C", str(repo_root), "fetch", "-q", "origin", "main"], check=True)
        if sync_queue_data(data, published_slugs_from_git(repo_root)):
            save_queue(qpath, data)
            print(f"synced {qpath}")
    topics = sorted(data.get("topics", []), key=lambda t: (t.get("priority", 999), t.get("slug", "")))
    print(f"Queue: {qpath}")
    print(f"{'Pri':>3}  {'Status':<10}  {'Cluster':<9}  {'Fit':<7}  {'Slug':<42}  Topic")
    print("-" * 120)
    for t in topics:
        pr = f" [{t['pr_url']}]" if t.get("pr_url") else ""
        print(
            f"{t.get('priority', 0):>3}  {t.get('status', ''):<10}  {t.get('cluster', ''):<9}  "
            f"{t.get('tallyfoot_fit', ''):<7}  {t.get('slug', ''):<42}  {t.get('topic', '')}{pr}"
        )
    return 0


def verify_privacy_support_unchanged(preview_dir: Path) -> list[str]:
    problems: list[str] = []
    for name in ("privacy", "support"):
        local_file = preview_dir / f"{name}.html"
        if not local_file.is_file():
            problems.append(f"preview missing {name}.html")
            continue
        try:
            req = urllib.request.Request(f"https://tallyfoot.com/{name}", headers={"User-Agent": factcheck.UA})
            live_bytes = urllib.request.urlopen(req, timeout=15).read()
        except Exception as e:
            problems.append(f"could not fetch live https://tallyfoot.com/{name}: {e}")
            continue
        local_bytes = local_file.read_bytes()
        if live_bytes != local_bytes:
            problems.append(f"{name}.html differs from live tallyfoot.com ({len(local_bytes)} vs {len(live_bytes)} bytes)")
    return problems


def cmd_next(args: argparse.Namespace) -> int:
    repo_root = main_repo_root()
    qpath = queue_path(args.queue)
    data = load_queue(qpath)

    print("== fetching origin/main and syncing topic queue", file=sys.stderr)
    subprocess.run(["git", "-C", str(repo_root), "fetch", "-q", "origin", "main"], check=True)
    if sync_queue_data(data, published_slugs_from_git(repo_root)):
        save_queue(qpath, data)

    item = select_next_topic(data, args.slug)
    slug = item["slug"]
    topic = item["topic"]
    token = ct_for(slug, item.get("ct"))
    notes = item.get("notes") or ""
    branch = f"guide/{slug}"
    wt_dir = repo_root.parent / ".worktrees" / repo_root.name / f"guide-{slug}"

    if wt_dir.exists():
        raise SystemExit(f"worktree already exists: {wt_dir} (remove it first or pick another slug)")

    print(f"== creating worktree {wt_dir} on branch {branch} off origin/main", file=sys.stderr)
    subprocess.run(
        ["git", "-C", str(repo_root), "worktree", "add", str(wt_dir), "-b", branch, "origin/main"],
        check=True,
    )

    guide_file = wt_dir / "_guides" / f"{slug}.md"
    facts = product_facts(wt_dir)

    lint_problems = draft_and_lint(
        path=guide_file,
        topic=topic,
        token=token,
        site_root=wt_dir,
        facts=facts,
        notes=notes,
        timeout=args.timeout,
    )
    if lint_problems:
        print(f"FAIL lint after automatic repair on {guide_file.name}:")
        for p in lint_problems:
            print(f"  - {p}")
        return 1

    src_problems = verify_source_urls(guide_file)
    if src_problems:
        print(f"FAIL source URL check on {guide_file.name}:")
        for p in src_problems:
            print(f"  - {p}")
        return 1

    fc_result, fc_fetched, fc_report = run_factcheck_file(
        path=guide_file,
        facts=facts,
        reviewer=args.reviewer,
        timeout=args.fc_timeout,
    )

    revisions_used = 0
    while fc_result["verdict"] != "PASS" and revisions_used < args.max_revisions:
        revisions_used += 1
        fixes = list(fc_result.get("fixes_required") or [])
        for c in fc_result.get("claims") or []:
            if c.get("status") in ("OVERCLAIMED", "UNSUPPORTED"):
                fixes.append(f"[{c['status']}] {c['claim']} — {c['evidence']}")
        print(f"== fact-check FAIL; running revision pass {revisions_used}/{args.max_revisions}", file=sys.stderr)
        rev_prompt = build_revision_prompt(
            guide_file.read_text(encoding="utf-8"),
            fixes or ["Narrow or remove unsupported claims so every claim matches its cited source."],
            facts,
            reason=f"adversarial fact-check ({args.reviewer}) findings",
        )
        revised = run_claude_writer(rev_prompt, timeout=args.timeout)
        guide_file.write_text(revised, encoding="utf-8", newline="\n")
        lint_problems = check_file(guide_file.resolve(), reserved_cts(wt_dir))
        if lint_problems:
            repair_prompt = build_revision_prompt(revised, lint_problems, facts, reason="lint failures after revision")
            revised = run_claude_writer(repair_prompt, timeout=args.timeout)
            guide_file.write_text(revised, encoding="utf-8", newline="\n")
            lint_problems = check_file(guide_file.resolve(), reserved_cts(wt_dir))
            if lint_problems:
                print("FAIL lint after fact-check revision:")
                for p in lint_problems:
                    print(f"  - {p}")
                return 1
        fc_result, fc_fetched, fc_report = run_factcheck_file(
            path=guide_file,
            facts=facts,
            reviewer=args.reviewer,
            timeout=args.fc_timeout,
        )

    preview_summary = "Skipped (`--no-preview`)"
    if not args.no_preview:
        bash = find_bash()
        print("== running deploy.sh --build-only preview & site check", file=sys.stderr)
        prev = subprocess.run(
            [bash, str(wt_dir / "deploy.sh"), "--build-only"],
            cwd=str(wt_dir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
        )
        if prev.returncode != 0:
            print(prev.stdout)
            print(prev.stderr, file=sys.stderr)
            return 1
        checked_line = next((l.strip() for l in prev.stdout.splitlines() if l.strip().startswith("checked ")), "ok")
        ps_problems = verify_privacy_support_unchanged(wt_dir / "_preview")
        if ps_problems:
            print("FAIL DESIGN.md invariant:")
            for p in ps_problems:
                print(f"  - {p}")
            return 1
        preview_summary = f"PASS (`{checked_line}`; `privacy.html` and `support.html` byte-identical to live)"

    meta, body = front_matter(guide_file.read_text(encoding="utf-8"))
    words = prose_word_count(body)
    title = meta.get("title", topic)
    verdict = fc_result["verdict"]

    subprocess.run(["git", "-C", str(wt_dir), "add", f"_guides/{slug}.md"], check=True)
    subprocess.run(["git", "-C", str(wt_dir), "commit", "-m", f"Add guide: {title}"], check=True)

    pr_url = None
    if not args.no_pr:
        print(f"== pushing branch {branch} and opening draft PR", file=sys.stderr)
        subprocess.run(["git", "-C", str(wt_dir), "push", "-u", "origin", branch], check=True)
        gh = find_cli("gh")
        verdict_tag = "PASS" if verdict == "PASS" else "NEEDS HUMAN FIX"
        pr_title = f"Guide: {title}"
        if verdict != "PASS":
            pr_title = f"[NEEDS FIX] {pr_title}"
        pr_body = f"""## New Guide Draft

- **Target URL:** `https://tallyfoot.com/guides/{slug}`
- **Campaign token:** `ct={token}`
- **Prose word count:** {words} words
- **Lint (`guide.py check --verify-sources`):** PASS
- **Preview build (`deploy.sh --build-only`):** {preview_summary}
- **Fact-check status:** `{verdict_tag}` (revisions used: {revisions_used}/{args.max_revisions})

{fc_report}

---

### Publish after review
Run once approved (marks ready, squash-merges, deploys `tallyfoot.com`, syncs queue, and pings IndexNow):
```powershell
python -I C:\\Data\\Repos\\tallyfoot-site\\tools\\guide.py publish <PR_NUMBER>
```
"""
        pr_proc = subprocess.run(
            [gh, "pr", "create", "--draft", "--base", "main", "--head", branch, "--title", pr_title, "--body", pr_body],
            cwd=str(wt_dir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        pr_url = pr_proc.stdout.strip().splitlines()[-1].strip()
    if args.md_out:
        Path(args.md_out).write_text(fc_report, encoding="utf-8")
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(fc_result, indent=2) + "\n", encoding="utf-8")

    if not args.skip_queue_save:
        if pr_url:
            item["status"] = "pr-open"
            item["pr_url"] = pr_url
        item["last_run"] = datetime.date.today().isoformat()
        item["factcheck_verdict"] = verdict
        save_queue(qpath, data)

    print("\n" + fc_report)
    print(f"Worktree: {wt_dir}")
    print(f"Guide:    {guide_file}")
    if pr_url:
        print(f"Draft PR: {pr_url}")
    return 0 if verdict == "PASS" else 1


def build_indexnow_payload(urls: list[str], key: str = INDEXNOW_KEY, host: str = INDEXNOW_HOST) -> dict:
    clean: list[str] = []
    for u in urls:
        u = u.strip()
        if not u:
            continue
        if u.startswith("/"):
            u = f"https://{host}{u}"
        if u not in clean:
            clean.append(u)
    return {
        "host": host,
        "key": key,
        "keyLocation": f"https://{host}/{key}.txt",
        "urlList": clean,
    }


def submit_indexnow(urls: list[str], key: str = INDEXNOW_KEY, host: str = INDEXNOW_HOST) -> tuple[int, str]:
    payload = build_indexnow_payload(urls, key=key, host=host)
    if not payload["urlList"]:
        return 0, "no URLs to submit"
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        INDEXNOW_ENDPOINT,
        data=body,
        headers={"Content-Type": "application/json; charset=utf-8", "User-Agent": factcheck.UA},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, resp.read().decode("utf-8", "replace").strip()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace").strip()


def cmd_indexnow(args: argparse.Namespace) -> int:
    key_file = main_repo_root() / f"{INDEXNOW_KEY}.txt"
    if not key_file.is_file():
        print(f"IndexNow key file missing: {key_file}")
        return 1
    urls = list(args.urls)
    if not urls:
        urls = [
            f"https://{INDEXNOW_HOST}/guides/",
            f"https://{INDEXNOW_HOST}/apple-watch-step-counter",
        ]
        for f in sorted((main_repo_root() / "_guides").glob("*.md")):
            urls.append(f"https://{INDEXNOW_HOST}/guides/{f.stem}")
    status, msg = submit_indexnow(urls)
    print(f"IndexNow HTTP {status} ({len(urls)} URLs){': ' + msg if msg else ''}")
    return 0 if status in (200, 202) else 1


def extract_guide_slugs_from_pr_files(files: list[dict]) -> list[str]:
    slugs: list[str] = []
    for entry in files:
        p = Path(entry.get("path", ""))
        if len(p.parts) == 2 and p.parts[0] == "_guides" and p.suffix == ".md":
            slugs.append(p.stem)
    return slugs


def cmd_publish(args: argparse.Namespace) -> int:
    repo_root = main_repo_root()
    gh = find_cli("gh")
    repo_nwo = subprocess.check_output(
        [gh, "repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner"],
        cwd=str(repo_root),
        text=True,
        encoding="utf-8",
    ).strip()
    published_urls: list[str] = []
    worktrees_to_remove: list[Path] = []
    branches_to_delete: list[str] = []

    for pr_num in args.prs:
        view = subprocess.run(
            [gh, "pr", "view", str(pr_num), "-R", repo_nwo, "--json", "number,state,isDraft,headRefName,files,url"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        info = json.loads(view.stdout)
        slugs = extract_guide_slugs_from_pr_files(info.get("files") or [])
        head_branch = info.get("headRefName") or ""
        state = info.get("state")
        if state == "MERGED":
            print(f"PR #{pr_num} already merged ({info.get('url')})")
        elif state != "OPEN":
            raise SystemExit(f"PR #{pr_num} is {state}; cannot publish")
        else:
            if info.get("isDraft"):
                print(f"== marking PR #{pr_num} ready for review", file=sys.stderr)
                subprocess.run([gh, "pr", "ready", str(pr_num), "-R", repo_nwo], cwd=str(repo_root), check=True)
            print(f"== squash-merging PR #{pr_num}", file=sys.stderr)
            with tempfile.TemporaryDirectory(prefix="tallyfoot-merge-") as tmp:
                subprocess.run(
                    [gh, "pr", "merge", str(pr_num), "-R", repo_nwo, "--squash", "--delete-branch"],
                    cwd=tmp,
                    check=True,
                )
        for slug in slugs:
            published_urls.append(f"https://{INDEXNOW_HOST}/guides/{slug}")
            wt = repo_root.parent / ".worktrees" / repo_root.name / f"guide-{slug}"
            if wt.exists():
                worktrees_to_remove.append(wt)
        if head_branch:
            branches_to_delete.append(head_branch)

    print("== updating main checkout", file=sys.stderr)
    subprocess.run(["git", "-C", str(repo_root), "fetch", "--prune", "origin", "main"], check=True)
    subprocess.run(["git", "-C", str(repo_root), "merge", "--ff-only", "origin/main"], check=True)

    for wt in worktrees_to_remove:
        print(f"== removing merged worktree {wt}", file=sys.stderr)
        subprocess.run(["git", "-C", str(repo_root), "worktree", "remove", "--force", str(wt)], check=False)
    for br in branches_to_delete:
        subprocess.run(["git", "-C", str(repo_root), "branch", "-D", br], capture_output=True, check=False)

    qpath = queue_path(args.queue)
    if qpath.is_file():
        data = load_queue(qpath)
        if sync_queue_data(data, published_slugs_from_git(repo_root)):
            save_queue(qpath, data)
            print(f"synced {qpath}")

    if not args.no_deploy:
        bash = find_bash()
        print("== deploying tallyfoot.com via deploy.sh", file=sys.stderr)
        subprocess.run([bash, str(repo_root / "deploy.sh")], cwd=str(repo_root), check=True)

    if not args.no_indexnow and published_urls:
        urls = [f"https://{INDEXNOW_HOST}/guides/"] + published_urls
        status, msg = submit_indexnow(urls)
        print(f"IndexNow HTTP {status} ({len(urls)} URLs){': ' + msg if msg else ''}")
        if status not in (200, 202):
            print("warning: IndexNow ping did not return 200/202", file=sys.stderr)

    print("Published:", ", ".join(published_urls) if published_urls else "main")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="guide", description="Write, fact-check, and queue tallyfoot.com guides.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("new", help="scaffold an empty guide")
    p.add_argument("slug")
    p.add_argument("--title", required=True)
    p.add_argument("--ct", help="campaign token, guide-<name>, at most 30 chars")
    p.set_defaults(func=cmd_new)

    p = sub.add_parser("draft", help="have claude research and write a guide")
    p.add_argument("slug")
    p.add_argument("--topic", required=True)
    p.add_argument("--notes", help="optional editorial angle notes")
    p.add_argument("--force", action="store_true")
    p.add_argument("--ct", help="campaign token, guide-<name>, at most 30 chars")
    p.add_argument("--timeout", type=int, default=1200)
    p.add_argument("--verify-sources", action="store_true", help="HTTP-check every source URL after drafting")
    p.set_defaults(func=cmd_draft)

    p = sub.add_parser("check", help="lint guides (all of them by default)")
    p.add_argument("files", nargs="*")
    p.add_argument("--verify-sources", action="store_true", help="HTTP-check every source URL")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("factcheck", help="adversarially fact-check a guide against its fetched sources")
    p.add_argument("file", help="path to _guides/<slug>.md")
    p.add_argument("--reviewer", choices=("codex", "claude"), default="codex")
    p.add_argument("--timeout", type=int, default=600)
    p.add_argument("--json-out", help="optional path to save structured JSON verdict")
    p.add_argument("--md-out", help="optional path to save Markdown report")
    p.set_defaults(func=cmd_factcheck)

    p = sub.add_parser("queue", help="list or sync the local topic queue")
    p.add_argument("--queue", help="path to queue.json (defaults to <main-repo>/marketing/topics/queue.json)")
    p.add_argument("--sync", action="store_true", help="mark guides present on origin/main as published")
    p.set_defaults(func=cmd_queue)

    p = sub.add_parser("next", help="end-to-end: pop next queued topic, draft, fact-check, preview, open draft PR")
    p.add_argument("--slug", help="run a specific slug from queue.json instead of highest-priority queued")
    p.add_argument("--queue", help="path to queue.json")
    p.add_argument("--reviewer", choices=("codex", "claude"), default="codex")
    p.add_argument("--max-revisions", type=int, default=1)
    p.add_argument("--timeout", type=int, default=1200)
    p.add_argument("--fc-timeout", type=int, default=600)
    p.add_argument("--no-preview", action="store_true", help="skip deploy.sh --build-only preview build")
    p.add_argument("--no-pr", action="store_true", help="skip pushing branch and opening draft GitHub PR")
    p.add_argument("--skip-queue-save", action="store_true", help="do not write queue.json (safe for parallel runs)")
    p.add_argument("--md-out", help="optional path to save Markdown fact-check report")
    p.add_argument("--json-out", help="optional path to save JSON fact-check verdict")
    p.set_defaults(func=cmd_next)

    p = sub.add_parser("publish", help="merge approved guide PR(s), clean worktrees, deploy live, and ping IndexNow")
    p.add_argument("prs", nargs="+", type=int, help="GitHub PR number(s) to publish")
    p.add_argument("--queue", help="path to queue.json")
    p.add_argument("--no-deploy", action="store_true", help="skip deploy.sh")
    p.add_argument("--no-indexnow", action="store_true", help="skip IndexNow submission")
    p.set_defaults(func=cmd_publish)

    p = sub.add_parser("indexnow", help="notify Bing/Yandex/AI search engines via IndexNow")
    p.add_argument("urls", nargs="*", help="URLs or /paths to submit (defaults to /guides/ and all guides)")
    p.set_defaults(func=cmd_indexnow)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
