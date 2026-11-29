import html
from html.parser import HTMLParser
import json
import re
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

MAX_SOURCE_CHARS = 18000
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
GATE_HINTS = ("verify-human", "captcha", "cf-challenge", "challenge-platform", "/cdn-cgi/challenge")

FACTCHECK_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["verdict", "summary", "claims", "fixes_required"],
    "properties": {
        "verdict": {"type": "string", "enum": ["PASS", "FAIL"]},
        "summary": {"type": "string"},
        "claims": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["claim", "status", "source", "evidence"],
                "properties": {
                    "claim": {"type": "string"},
                    "status": {
                        "type": "string",
                        "enum": ["VERIFIED", "OVERCLAIMED", "UNSUPPORTED", "NEEDS_MANUAL_CHECK"],
                    },
                    "source": {"type": "string"},
                    "evidence": {"type": "string"},
                },
            },
        },
        "fixes_required": {
            "type": "array",
            "items": {"type": "string"},
        },
    },
}


class _TextExtractor(HTMLParser):
    SKIP_TAGS = {"script", "style", "noscript", "svg", "nav", "footer", "header"}
    BLOCK_TAGS = {"p", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "div", "section", "article", "br", "dt", "dd"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in self.SKIP_TAGS:
            self._skip_depth += 1
        elif self._skip_depth == 0 and t in self.BLOCK_TAGS:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self.SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        elif self._skip_depth == 0 and t in self.BLOCK_TAGS:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            self._parts.append(data)

    def text(self) -> str:
        raw = "".join(self._parts)
        lines = [re.sub(r"\s+", " ", line).strip() for line in raw.splitlines()]
        cleaned = [line for line in lines if line]
        return "\n".join(cleaned)


def html_to_text(raw_html: str) -> str:
    body = raw_html
    for tag in ("article", "main"):
        m = re.search(rf"<{tag}\b[^>]*>(.*?)</{tag}>", raw_html, re.S | re.I)
        if m and len(m.group(1)) > 400:
            body = m.group(1)
            break
    h1_match = re.search(r"<h1\b", body, re.I)
    if h1_match and len(body) - h1_match.start() > 400:
        body = body[h1_match.start() :]
    parser = _TextExtractor()
    parser.feed(body)
    parser.close()
    text = parser.text()
    if len(text) < 300 and body is not raw_html:
        fallback = _TextExtractor()
        fallback.feed(raw_html)
        fallback.close()
        text = fallback.text()
    return html.unescape(text)


def fetch_source(url: str, timeout: int = 15) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            final_url = resp.geturl()
            http_status = resp.status
            content_type = resp.headers.get("Content-Type", "")
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return {
            "url": url,
            "final_url": url,
            "http_status": e.code,
            "fetch_status": "error",
            "note": f"HTTP {e.code}",
            "text": "",
        }
    except Exception as e:
        return {
            "url": url,
            "final_url": url,
            "http_status": 0,
            "fetch_status": "error",
            "note": f"{type(e).__name__}: {e}",
            "text": "",
        }

    low_final = final_url.lower()
    if any(h in low_final for h in GATE_HINTS):
        return {
            "url": url,
            "final_url": final_url,
            "http_status": http_status,
            "fetch_status": "gated",
            "note": f"Redirected to human-verification gate ({final_url})",
            "text": "",
        }

    if "json" in content_type.lower():
        text = raw.strip()
    else:
        text = html_to_text(raw)

    if len(text) < 250:
        return {
            "url": url,
            "final_url": final_url,
            "http_status": http_status,
            "fetch_status": "thin",
            "note": f"Only {len(text)} chars extracted (likely JS-rendered page); requires manual check",
            "text": text,
        }

    truncated = len(text) > MAX_SOURCE_CHARS
    return {
        "url": url,
        "final_url": final_url,
        "http_status": http_status,
        "fetch_status": "ok",
        "note": f"{len(text)} chars fetched" + (" (truncated)" if truncated else ""),
        "text": text[:MAX_SOURCE_CHARS],
    }


def fetch_sources(urls: list[str]) -> list[dict]:
    return [fetch_source(u) for u in urls]


def build_factcheck_prompt(guide_text: str, product_facts: str, fetched: list[dict]) -> str:
    source_blocks: list[str] = []
    for i, item in enumerate(fetched, 1):
        header = (
            f"### Source {i}: {item['url']}\n"
            f"Status: {item['fetch_status']} (HTTP {item['http_status']}; {item['note']})"
        )
        if item["text"]:
            source_blocks.append(f"{header}\n\n{item['text']}")
        else:
            source_blocks.append(f"{header}\n\n(No source text available — mark claims relying exclusively on this source as NEEDS_MANUAL_CHECK.)")

    sources_section = "\n\n---\n\n".join(source_blocks)
    return f"""You are an adversarial, fresh-context fact-checker reviewing a draft guide for tallyfoot.com.
Your job is to try to REFUTE every factual claim in the draft using ONLY the raw source texts and verified Tallyfoot product facts supplied below. Do not rely on memory or outside assumptions.

## Rules
1. List every substantive factual claim in the draft: Apple Watch / watchOS / iOS / Apple Health capabilities, hardware model requirements, UI navigation paths, third-party app features/pricing, and Tallyfoot features/behavior.
2. Template syntax note: `[Tallyfoot](STORE_URL)` is a Jekyll build-time token replaced by `_layouts/guide.html` with Tallyfoot's App Store URL (`https://apps.apple.com/app/apple-store/id6830231859?...`), and `{{ "/path" | relative_url }}` is a Jekyll internal link. Do NOT flag `STORE_URL` or Liquid `relative_url` links as unsupported placeholders or broken URLs.
3. Check each claim against the fetched source text and verified Tallyfoot product facts below:
   - VERIFIED: supported by a provided source or verified Tallyfoot fact. Quote or pinpoint the backing text in `evidence`.
   - OVERCLAIMED: substantively goes beyond what the cited source says (e.g., states a narrower fact as universal, invents UI steps or numbers, misstates hardware/OS scope, or claims a feature/behavior not confirmed in the text). Do NOT fail a guide for harmless prose conventions, HTML formatting lost in plain-text extraction, or omitting unrelated edge-case footnotes (e.g., wheelchair Roll ring when discussing Steps).
   - UNSUPPORTED: makes a substantive factual claim with no support in any provided source or Tallyfoot fact.
   - NEEDS_MANUAL_CHECK: relies on a source whose fetch status is `gated`, `thin`, or `error`, so automated text could not verify it.
4. Also check the front matter (`title`, `description`, `lede`) for factual claims — not just the body.
5. Set `verdict` to `"PASS"` ONLY if there are ZERO `OVERCLAIMED` and ZERO `UNSUPPORTED` claims. (`NEEDS_MANUAL_CHECK` alone does not force `FAIL`, but must be surfaced clearly in `summary`.)
6. If `verdict` is `"FAIL"`, list concrete, surgical edits in `fixes_required` so the writer can narrow or remove every unverified claim while keeping natural, non-repetitive prose.

## Draft Guide Under Review

{guide_text}

## Verified Tallyfoot Product Facts

{product_facts}

## Raw Fetched Source Texts

{sources_section}

## Output Format

Reply with ONLY a valid JSON object matching this exact structure (no markdown fences, no extra text):
{{
  "verdict": "PASS" | "FAIL",
  "summary": "<1-2 plain sentences summarizing verification status and any manual checks needed>",
  "claims": [
    {{
      "claim": "<specific factual claim from the draft>",
      "status": "VERIFIED" | "OVERCLAIMED" | "UNSUPPORTED" | "NEEDS_MANUAL_CHECK",
      "source": "<exact source URL or 'Tallyfoot product facts' or 'none'>",
      "evidence": "<short verbatim quote or exact mismatch explanation>"
    }}
  ],
  "fixes_required": ["<specific correction needed, empty list if PASS>"]
}}
"""


def parse_json_response(raw: str) -> dict:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"\A```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```\Z", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("reviewer response contained no JSON object")
    data = json.loads(text[start : end + 1])
    if data.get("verdict") not in ("PASS", "FAIL"):
        raise ValueError(f"invalid verdict: {data.get('verdict')!r}")
    if not isinstance(data.get("claims"), list):
        raise ValueError("reviewer JSON missing 'claims' list")
    if not isinstance(data.get("fixes_required"), list):
        data["fixes_required"] = []
    if not isinstance(data.get("summary"), str):
        data["summary"] = ""
    bad_claims = [c for c in data["claims"] if c.get("status") in ("OVERCLAIMED", "UNSUPPORTED")]
    if bad_claims and data["verdict"] == "PASS":
        data["verdict"] = "FAIL"
    return data


def _resolve_cli(name: str) -> str:
    exe = shutil.which(name)
    if not exe:
        raise RuntimeError(f"{name!r} CLI not found on PATH")
    return exe


def run_reviewer(prompt: str, reviewer: str = "codex", timeout: int = 600) -> dict:
    if reviewer == "codex":
        exe = _resolve_cli("codex")
        with tempfile.TemporaryDirectory(prefix="tallyfoot-fc-") as tmp:
            tmp_path = Path(tmp)
            schema_file = tmp_path / "schema.json"
            out_file = tmp_path / "result.json"
            schema_file.write_text(json.dumps(FACTCHECK_SCHEMA, indent=2), encoding="utf-8")
            cmd = [
                exe,
                "exec",
                "--ephemeral",
                "--skip-git-repo-check",
                "-s",
                "read-only",
                "-C",
                str(tmp_path),
                "--output-schema",
                str(schema_file),
                "-o",
                str(out_file),
                "-",
            ]
            proc = subprocess.run(
                cmd,
                input=prompt,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
            if proc.returncode != 0:
                raise RuntimeError(f"codex exec exited {proc.returncode}: {(proc.stderr or proc.stdout).strip()[:800]}")
            if not out_file.is_file():
                raise RuntimeError("codex exec finished without writing output file")
            return parse_json_response(out_file.read_text(encoding="utf-8"))
    elif reviewer == "claude":
        exe = _resolve_cli("claude")
        with tempfile.TemporaryDirectory(prefix="tallyfoot-fc-") as tmp:
            cmd = [exe, "-p", "--output-format", "text", "--tools", ""]
            proc = subprocess.run(
                cmd,
                cwd=tmp,
                input=prompt,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
            if proc.returncode != 0:
                raise RuntimeError(f"claude exited {proc.returncode}: {(proc.stderr or proc.stdout).strip()[:800]}")
            return parse_json_response(proc.stdout)
    else:
        raise ValueError(f"unknown reviewer: {reviewer!r} (expected 'codex' or 'claude')")


def _escape_cell(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip().replace("|", "\\|")


def format_markdown_report(result: dict, fetched: list[dict], reviewer: str) -> str:
    ok_count = sum(1 for s in fetched if s["fetch_status"] == "ok")
    gated_or_err = [s for s in fetched if s["fetch_status"] != "ok"]
    counts: dict[str, int] = {}
    for c in result.get("claims", []):
        st = c.get("status", "UNKNOWN")
        counts[st] = counts.get(st, 0) + 1

    lines = [
        f"### Adversarial Fact-Check ({reviewer})",
        "",
        f"- **Verdict:** `{result['verdict']}`",
        f"- **Sources fetched cleanly:** {ok_count}/{len(fetched)}",
        f"- **Claims checked:** {len(result.get('claims', []))} "
        f"(VERIFIED: {counts.get('VERIFIED', 0)}, "
        f"OVERCLAIMED: {counts.get('OVERCLAIMED', 0)}, "
        f"UNSUPPORTED: {counts.get('UNSUPPORTED', 0)}, "
        f"NEEDS_MANUAL_CHECK: {counts.get('NEEDS_MANUAL_CHECK', 0)})",
        f"- **Summary:** {result.get('summary', '').strip()}",
    ]
    if gated_or_err:
        lines.append("")
        lines.append("**Sources requiring manual inspection:**")
        for s in gated_or_err:
            lines.append(f"- {s['url']} — `{s['fetch_status']}` ({s['note']})")

    if result.get("fixes_required"):
        lines.append("")
        lines.append("**Fixes required:**")
        for fix in result["fixes_required"]:
            lines.append(f"- {fix}")

    if result.get("claims"):
        lines.extend([
            "",
            "| Status | Claim | Source | Evidence |",
            "| --- | --- | --- | --- |",
        ])
        for c in result["claims"]:
            lines.append(
                f"| `{_escape_cell(c.get('status'))}` "
                f"| {_escape_cell(c.get('claim'))} "
                f"| {_escape_cell(c.get('source'))} "
                f"| {_escape_cell(c.get('evidence'))} |"
            )
    return "\n".join(lines) + "\n"
