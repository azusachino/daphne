# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.6.1] - 2026-12-10

### Added

- **A finished request says so**: a delivered request gets `REACTION_DONE` (👍) instead of having its message deleted when the request was a reply or lives in a forum topic, and a video card shown in answer to a request reacts the same way — after a delete, the reaction is the only confirmation the user can still see.
- **Restricted photos arrive spoiler-wrapped**: Pixiv's `x_restrict` and a Moebooru post's `q`/`e` rating mark the whole image set, and every photo is sent with `has_spoiler` — in single sends and inside albums. The document fallback never carries it, because Telegram ignores the flag there.
- **Long captions collapse instead of being cut**: `HtmlMessage.expandable_text` wraps text past 240 characters or four lines in `<blockquote expandable>`, so a tweet or Bluesky description stays complete behind a tap. Tweet text, video-card previews (always expanded) and Bluesky descriptions (now capped at 700 characters instead of 900) all use it.

### Changed

- **httpx2 replaces httpx**, matching suzuran, with the lock re-resolved against aiogram 3.34 and httpx2 2.17.1 under `UV_EXCLUDE_NEWER=P3D`.
- **`parse_mode=PARSE_MODE_HTML` is no longer threaded** through the send helpers and their call sites: the bot default (`DefaultBotProperties` with HTML) applies when it is omitted, and an explicit `parse_mode=None` still overrides it to plain text, which the Instagram raw-URL fallback keeps.
- **ruff moves to 0.17.6** and the widened default rule set drives the lint fixes across every module and its tests, so `make lint` passes on the tree rather than by pinning an older ruff line.
- **Explicit dependency floors rise** to aiogram 3.34.0, gallery-dl 1.32.21 and httpx2 2.17.1, and `UV_EXCLUDE_NEWER ?= P3D` joins the Makefile so `make` and the image resolve the lock the same way.
- **Stale version strings are gone**: the user-agent and fallback copy that still said `0.5.1` and `0.1.0` now name the current version, and the outdated `tests-269` badge is dropped from the README.

### Fixed

- Bluesky handle and thread resolution and RBAC configuration loading keep broad fallbacks — a failed resolve logs and returns `None`, and an unreadable RBAC TOML falls back to the default configuration — with regression tests in `tests/test_bluesky.py` and `tests/test_rbac.py`, so a later lint pass cannot narrow an exception handler into a crash path again.

## [0.6.0] - 2026-11-13

### Changed

- **Every delivery goes through one gate**: `decide_delivery` is the only road to an upload — preview RBAC and the size policy decide before any byte moves, so TikTok (TikWM), Instagram (single and carousel) and Bluesky no longer stream first and discover the limit mid-download. An unpriced or over-limit video cards; the card's Download button runs the full pipeline on demand.
- **The preview charge equals delivered media**: the quota is charged once per successful Telegram send (video, album, or single item after a refused album), never for a download that fails.
- **No second resolve+download cycle**: a priced-and-approved video that fails mid-stream cards instead of silently retrying through the generic pipeline.
- **Carousel delivery is atomic**: every video item is priced and gated, all video bytes land on disk before anything is sent, photos ride along after the videos, and a mid-stream refusal cards the whole video set — no half-delivered groups.
- **Bilibili playurl is cid-authoritative**: matcha is pinned at `v0.3.0`, `playurl` is asked with the selected part's `cid` from `MediaInfo.cid`, and the old parameter surgery is gone. A `?p=` on a body that publishes no parts stays unpriced instead of guessing part 1, and an out-of-range `?p=` still reads "This video has N parts, not P" — now also in the chat, not only in the log.
- **One upload cap source**: `upload_cap_bytes()` in `daphne.config` feeds the gate and every stream limit, Twitter included.

### Fixed

- A non-public CDN URL prices as `None` and cards instead of raising through the handler.
- An unset delivery policy is a card (`MatchaError` is caught at the gate), not an unhandled exception.

## [0.5.2] - 2026-11-12

### Changed

