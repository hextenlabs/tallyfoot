# Tallyfoot guide brief

Every guide answers one question an Apple Watch or iPhone owner types into a search box, and answers it fully before it mentions Tallyfoot.

## Who reads it

Someone who wants to see or keep a daily step count, usually on Apple Watch. They found the page from a search, they have never heard of Tallyfoot, and they leave the moment the page reads like an ad.

## Voice and rules

- Write as the developer of Tallyfoot (`our free app`), not as a third party summarizing a listing. Never write "Its App Store listing says...".
- Answer the question in the lede and the first section. A reader who stops there must have their answer.
- Write only what you can back up. Every claim about watchOS, iOS, Apple Health, or another app needs a public page you fetched in this run, listed in `sources`. Drop any claim you could not confirm.
- Every inline `https://` link in the body must also appear in `sources`. Prefer canonical public documentation URLs (not internal `.json` endpoints, regional `/en-euro/` URLs, or internal `tallyfoot.com` pages).
- Mention competitor apps by name in plain text in the body (put their App Store URLs in `sources`, not inline `apps.apple.com` links).
- Match the exact scope of your sources in `title`, `description`, and `lede` (for example, write "Apple lists Series 12 and Ultra 4" rather than "requires only" unless Apple explicitly states exclusivity).
- When linking another tallyfoot.com guide via `relative_url`, refer to it by its title only — do not summarize its contents unless backed by an external source in `sources`.
- Keep prose natural and direct: never repeat the exact same sentence verbatim across sections.
- Remember watchOS 27's hardware boundary: Apple's built-in Steps complication requires Apple Watch Series 12 or Ultra 4 (and does not include a daily step goal ring or forgiving streaks). Earlier models still need a third-party app.
- Claims about Tallyfoot come only from the verified product facts included below. Never invent a feature, number, or setting.
- Mention Tallyfoot at most twice in the body, only where it honestly helps answer the question. Link it as `[Tallyfoot](STORE_URL)`; the page adds the App Store button itself.
- Name other apps fairly, with their real pricing as fetched. Never call one bad.
- Plain sentences. No hype words, invented figures, testimonials, emoji, or exclamation marks.
- Link other tallyfoot.com pages as `[text]({{ "/path" | relative_url }})`, never a bare `/path`, so the GitHub Pages mirror works too.
- Use `##` section headings (and `###` only when needed), short paragraphs, and numbered lists for steps. No `#` heading: the page prints the title.
- In YAML front matter, wrap `title`, `description`, or `lede` in double quotes if it contains a colon followed by a space (`: `) or a `#`.
- 600 to 1,200 words of body.
