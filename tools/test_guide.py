import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import factcheck
import guide


def sample_guide(
    title: str = "How to set a daily step goal on Apple Watch",
    description: str = "Apple Watch has no built-in daily step goal ring. Here is how to track a step target on your watch face and iPhone.",
    lede: str = "Apple Watch counts steps automatically, but Activity rings track calories instead of steps.",
    ct: str = "guide-step-goal",
    date: str = "2026-11-28",
    updated: str | None = None,
    sources: list[str] | None = None,
    body: str | None = None,
) -> str:
    sources = sources if sources is not None else ["https://support.apple.com/en-us/108779"]
    if body is None:
        filler = " ".join(["walk"] * 520)
        body = (
            "## The short answer\n\n"
            f"{filler} [Apple Support](https://support.apple.com/en-us/108779) "
            "[Tallyfoot](STORE_URL).\n"
        )
    lines = [
        "---",
        "layout: guide",
        f"title: {title}",
        f"description: {description}",
        f"lede: {lede}",
        f"ct: {ct}",
        f"date: {date}",
    ]
    if updated is not None:
        lines.append(f"updated: {updated}")
    lines.append("sources:")
    for s in sources:
        lines.append(f"  - {s}")
    lines.append("---")
    lines.append(body)
    return "\n".join(lines)


class GuideLintTests(unittest.TestCase):
    def check_doc(self, text: str, name: str = "step-goal.md") -> list[str]:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / name
            p.write_text(text, encoding="utf-8", newline="\n")
            return guide.check_file(p.resolve(), guide.reserved_cts())

    def test_valid_guide_passes(self) -> None:
        self.assertEqual(self.check_doc(sample_guide()), [])

    def test_unquoted_colon_in_title_fails(self) -> None:
        problems = self.check_doc(sample_guide(title="Apple Watch step complication not updating: why, and fixes"))
        self.assertTrue(any("breaks Jekyll" in p for p in problems), problems)

    def test_quoted_colon_in_title_passes(self) -> None:
        problems = self.check_doc(sample_guide(title='"Apple Watch step complication not updating: why, and fixes"'))
        self.assertEqual(problems, [])

    def test_unquoted_hash_comment_fails(self) -> None:
        problems = self.check_doc(sample_guide(lede="Check item #1 in Settings."))
        self.assertTrue(any("YAML comment" in p for p in problems), problems)

    def test_reserved_static_ct_collision_fails(self) -> None:
        problems = self.check_doc(sample_guide(ct="guide-watch-face"))
        self.assertTrue(any("also used by" in p for p in problems), problems)

    def test_inline_url_missing_from_sources_fails(self) -> None:
        filler = " ".join(["walk"] * 520)
        body = (
            "## Answer\n\n"
            f"{filler} [Other](https://support.apple.com/en-us/105002) [Tallyfoot](STORE_URL).\n"
        )
        problems = self.check_doc(sample_guide(body=body))
        self.assertTrue(any("inline link not listed in sources" in p for p in problems), problems)

    def test_internal_docc_json_source_fails(self) -> None:
        problems = self.check_doc(
            sample_guide(
                sources=[
                    "https://support.apple.com/en-us/108779",
                    "https://developer.apple.com/tutorials/data/documentation/healthkit/stepcount.json",
                ]
            )
        )
        self.assertTrue(any("internal DocC json" in p for p in problems), problems)

    def test_internal_tallyfoot_and_regional_apple_sources_fail(self) -> None:
        problems = self.check_doc(
            sample_guide(
                sources=[
                    "https://support.apple.com/en-us/108779",
                    "https://tallyfoot.com/apple-watch-step-counter",
                    "https://support.apple.com/en-euro/guide/watch/apdb93ea3872/watchos",
                ]
            )
        )
        self.assertTrue(any("internal tallyfoot.com" in p for p in problems), problems)
        self.assertTrue(any("/en-euro/" in p for p in problems), problems)

    def test_too_many_tallyfoot_mentions_fails(self) -> None:
        filler = " ".join(["walk"] * 520)
        body = f"## Answer\n\n{filler} [Tallyfoot](STORE_URL). Tallyfoot and Tallyfoot.\n"
        problems = self.check_doc(sample_guide(body=body))
        self.assertTrue(any("mentions Tallyfoot 3 times" in p for p in problems), problems)

    def test_robotic_self_reference_fails(self) -> None:
        filler = " ".join(["walk"] * 520)
        body = f"## Answer\n\n{filler} [Tallyfoot](STORE_URL). Its App Store listing says it works.\n"
        problems = self.check_doc(sample_guide(body=body))
        self.assertTrue(any("App Store listing says" in p for p in problems), problems)

    def test_extract_draft_strips_code_fence(self) -> None:
        raw = "Here you go:\n```markdown\n---\nlayout: guide\ntitle: Test\n---\nBody\n```\n"
        extracted = guide.extract_draft_markdown(raw)
        self.assertEqual(extracted, "---\nlayout: guide\ntitle: Test\n---\nBody\n")

    def test_scaffold_quotes_colon_title(self) -> None:
        text = guide.scaffold("complication-lag", "Step complication not updating: fixes", None)
        self.assertIn('title: "Step complication not updating: fixes"', text)
        meta, _ = guide.front_matter(text)
        self.assertEqual(meta["title"], "Step complication not updating: fixes")

    def test_existing_live_guide_passes(self) -> None:
        live = guide.GUIDES / "apple-watch-vs-iphone-steps.md"
        self.assertEqual(guide.check_file(live.resolve(), guide.reserved_cts()), [])


