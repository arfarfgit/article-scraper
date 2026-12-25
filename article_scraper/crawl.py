"""Crawl engine: fetch pages, extract articles, write ``.txt`` files."""

from __future__ import annotations

import csv
import gzip
import html as html_module
import re
import threading
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .extract import Article, extract_article
from .fetch import (
    BotChallengeError,
    FetchError,
    FetchResult,
    Fetcher,
    looks_like_challenge,
)

__all__ = [
    "CrawlConfig",
    "Crawler",
    "SavedDoc",
    "safe_filename",
    "normalize_url",
    "site_folder_name",
]

# Query parameters that only track visitors; they never change the article.
TRACKING_PARAMS = frozenset(
    {
        "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
        "utm_id", "utm_name", "fbclid", "gclid", "gclsrc", "dclid", "msclkid",
        "mc_cid", "mc_eid", "igshid", "twclid", "yclid", "ref_src", "_ga",
        "oly_enc_id", "oly_anon_id", "vero_id", "wickedid",
    }
)

# File extensions that never contain an article.
SKIP_EXTENSIONS = frozenset(
    ".jpg .jpeg .png .gif .webp .svg .bmp .ico .tif .tiff .avif .heic "
    ".pdf .zip .gz .bz2 .xz .rar .7z .tar .tgz "
    ".mp3 .mp4 .avi .mov .wmv .flv .m4a .m4v .webm .ogg .wav .flac "
    ".css .js .mjs .json .xml .rss .atom .woff .woff2 .ttf .eot .otf "
    ".exe .msi .dmg .iso .apk .deb .rpm "
    ".doc .docx .xls .xlsx .ppt .pptx .epub .mobi".split()
)

# Paths that are never article content.
SKIP_PATH_HINTS = re.compile(
    r"/(?:wp-admin|wp-login|wp-json|xmlrpc\.php|login|signin|signup|register|"
    r"logout|account|cart|checkout|basket|search|feed|rss|amp|print|share|"
    r"cdn-cgi|_next/|static/|assets/)(?:/|$|\?)",
    re.IGNORECASE,
)

INVALID_FILENAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
RESERVED_NAMES = frozenset(
    ["con", "prn", "aux", "nul"]
    + [f"com{i}" for i in range(1, 10)]
    + [f"lpt{i}" for i in range(1, 10)]
)


_LINK_TAG = re.compile(r"<link\b[^>]*>", re.IGNORECASE)


def _canonical_from_html(html: str) -> str:
    """The page's own canonical URL, so imports land in the right site folder."""
    for tag in _LINK_TAG.findall(html[:300000]):
        if not re.search(r"rel\s*=\s*[\"\']?canonical", tag, re.IGNORECASE):
            continue
        match = re.search(r"href\s*=\s*[\"\']([^\"\']+)", tag, re.IGNORECASE)
        if match:
            url = html_module.unescape(match.group(1)).strip()
            if url.startswith(("http://", "https://")):
                return url
    return ""


class LocalFileFetcher:
    """Stands in for Fetcher so a saved page runs through the same pipeline.

    This is the honest way past a bot check: you open the page in your own
    browser, tick the box yourself, save the page, and hand the file over.
    """

    def __init__(self, log=None) -> None:
        self.log = log or (lambda message: None)

    def allowed(self, url: str) -> bool:
        return True

    def fetch(self, path: str, **kwargs) -> FetchResult:
        source = Path(path)
        try:
            text = source.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            raise FetchError(f"cannot read {source.name}: {exc}") from exc

        url = _canonical_from_html(text) or f"https://saved-pages.local/{source.stem}"
        return FetchResult(
            url=url, text=text, content_type="text/html; charset=utf-8", status=200
        )


@dataclass
class CrawlConfig:
    start_url: str
    out_dir: Path
    mode: str = "single"            # "single" | "site" | "batch"
    max_pages: int = 100
    max_depth: int = 3
    same_site: bool = True
    include_subdomains: bool = False
    respect_robots: bool = True
    delay: float = 1.0
    min_words: int = 40
    use_sitemap: bool = False
    combined_file: bool = False
    skip_listing: bool = True
    strip_commercial: bool = True
    per_site_folders: bool = True
    batch_urls: list[str] = field(default_factory=list)
    file_paths: list[str] = field(default_factory=list)


