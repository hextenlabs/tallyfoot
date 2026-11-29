import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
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


if __name__ == "__main__":
    unittest.main()