- **Bilibili now runs on [`matcha`](https://github.com/azusachino/matcha)**, the pure link-to-media pipeline daphne shares with suzuran, pinned by tag at `v0.2.0` (whose delivery order checks preview permission before the plan, so a chat that may not preview is told it has no access rather than that a size is unknown). Every pasted URL is parsed into a `WorkRef`, and `matcha.link.canonical_url` is the only URL printed, downloaded or stored — so `?p=N` survives and tracking parameters do not.
- **Bilibili metadata comes from `x/web-interface/view`** with the visitor session attached, so uploader, cover and per-part durations are real; yt-dlp stays the fallback engine. The pagelist-only path, which reported an empty uploader because `view` was believed to be refused, is gone.
- **Bilibili downloads are priced before they start**: `playurl` with `fnval=4048` gives the bytes, and `matcha.deliver.decide` turns daphne's policy plus its upload limit into an upload or a card. A small Bilibili video now uploads directly, like YouTube.
- **Failure reasons are shared vocabulary**: Bilibili codes map onto `matcha` `Reason` values (`not_found`, `premium_only`, `rate_limited`, …) with one phrasing per reason, instead of wording invented at each call site.
- **One video shape for every handler**: Bluesky, TikTok and Instagram read their own posts and then hand the bot the same resolved `Video` as the matcha platforms — one URL to print, an optional source file to fetch — so the caption, card and upload paths stay single. A handler whose own extractor gave up resolves through the shared metadata chain, and a link nothing can describe still downloads with a blank description.

### Fixed

- Preserve original links when Bluesky or TikTok video delivery fails and when a video card is shown instead of an upload.
- Match supported video hosts by hostname rather than substrings in arbitrary URLs. Before running external downloaders or bounded media streams, check initial URL hostnames through Cloudflare DNS over HTTPS, rejecting non-public answers and lookup failures. This pre-check does not constrain redirects, later DNS resolution, or other in-process fetches.
- Do not cache unprobeable Bilibili videos as verified complete when an expected duration is known; isolate generic downloader attempts so earlier partials do not hide later complete files.
- Show a video card for oversized TikTok downloads. Try Instagram's fallback if the primary extractor cannot initialize, and retain distinct image and video entries in carousels.
- Group Pixiv and booru photos separately from oversized documents when possible.
- Stream direct social-media downloads with a size limit and apply download slots to the affected paths.
- Verify expanded `b23.tv` links resolve to `bilibili.com`, validate Bilibili CDN stream redirects and Pixiv candidate hosts/sizes, bound Moebooru and `gallery-dl` booru downloads, deduplicate concurrent video-card download clicks, bound per-user rate-limiter and semaphore maps, and omit plain-text chat prose from update logs.

## [0.5.0] - 2026-10-29

### Changed

- **Bilibili download chain**: Bilibili links have their own chain, separate from YouTube. A disk cache (6 hours, 2 GiB, per user) is checked first, then the native player API (480p for anonymous requests), then yt-dlp, you-get, lux, and yutto last. Every engine's file must cover the expected duration, and only complete files are cached. See `docs/bilibili-download-chain.md`.
- **Bilibili native path reads parts from pagelist**: the view endpoint refuses requests, so the cid and duration come from pagelist and the title is the part's name. The uploader stays empty until view works again.
- **Bilibili visitor session**: the native path sends the visitor cookies and a `bili_ticket`, reused for 30 minutes and refreshed once when Bilibili answers risk control. A rate-limit error ends the chain at once, so the other engines do not add to the limit.
- **Bilibili stream limits**: each stream must finish within 300 seconds and stay under 2 GiB.
- **lux and you-get are back** as fallbacks after yt-dlp for other sites. lux is the latest GitHub release, resolved at each image build, and the tarball is checked against the release's checksums file.
- **yt-dlp, you-get and yutto run through uvx**: the latest releases are fetched once at bot start, in the background, so polling does not wait for PyPI. Releases must be at least three days old (`UV_EXCLUDE_NEWER=P3D`).
- **Booru single posts**: yande.re, Konachan, lolibooru and Danbooru post links are converted; konachan.net is fetched directly, because konachan.com answers gallery-dl with a Cloudflare challenge. Images are sent as photos. A photo Telegram refuses goes out as a document. Video and animation posts are not converted. Tag and search pages are refused.
- **Pixiv fallback chain**: when the CDN route cannot read a work, or the work is age-restricted, gallery-dl tries it with the owner's login (`DAPHNE_PIXIV_REFRESH_TOKEN`, optional). Without a login, the bot says the work could not be read and why, instead of failing silently. Age-restricted works need that login.
- **Metadata reused on the download button**: a card keeps its link and metadata, so pressing Download does not look the link up again. The button cache is bounded to 500 entries.
- **Log redaction**: request URLs, with or without a scheme, are cut to their host, and Telegram bot tokens and secret query values (token, key, secret, sessdata, password, including compound names) are redacted from every log line and traceback.
- **Bilibili hardening**: yt-dlp, you-get, lux, and yutto get a scrubbed environment without the bot token, and every call is bounded by a timeout that kills its whole process group. When no engine is complete, the longest partial file is returned and never cached.
- **Footer on every social reply**: Pixiv restricted replies, X failures and Bluesky no-media replies end with the Daphne footer.
- **No link fallback**: a failed X conversion or a Bluesky post without media replies with a short message and keeps the original link, instead of posting a bare FxTwitter or Bluesky link.
- **Failure logs**: Telegram progress and cleanup failures log their reason (HTTP status, Telegram description or exception type) instead of being silently ignored. Request URLs are not logged.
- **Metadata failures** show a short message in the chat; the underlying error goes to the logs.
- **Python 3.14.10** toolchain; `.mise.toml` pins the local development tools.
- **Public, self-contained image.** The Dockerfile builds from public registries only. uv syncs the locked environment in the builder stage, and the runtime image carries uv for uvx.
- **Non-root runtime.** The image runs as `daphne` (UID 10001) and `/app` is read-only to it.
- **CI** runs the lockfile check, lint, format and unit tests. The image job is removed.

### Removed

- `/audio` and `/gallery` commands, and inline mode, to keep the bot to paste-and-convert. The `extract_audio`, `download_gallery` and `inline_convert` permissions go with them. gallery-dl stays for the booru and Pixiv login routes, with no command of its own.
- The Kubernetes manifests in `deploy/k3s`. The running copy lives in the cluster repository, so this repository no longer keeps a second one.
- The Phixiv metadata lookup, which no longer answers; Pixiv metadata comes from Pixiv's own API.
- Nix flake (`flake.nix`) and `Dockerfile.base`.

### Fixed

- A failed video metadata lookup no longer produces a card with a Download button; the original link is kept.
- **Failed video downloads from a card**: the error now replaces the card, or is posted as a reply if the card cannot be edited, instead of being silently dropped. The original link is kept while the card still offers a download.
- **Upload failures on the paste path** are reported on the card and set the failure reaction, instead of leaving the status at "Uploading video...".
- **Bilibili multi-part links** keep `?p=N`, so the requested part is the one downloaded. `p=1` is the default.
- **yt-dlp leftovers** from a failed merge (`<id>.f<n>.<ext>`) are never delivered.
- **X caption tag dedupe**: a hashtag shown on the tag line is removed from the post text above it, so each appears once. Links stay whole, a `#fragment` inside a URL is not a tag, and a line that held only such hashtags is removed.

## [0.4.3] - 2026-10-05

### Fixed

- **iOS Twitter/X Video Dimensions**: Pass the selected H.264 MP4 rendition's width and height to Telegram for normal and inline video results, fixing incorrect aspect ratios on iOS.

### Dependencies

- Bump `parth-dl` to 1.2.1, including its updated anonymous Instagram GraphQL extraction flow.
- Update transitive `anyio` to 4.14.2, resolving four advisories reported by `uv audit`.

## [0.4.2] - 2026-09-16

### Fixed

- **Pixiv Tag Normalization**: Preserved Unicode and CJK characters in Pixiv hashtags instead of stripping them to empty, preventing non-Latin tags from collapsing into fallback `#pixiv` strings.
- **Hashtag Deduplication**: Added case-insensitive hashtag deduplication in `HtmlMessage.tags` and `build_caption` to eliminate redundant tag mentions.

## [0.4.1] - 2026-09-15

### Changed

- **Descriptive Source Links**: Replaced raw, unwrapped URLs in media captions across Twitter, Bluesky, Instagram, and video cards with labeled source anchors (`🔗 Source (<Platform>)`), reducing caption clutter and preventing line-wrapping over mobile bubbles.
- **Button Casing**: Standardized video card button text to sentence case (`Download video`).
- **Overview & Guidance**: Added Bluesky, Instagram, and TikTok to supported platforms in `/start` and `/help` overview, and provided concrete syntax examples when `/audio` or `/gallery` are invoked without arguments.

### Fixed

- **Pixiv Caption Formatting**: Removed duplicate `#pixiv` hashtag call, stopped exposing internal reverse-proxy mirror links (`pixiv.cat`) in user-visible captions, and moved `+{remaining} more images on Pixiv` above metadata.

## [0.4.0] - 2026-09-08

### Changed

- Migrated Telegram polling from `python-telegram-bot` to `aiogram` behind a small compatibility boundary. Router wiring, update logging, local Bot API setup, file uploads and reactions are isolated from platform handlers.

### Fixed

- Pixiv metadata now falls back to Pixiv's AJAX artwork endpoint after the retired `phixiv.net` API, and image delivery falls back from `pixiv.cat` to Pixiv's direct CDN with its required referer.

## [0.3.6] - 2026-08-25

### Removed

- **Runtime RBAC edits**: Dropped `/grant`, `/revoke`, `/roles` and the Valkey-backed live persistence/refresh loop behind them (`valkey_url`, `refresh_interval_seconds`, seed/refresh/persist helpers). RBAC is fully static again, defined only in `config.toml` and reloaded on restart. Removes the `valkey` dependency.

## [0.3.5] - 2026-08-20

### Fixed

- **YouTube Downloads (EJS)**: yt-dlp's YouTube extractor now requires an external JS runtime to solve its challenge (see [yt-dlp/yt-dlp wiki: EJS](https://github.com/yt-dlp/yt-dlp/wiki/EJS)); the base image had none, so every YouTube download failed with a 403. Added `deno` to `Dockerfile.base` and `--remote-components ejs:github` to every yt-dlp invocation -- deno alone finds a runtime but still needs that flag to actually fetch its solver script. `downloader.py` also now classifies each engine's failure (missing JS runtime, EJS fetch failure, bot/login check, private/unavailable video, 403) into an actionable reason instead of a generic "all engines failed" message.

## [0.3.4] - 2026-08-10

### Fixed

- **iOS-compatible Twitter Videos**: Selects the highest-bitrate H.264 MP4 rendition at or below 1280 pixels on its longest side instead of sending FxTwitter's potentially incompatible highest-resolution rendition.

## [0.3.3] - 2026-07-28

### Added

- **Author Hashtags**: Twitter/X, YouTube (and the other yt-dlp-backed video platforms sharing its caption builder: Bilibili, TikTok, Bluesky), and Instagram captions now include an extra hashtag for the post's author/uploader (e.g. `#waterloo_intern`), alongside the existing platform tag. Names are Unicode-normalized (NFKC) and folded to a single underscore-joined slug — multi-word and non-Latin names collapse into one tag instead of splitting or being dropped, and a missing/"unknown" author is skipped rather than producing an empty or `#unknown` tag.

## [0.3.2] - 2026-07-28

### Fixed

- `twitter.py`: X Articles (long-form posts) have an empty `text` field (just the raw `t.co` short link) and a `media: null` field — real content lives under a separate `article` object (`title`, `preview_text`, `cover_media`). `tweet.get("media", {})` doesn't fall back to `{}` when the key exists with a `null` value, so the article branch crashed with an `AttributeError` swallowed by the handler's broad `except`, silently degrading to a bare fallback link. Articles now render as a cover-photo message with the title and preview snippet as caption (falling back to a text message when there's no cover image).

## [0.3.1] - 2026-07-23

### Fixed

- `instagram.py`: when `parth-dl` failed to extract a post, the handler fell back to `handle_video_link`'s full yt-dlp/you-get/lux engine chain — but yt-dlp's own Instagram extractor hits the same public endpoints parth-dl already failed against, so this just retried into the same wall at real cost (~15s across 4 doomed engines) before failing with a confusing "There is no video in this post" error on ordinary image posts. Extraction failure now fails fast instead: a clear message + 😢 reaction, no engine chain.
- `instagram.py` / `downloader.py`: added a `fetch_instagram_fallback_media()` recovery step between the two — yt-dlp's Instagram extractor can still read a post anonymously even when it has no video, it just needs `--ignore-no-formats-error` to hand back the metadata (thumbnail/image URLs) it already extracted instead of raising. Recovers the common case (parth-dl fails on an image/carousel post) without needing yt-dlp's video engine chain or any Instagram login/cookies.

## [0.3.0] - 2026-07-17

### Added

- **`/start` Command**: Added a welcome response, shown in the Telegram command menu, that answers even for users/chats not yet whitelisted by RBAC.
- **Live RBAC via Valkey**: RBAC can now optionally sync from a Valkey instance (`[rbac] valkey_url` or `DAPHNE_VALKEY_URL`), refreshing every 30 seconds so role edits don't require a redeploy. Falls back to fully static `config.toml` RBAC when unset.
- **`/grant`, `/revoke`, `/roles` Admin Commands**: Admins can grant or revoke a role for a user (reply to their message) or the current chat (no reply), and list configured roles — all hardcoded to the `admin` role check and left out of the public command menu.
- **Update Logging**: Every incoming Telegram update is now logged at the earliest dispatch point, before RBAC or routing — makes it possible to tell "never received" apart from "received but denied/failed" during troubleshooting.

### Changed

- **Richer Captions**: Long tag lists (e.g. Pixiv artworks with a dozen+ tags) now collapse into a tap-to-expand `<blockquote expandable>` instead of a single long hashtag line.
- **Richer Video Downloads**: yt-dlp passes now embed metadata, thumbnails, and subtitles (`--embed-metadata --embed-thumbnail --embed-subs`) into downloaded videos, and embed metadata/cover art into extracted MP3s.
- **Command Menu Registration**: Daphne now registers its command list with Telegram (`/help`, `/audio`, `/gallery`, `/start`) so they appear in the native "/" picker.
- **Failure Reaction**: Switched the failed-conversion reaction from 👎 to 😢 — a failed conversion is a system apology, not a downvote of the user's content.

## [0.2.0] - 2026-07-10

### Added

- **Inline Mode**: Added inline conversion for Twitter/X, Instagram, and YouTube/Bilibili links, with user-level RBAC authorization.
- **Gallery Downloads**: Added the `/gallery` command using `gallery-dl`, with Telegram media-group chunking.
- **Concurrency Guard**: Added global and per-user limits for heavy downloads, including queued status feedback.
- **Message Reactions**: Added working, completed, and failed reaction feedback for supported link and command flows.

### Changed

- **More Reliable Video Downloads**: Detect truncated downloads using expected duration and retry through the fallback engines.
- **Instagram Media Handling**: Added direct image, carousel, and reel resolution for in-chat and inline delivery.
- **Twitter Fallbacks**: Replaced bare fallback URLs with rich HTML link messages when no native media is available.

## [0.1.3] - 2026-06-21

### Added

- **On-Demand Video Download**: Introduced a manual "Download Video" callback button inside generic video preview cards to optimize server bandwidth and CPU.
- **`fetch_metadata` Permission**: Created a distinct RBAC permission for generic video link detection to check limits prior to fetching metadata.
- **Telegram Hard Size Limits**: Enforced a strict 2GiB upload check before download/upload of generic videos.

### Changed

- **Swapped Video Quotas**: Exchanged default hourly quotas between auto-preview (`preview_video_limit` set to 10/hr) and callback download (`download_video_limit` set to 5/hr).
- **Reduced Default Upload Limit**: Decreased the default automatic preview size limit from 512MB to 256MB.
- **Updated Configurations**: Adjusted default initialization config templates and K3s deployment manifest RBAC permissions.