class FactCheckAndQueueTests(unittest.TestCase):
    def test_html_to_text_starts_at_h1_past_large_toc(self) -> None:
        toc = "<div>" + ("TOC link " * 500) + "</div>"
        article = "<h1>Real Article Title</h1><p>" + ("Important Apple Support detail. " * 25) + "</p>"
        extracted = factcheck.html_to_text(f"<html><body>{toc}{article}</body></html>")
        self.assertTrue(extracted.startswith("Real Article Title"), extracted[:100])
        self.assertIn("Important Apple Support detail.", extracted)
        self.assertNotIn("TOC link", extracted)

    def test_parse_json_forces_fail_when_overclaimed_present(self) -> None:
        raw = """```json
        {
          "verdict": "PASS",
          "summary": "Looks okay.",
          "claims": [
            {"claim": "All watches have it", "status": "OVERCLAIMED", "source": "https://apple.com", "evidence": "Only Series 12"}
          ],
          "fixes_required": ["Limit to Series 12 and Ultra 4"]
        }
        ```"""
        parsed = factcheck.parse_json_response(raw)
        self.assertEqual(parsed["verdict"], "FAIL")

    def test_format_markdown_report_lists_gated_sources_and_claims(self) -> None:
        result = {
            "verdict": "PASS",
            "summary": "All fetched claims match.",
            "claims": [
                {"claim": "Needs Series 12", "status": "VERIFIED", "source": "https://support.apple.com/a", "evidence": "Matches text"},
                {"claim": "Forum note", "status": "NEEDS_MANUAL_CHECK", "source": "https://developer.apple.com/forums/1", "evidence": "Gated"},
            ],
            "fixes_required": [],
        }
        fetched = [
            {"url": "https://support.apple.com/a", "fetch_status": "ok", "note": "5000 chars"},
            {"url": "https://developer.apple.com/forums/1", "fetch_status": "gated", "note": "verify-human"},
        ]
        md = factcheck.format_markdown_report(result, fetched, reviewer="codex")
        self.assertIn("Verdict:** `PASS`", md)
        self.assertIn("Sources fetched cleanly:** 1/2", md)
        self.assertIn("verify-human", md)
        self.assertIn("| `VERIFIED` | Needs Series 12 |", md)

    def test_queue_sync_and_selection(self) -> None:
        data = {
            "topics": [
                {"slug": "already-done", "priority": 1, "status": "queued", "topic": "Old"},
                {"slug": "second-up", "priority": 3, "status": "queued", "topic": "Second"},
                {"slug": "first-up", "priority": 2, "status": "queued", "topic": "First"},
            ]
        }
        changed = guide.sync_queue_data(data, {"already-done"})
        self.assertTrue(changed)
        self.assertEqual(data["topics"][0]["status"], "published")
        picked = guide.select_next_topic(data)
        self.assertEqual(picked["slug"], "first-up")
        specific = guide.select_next_topic(data, slug="second-up")
        self.assertEqual(specific["slug"], "second-up")

    def test_indexnow_payload_and_key_file(self) -> None:
        key_file = guide.SITE / f"{guide.INDEXNOW_KEY}.txt"
        self.assertTrue(key_file.is_file(), f"missing {key_file}")
        self.assertEqual(key_file.read_text(encoding="utf-8").strip(), guide.INDEXNOW_KEY)
        payload = guide.build_indexnow_payload(["/guides/", "https://tallyfoot.com/guides/a", "/guides/"])
        self.assertEqual(payload["host"], "tallyfoot.com")
        self.assertEqual(payload["keyLocation"], f"https://tallyfoot.com/{guide.INDEXNOW_KEY}.txt")
        self.assertEqual(payload["urlList"], ["https://tallyfoot.com/guides/", "https://tallyfoot.com/guides/a"])

    def test_extract_guide_slugs_from_pr_files(self) -> None:
        files = [
            {"path": "_guides/apple-watch-daily-step-goal.md"},
            {"path": "README.md"},
            {"path": "_guides/notes.txt"},
        ]
        self.assertEqual(guide.extract_guide_slugs_from_pr_files(files), ["apple-watch-daily-step-goal"])


if __name__ == "__main__":
    unittest.main()
