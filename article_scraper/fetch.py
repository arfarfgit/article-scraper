"""Polite HTTP fetching with gzip, retries, charset sniffing and robots.txt."""

from __future__ import annotations

import gzip
import re
import time
import urllib.error
import urllib.request
import urllib.robotparser
import zlib
from dataclasses import dataclass
from urllib.parse import urlsplit

__all__ = [
    "BotChallengeError",
    "FetchError",
    "FetchResult",
    "Fetcher",
    "USER_AGENT",
    "looks_like_challenge",
]

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0 Safari/537.36 ArticleScraper/1.0"
)

_META_CHARSET = re.compile(rb"""<meta[^>]+charset=["']?\s*([a-zA-Z0-9_\-]+)""", re.I)
_HTML_TYPES = ("text/html", "application/xhtml+xml", "application/xml", "text/xml")
_FATAL_CODES = (400, 401, 403, 404, 410, 451)

# Cloudflare-style interstitials, served instead of the page - often with 403/503
# and a body that only mentions a security check.
CHALLENGE_MARKERS = (
    "performing security verification",
    "verify you are human",
    "just a moment...",
    "checking your browser before accessing",
    "enable javascript and cookies to continue",
    "cf_chl_opt",
    "challenge-platform",
    "attention required! | cloudflare",
    "ddos protection by cloudflare",
    "ray id:",
)


def looks_like_challenge(html: str) -> bool:
    """True when a response is a bot-check page rather than the article."""
    head = html[:8000].lower()
    return any(marker in head for marker in CHALLENGE_MARKERS)


class FetchError(Exception):
    """Raised when a URL cannot be retrieved."""


class BotChallengeError(FetchError):
    """Raised when the site answered with a bot check instead of content."""


@dataclass
class FetchResult:
    url: str
    text: str
    content_type: str
    status: int

    @property
    def is_html(self) -> bool:
        return any(t in self.content_type for t in _HTML_TYPES)


def _body_is_challenge(exc) -> bool:
    """Look inside an HTTP error body before calling it a plain failure."""
    try:
        body = exc.read(8000)
    except Exception:
        return False
    if not body:
        return False
    return looks_like_challenge(body.decode("utf-8", "replace"))


def _decode_body(body: bytes, content_type: str) -> str:
    charset = ""
    match = re.search(r"charset=([\w\-]+)", content_type, re.I)
    if match:
        charset = match.group(1)

    if not charset:
        match = _META_CHARSET.search(body[:4096])
        if match:
            charset = match.group(1).decode("ascii", "ignore")

    for candidate in filter(None, [charset, "utf-8"]):
        try:
            return body.decode(candidate, errors="replace")
        except LookupError:
            continue
    return body.decode("utf-8", errors="replace")


class Fetcher:
    """Fetches pages while honouring robots.txt and a per-request delay."""

    def __init__(
        self,
        *,
        timeout: float = 20.0,
        delay: float = 1.0,
        respect_robots: bool = True,
        log=None,
    ) -> None:
        self.timeout = timeout
        self.delay = max(0.0, delay)
        self.respect_robots = respect_robots
        self.log = log or (lambda message: None)
        self._last_request = 0.0
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}

    # -- robots -----------------------------------------------------------
    def _robots_for(self, url: str):
        """Return parsed robots rules for the URL's host, or None for "no rules".

        We fetch the file ourselves instead of using ``RobotFileParser.read()``:
        the stdlib treats HTTP 401/403 as "disallow everything", which makes
        any site whose WAF rejects non-browser user agents on robots.txt look
        completely off limits. RFC 9309 says a 4xx robots.txt is simply
        "unavailable", so we follow that.
        """
        parts = urlsplit(url)
        base = f"{parts.scheme}://{parts.netloc}"
        if base in self._robots:
            return self._robots[base]

        parser = None
        try:
            request = urllib.request.Request(
                base + "/robots.txt",
                headers={"User-Agent": USER_AGENT, "Accept": "text/plain,*/*"},
            )
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                body = response.read()
                encoding = response.headers.get("Content-Encoding", "").lower()
            text = _decode_body(_decompress(body, encoding), "text/plain")
            parser = urllib.robotparser.RobotFileParser()
            parser.parse(text.splitlines())
        except urllib.error.HTTPError as exc:
            parser = None
            if exc.code >= 500:
                self.log(f"robots.txt unreachable ({exc.code}) - no rules applied")
        except Exception:
            parser = None

        self._robots[base] = parser
        return parser

    def allowed(self, url: str) -> bool:
        if not self.respect_robots:
            return True
        parser = self._robots_for(url)
        if parser is None:
            return True
        try:
            return parser.can_fetch("ArticleScraper", url)
        except Exception:
            return True

    # -- throttling -------------------------------------------------------
    def _wait_turn(self) -> None:
        if self.delay <= 0:
            return
        remaining = self.delay - (time.monotonic() - self._last_request)
        if remaining > 0:
            time.sleep(remaining)

    # -- fetching ---------------------------------------------------------
    def fetch(self, url: str, *, attempts: int = 3) -> FetchResult:
        last_error: Exception | str = "unknown error"

        for attempt in range(1, attempts + 1):
            self._wait_turn()
            request = urllib.request.Request(
                url,
                headers={
                    "User-Agent": USER_AGENT,
                    "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.8",
                    "Accept-Encoding": "gzip, deflate",
                    "Accept-Language": "en-US,en;q=0.9",
                    "Connection": "close",
                },
            )
            try:
                self._last_request = time.monotonic()
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    body = response.read()
                    content_type = response.headers.get("Content-Type", "").lower()
                    status = getattr(response, "status", 200)
                    final_url = response.geturl()
                    encoding = response.headers.get("Content-Encoding", "").lower()
                return FetchResult(
                    url=final_url,
                    text=_decode_body(_decompress(body, encoding), content_type),
                    content_type=content_type,
                    status=status,
                )
            except urllib.error.HTTPError as exc:
                last_error = exc
                if exc.code in (401, 403, 429, 503) and _body_is_challenge(exc):
                    raise BotChallengeError(
                        f"bot check, HTTP {exc.code}"
                    ) from exc
                if exc.code in _FATAL_CODES or attempt == attempts:
                    raise FetchError(f"HTTP {exc.code} for {url}") from exc
            except urllib.error.URLError as exc:
                last_error = exc
                if attempt == attempts:
                    raise FetchError(f"Connection failed: {exc.reason} ({url})") from exc
            except Exception as exc:  # timeouts, malformed responses, ...
                last_error = exc
                if attempt == attempts:
                    raise FetchError(f"{type(exc).__name__}: {exc} ({url})") from exc

            time.sleep(min(2.0 * attempt, 6.0))

        raise FetchError(f"Could not fetch {url}: {last_error}")

    def fetch_binary(self, url: str) -> bytes:
        """Raw bytes, used for compressed sitemaps."""
        self._wait_turn()
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        self._last_request = time.monotonic()
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                body = response.read()
                encoding = response.headers.get("Content-Encoding", "").lower()
        except Exception as exc:
            raise FetchError(f"{type(exc).__name__}: {exc} ({url})") from exc
        return _decompress(body, encoding)


def _decompress(body: bytes, encoding: str) -> bytes:
    if encoding == "gzip":
        try:
            return gzip.decompress(body)
        except OSError:
            return body
    if encoding == "deflate":
        try:
            return zlib.decompress(body)
        except zlib.error:
            try:
                return zlib.decompress(body, -zlib.MAX_WBITS)
            except zlib.error:
                return body
    return body