@dataclass
class SavedDoc:
    index: int
    title: str
    url: str
    words: int
    path: Path
    site: str = ""


# --------------------------------------------------------------------------
# URL helpers
# --------------------------------------------------------------------------

def normalize_url(url: str) -> str:
    """Return an absolute URL without fragment or tracking parameters."""
    parts = urlsplit(url.strip())
    scheme = (parts.scheme or "https").lower()
    netloc = parts.netloc.lower()
    if not netloc:
        raise ValueError(f"Not an absolute URL: {url!r}")

    query = parts.query
    if query:
        pairs = [
            (k, v)
            for k, v in parse_qsl(query, keep_blank_values=True)
            if k.lower() not in TRACKING_PARAMS
        ]
        query = urlencode(pairs)

    path = parts.path or "/"
    return urlunsplit((scheme, netloc, path, query, ""))


def _dedupe_key(url: str) -> str:
    parts = urlsplit(url)
    host = parts.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    path = parts.path.rstrip("/") or "/"
    key = f"{host}{path}"
    return key + (f"?{parts.query}" if parts.query else "")


def _host_key(host: str) -> str:
    host = host.lower().split(":")[0]
    return host[4:] if host.startswith("www.") else host


def _same_site(candidate: str, origin: str, allow_subdomains: bool) -> bool:
    a = _host_key(urlsplit(candidate).netloc)
    b = _host_key(urlsplit(origin).netloc)
    if a == b:
        return True
    if not allow_subdomains:
        return False
    return a.endswith("." + b) or b.endswith("." + a)


_DATE_IN_PATH = re.compile(r"/(\d{4})[-/](\d{2})(?:[-/](\d{2}))?(?:/|$)")


def _date_from_url(url: str) -> str:
    """Best-effort date from a path such as /2026/11/07/some-slug."""
    match = _DATE_IN_PATH.search(urlsplit(url).path)
    if not match:
        return ""
    year, month, day = match.groups()
    return "-".join(part for part in (year, month, day or "01") if part)


def _looks_like_page(url: str) -> bool:
    parts = urlsplit(url)
    path = parts.path.lower()
    if path.endswith(tuple(SKIP_EXTENSIONS)) or path.endswith(".xml"):
        return False
    if SKIP_PATH_HINTS.search(path):
        return False
    query = parts.query.lower()
    return not ("replytocom" in query or query.startswith("share="))


def _is_bot_challenge(html: str) -> bool:
    """A bot-check page is not an article, however short it looks."""
    return looks_like_challenge(html)


# --------------------------------------------------------------------------
# output helpers
# --------------------------------------------------------------------------

def safe_filename(text: str, fallback: str = "untitled", max_length: int = 90) -> str:
    name = INVALID_FILENAME.sub("", text)
    name = re.sub(r"\s+", " ", name).strip(" .")
    if not name:
        name = fallback
    if name.split(".")[0].lower() in RESERVED_NAMES:
        name = f"_{name}"
    return name[:max_length].strip(" .") or "untitled"


def site_folder_name(url: str) -> str:
    """Folder name for one site: example.com, never www.example.com."""
    host = urlsplit(url).netloc.lower().split(":")[0]
    if host.startswith("www."):
        host = host[4:]
    host = INVALID_FILENAME.sub("", host).strip(" .")
    return host or "_site"


def render_txt(article: Article, scraped_at: str) -> str:
    lines = [
        f"Title:     {article.title or '(untitled)'}",
        f"URL:       {article.url}",
    ]
    if article.author:
        lines.append(f"Author:    {article.author}")
    if article.published:
        lines.append(f"Published: {article.published}")
    if article.site_name:
        lines.append(f"Site:      {article.site_name}")
    lines.append(f"Scraped:   {scraped_at}")
    lines.append(f"Words:     {article.word_count}")
    separator = "-" * 78
    return "\n".join(lines) + "\n" + separator + "\n\n" + article.body + "\n"


