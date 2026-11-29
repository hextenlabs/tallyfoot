# Tallyfoot site

The landing page, privacy policy and support page for Tallyfoot. GitHub Pages publishes `main` at https://hextenlabs.github.io/tallyfoot/, and the same source is served at https://tallyfoot.com/.

## Deploy to tallyfoot.com

```
./deploy.sh
```

It uploads the committed `HEAD` to `newvps`, builds it there with Jekyll 3.10 and minima 2.5.1 in a `ruby:3.3.4` container (the GitHub Pages versions), using `_config.tallyfoot-com.yml` for the tallyfoot.com URL. Then it publishes the build to `/var/www/tallyfoot/web`, where Caddy serves it, and checks every page and linked asset over HTTPS against the server's IP.

Uncommitted changes are not deployed.

To build the working tree (including uncommitted files) without publishing, and check every internal link and sitemap entry in the result:

```
./deploy.sh --build-only
```

The build lands in `_preview/`.

To check the live site (sitemap pages and all linked assets) without publishing:

```
./deploy.sh --verify-only
```

## Guides

Guides are Markdown files in `_guides/`, published at `/guides/<slug>`, listed at `/guides/` and in `sitemap.xml`. `tools/guide-brief.md` holds the house rules.

```
python -I tools/guide.py queue --sync                                     # list & sync local topic queue
python -I tools/guide.py next [--slug <slug>] [--reviewer codex|claude]   # draft -> fact-check -> preview -> draft PR
python -I tools/guide.py publish <pr...>                                  # merge PR(s) -> deploy live -> ping IndexNow
python -I tools/guide.py indexnow [urls...]                               # ping IndexNow for guides
python -I tools/guide.py draft <slug> --topic "<the question>"            # research and draft one guide locally
python -I tools/guide.py factcheck _guides/<slug>.md [--reviewer codex]   # adversarial fact-check against fetched sources
python -I tools/guide.py new <slug> --title "<title>"                     # empty scaffold to write by hand
python -I tools/guide.py check [--verify-sources]                         # lint every guide
```

`draft` gives claude only web search and fetch, reads Tallyfoot facts from the app repo's `docs/store/listing.md` and `docs/OVERVIEW.md` on `origin/main` plus `support.md` and `privacy.md`, and lints the result. `factcheck` fetches every `sources` URL and asks a fresh-context reviewer (`codex` by default) to verify every claim against the raw source text. `next` runs the entire loop in a new git worktree and opens a draft PR with the claim-verification table and preview check results.

Each guide gets its own App Store campaign token, `ct=guide-<slug>`.