# --------------------------------------------------------------------------
# crawler
# --------------------------------------------------------------------------

class Crawler:
    """Runs a single page, a breadth-first site crawl, or a batch of pages."""

    def __init__(
        self,
        config: CrawlConfig,
        *,
        on_log=None,
        on_progress=None,
        on_saved=None,
        fetcher=None,
    ) -> None:
        self.config = config
        self._on_log = on_log or (lambda message: None)
        self._on_progress = on_progress or (lambda payload: None)
        self._on_saved = on_saved or (lambda doc: None)
        self._stop = threading.Event()
        if fetcher is not None:
            self.fetcher = fetcher
        elif config.mode == "files":
            self.fetcher = LocalFileFetcher(self._on_log)
        else:
            self.fetcher = Fetcher(
                delay=config.delay,
                respect_robots=config.respect_robots,
                log=self._on_log,
            )
        self.saved: list[SavedDoc] = []
        self.failed = 0
        self.fetched = 0
        self.blocked = 0
        self.limit = 1

    # -- control ----------------------------------------------------------
    def stop(self) -> None:
        self._stop.set()

    @property
    def stopped(self) -> bool:
        return self._stop.is_set()

    # -- sitemap seeding --------------------------------------------------
    def _seed_from_sitemap(self, start_url: str) -> list[str]:
        parts = urlsplit(start_url)
        base = f"{parts.scheme}://{parts.netloc}"
        entries: list[tuple[str, str]] = []

        for candidate in ("/sitemap.xml", "/sitemap_index.xml", "/sitemap-index.xml"):
            try:
                data = self.fetcher.fetch_binary(base + candidate)
            except FetchError:
                continue
            entries = self._read_sitemap(base + candidate, data, depth=0)
            if entries:
                self._on_log(
                    f"Sitemap found: {base + candidate} ({len(entries)} URLs)"
                )
                break

        # Newest first: with a page limit, that is what people actually want.
        entries.sort(
            key=lambda entry: entry[1] or _date_from_url(entry[0]), reverse=True
        )
        return [loc for loc, _ in entries]

    def _read_sitemap(
        self, url: str, data: bytes, depth: int
    ) -> list[tuple[str, str]]:
        if url.lower().endswith(".gz"):
            try:
                data = gzip.decompress(data)
            except OSError:
                return []

        text = data.decode("utf-8", "replace")

        if re.search(r"<sitemapindex", text, re.I):
            if depth >= 2:
                return []
            collected: list[tuple[str, str]] = []
            children = [
                html_module.unescape(match).strip()
                for match in re.findall(r"<loc>(.*?)</loc>", text, re.S | re.I)
            ]
            for child in children[:25]:
                if len(collected) >= self.config.max_pages * 3:
                    break
                try:
                    child_data = self.fetcher.fetch_binary(child)
                except FetchError:
                    continue
                collected.extend(self._read_sitemap(child, child_data, depth + 1))
            return collected

        entries: list[tuple[str, str]] = []
        for block in re.findall(r"<url>(.*?)</url>", text, re.S | re.I):
            loc_match = re.search(r"<loc>(.*?)</loc>", block, re.S | re.I)
            if not loc_match:
                continue
            loc = html_module.unescape(loc_match.group(1)).strip()
            if not loc.startswith(("http://", "https://")):
                continue
            mod_match = re.search(r"<lastmod>(.*?)</lastmod>", block, re.S | re.I)
            lastmod = mod_match.group(1).strip() if mod_match else ""
            entries.append((loc, lastmod))
        return entries

    # -- seeds ------------------------------------------------------------
    def _build_seeds(
        self,
    ) -> tuple[deque[tuple[str, int]], set[str], str, int, int]:
        """Return (queue, seen, start_url, limit, fetch_cap)."""
        config = self.config
        queue: deque[tuple[str, int]] = deque()
        seen: set[str] = set()
        start_url = ""

        if config.mode == "files":
            for path in config.file_paths:
                queue.append((str(path), 0))
            self._on_log(f"Starting import: {len(queue)} saved page(s)")
            return queue, seen, "", len(queue), len(queue)

        if config.mode == "batch":
            for raw in config.batch_urls:
                try:
                    url = normalize_url(raw)
                except ValueError:
                    self._on_log(f"Skipped (not a URL): {raw}")
                    continue
                key = _dedupe_key(url)
                if key in seen:
                    self._on_log(f"Skipped (duplicate): {url}")
                    continue
                seen.add(key)
                queue.append((url, 0))

            limit = len(queue)
            self._on_log(f"Starting batch: {limit} URL(s), one page each")
            return queue, seen, start_url, limit, limit

        start_url = normalize_url(config.start_url)
        seen.add(_dedupe_key(start_url))
        queue.append((start_url, 0))

        if config.mode != "site":
            self._on_log(f"Starting (single page): {start_url}")
            return queue, seen, start_url, 1, 1

        limit = config.max_pages
        self._on_log(f"Starting (whole site): {start_url}")

        if config.use_sitemap:
            self._on_log("Reading sitemap.xml ...")
            for extra in self._seed_from_sitemap(start_url):
                if config.same_site and not _same_site(
                    extra, start_url, config.include_subdomains
                ):
                    continue
                key = _dedupe_key(extra)
                if key not in seen and _looks_like_page(extra):
                    seen.add(key)
                    queue.append((extra, 1))

        return queue, seen, start_url, limit, config.max_pages * 5

    # -- main loop --------------------------------------------------------
    def run(self) -> list[SavedDoc]:
        config = self.config
        config.out_dir.mkdir(parents=True, exist_ok=True)

        try:
            queue, seen, start_url, limit, fetch_cap = self._build_seeds()
        except ValueError as exc:
            self._on_log(f"ERROR: {exc}")
            return []

        if not queue:
            self._on_log("ERROR: nothing to scrape - check the URL(s).")
            return []

        self.limit = limit
        self._on_log(f"Saving to: {config.out_dir}")
        if config.per_site_folders:
            self._on_log("Each site gets its own subfolder.")

        while queue and not self.stopped:
            if len(self.saved) >= limit:
                self._on_log(f"Limit reached ({limit}).")
                break
            if self.fetched >= fetch_cap:
                self._on_log("Fetch budget reached.")
                break

            url, depth = queue.popleft()
            self._on_progress(
                {
                    "fetched": self.fetched,
                    "saved": len(self.saved),
                    "queued": len(queue),
                    "total": limit,
                    "current": url,
                }
            )

            if not self.fetcher.allowed(url):
                self._on_log(f"robots.txt disallows: {url}")
                continue

            try:
                result = self.fetcher.fetch(url)
            except BotChallengeError as exc:
                self.blocked += 1
                self.fetched += 1
                self._on_log(
                    f"BLOCKED by a bot check: {url} ({exc}) - open it in your "
                    "browser, tick the box, then save and import the page."
                )
                continue
            except FetchError as exc:
                self.failed += 1
                self.fetched += 1
                self._on_log(f"FAILED: {exc}")
                continue

            self.fetched += 1

            if result.is_html and _is_bot_challenge(result.text):
                self.blocked += 1
                self._on_log(
                    f"BLOCKED by a bot check: {url} - this is usually Cloudflare. "
                    "Open the page in your browser, tick the box, save the page, "
                    "then import the saved file."
                )
                continue

            if not result.is_html and not result.content_type.startswith("text/"):
                self._on_log(f"Skipped (not text): {url}")
                continue

            try:
                if result.is_html:
                    article = extract_article(
                        result.text,
                        result.url,
                        strip_commercial=config.strip_commercial,
                    )
                else:  # plain text served with text/plain
                    body = result.text.strip()
                    article = Article(
                        url=result.url,
                        title=urlsplit(result.url).path.rsplit("/", 1)[-1],
                        body=body,
                        word_count=len(body.split()),
                    )
            except Exception as exc:  # a broken page must not kill the crawl
                self.failed += 1
                self._on_log(f"PARSE ERROR on {url}: {type(exc).__name__}: {exc}")
                continue

            if config.mode == "site" and depth < config.max_depth:
                for link in article.links:
                    if len(seen) > config.max_pages * 40:
                        break
                    if config.same_site and not _same_site(
                        link, start_url, config.include_subdomains
                    ):
                        continue
                    if not _looks_like_page(link):
                        continue
                    key = _dedupe_key(link)
                    if key in seen:
                        continue
                    seen.add(key)
                    queue.append((link, depth + 1))

            if article.word_count < config.min_words:
                self._on_log(
                    f"skipped ({article.word_count} words, min {config.min_words}): {url}"
                )
                continue

            if config.mode == "site" and config.skip_listing and article.is_listing:
                self._on_log(
                    f"skipped (listing page, {article.link_count} links): {url}"
                )
                continue

            doc = self._save(article)
            self.saved.append(doc)
            self._on_saved(doc)
            self._on_log(
                f"[{doc.index:03d}] {article.word_count:>5} words  {article.title or url}"
            )

        self._write_manifest()
        if config.combined_file and self.saved:
            self._write_combined()

        status = "stopped" if self.stopped else "finished"
        summary = (
            f"Crawl {status}: {len(self.saved)} saved, {self.failed} failed, "
            f"{self.fetched} pages fetched."
        )
        if self.blocked:
            summary += f" {self.blocked} blocked by bot checks."
        self._on_log(summary)
        self._on_progress(
            {
                "fetched": self.fetched,
                "saved": len(self.saved),
                "queued": len(queue),
                "total": limit,
                "current": "",
                "done": True,
            }
        )
        return self.saved

    # -- writing ----------------------------------------------------------
    def _out_dir_for(self, url: str) -> Path:
        if not self.config.per_site_folders:
            return self.config.out_dir
        return self.config.out_dir / site_folder_name(url)

    def _save(self, article: Article) -> SavedDoc:
        index = len(self.saved) + 1
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        target_dir = self._out_dir_for(article.url)
        target_dir.mkdir(parents=True, exist_ok=True)

        fallback = safe_filename(
            urlsplit(article.url).path.rsplit("/", 1)[-1].rsplit(".", 1)[0],
            fallback="untitled",
        )
        stem = safe_filename(article.title or fallback, fallback=fallback)
        base = f"{index:03d} - {stem}"
        path = target_dir / f"{base}.txt"

        counter = 2
        while path.exists():
            path = target_dir / f"{base} ({counter}).txt"
            counter += 1

        path.write_text(render_txt(article, stamp), encoding="utf-8", errors="replace")
        return SavedDoc(
            index=index,
            title=article.title or fallback,
            url=article.url,
            words=article.word_count,
            path=path,
            site=site_folder_name(article.url),
        )

    def _relative(self, doc: SavedDoc) -> str:
        try:
            return doc.path.relative_to(self.config.out_dir).as_posix()
        except ValueError:
            return doc.path.name

    def _write_manifest(self) -> None:
        if not self.saved:
            return
        path = self.config.out_dir / "index.csv"
        with path.open("w", encoding="utf-8", newline="", errors="replace") as handle:
            writer = csv.writer(handle)
            writer.writerow(["index", "site", "title", "url", "words", "file"])
            for doc in self.saved:
                writer.writerow(
                    [
                        doc.index,
                        doc.site,
                        doc.title,
                        doc.url,
                        doc.words,
                        self._relative(doc),
                    ]
                )

    def _write_combined(self) -> None:
        path = self.config.out_dir / "all-articles.txt"
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        with path.open("w", encoding="utf-8", errors="replace") as handle:
            handle.write(f"Combined export - {len(self.saved)} articles - {stamp}\n")
            for doc in self.saved:
                handle.write("\n" + "=" * 78 + "\n\n")
                try:
                    handle.write(doc.path.read_text(encoding="utf-8", errors="replace"))
                except OSError:
                    handle.write(f"[could not read {doc.path.name}]\n")
        self._on_log(f"Combined file: {path.name}")


def run_crawl(config: CrawlConfig, **callbacks) -> list[SavedDoc]:
    """Convenience wrapper used by the CLI."""
    return Crawler(config, **callbacks).run()


def default_output_dir() -> Path:
    return Path.home() / "Documents" / "Scraped Articles"
