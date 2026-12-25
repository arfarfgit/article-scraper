"""Turn an HTML document into a title, metadata and readable body text."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit

from .dom import BLOCK_TAGS, Node, normalize_space, parse

__all__ = ["Article", "extract_article", "collect_links"]

# Never remove these, whatever their attributes say.
ROOT_TAGS = frozenset({"#document", "html", "body"})

# Elements that are boilerplate on essentially every site.
JUNK_TAGS = frozenset(
    "script style noscript svg canvas template iframe object embed form button "
    "select textarea input nav header footer aside menu dialog figure".split()
)

# class/id tokens that mean "furniture" only when they *are* the whole token.
# Kept separate from the regex so a skin feature flag such as
# ``vector-feature-toc-pinned-clientpref-1`` cannot be mistaken for a table of
# contents.
EXACT_JUNK_CLASSES = frozenset(
    {
        "ad", "ads", "advert", "advertisement", "adunit", "adsense", "banner",
        "cookie", "cookies", "consent", "newsletter", "share", "sharing",
        "social", "promo", "promotion", "sponsor", "sponsored", "related",
        "comments", "comment", "sidebar", "widgets", "widget", "popup", "modal",
        "overlay", "breadcrumb", "breadcrumbs", "pagination", "pager", "nav",
        "navbar", "navigation", "menu", "toolbar", "masthead", "skip", "toc",
        "tags", "keywords", "metadata", "catlinks", "printfooter", "noprint",
        "navbox", "infobox", "footer", "header", "hidden",
    }
)

# Multi-character hints: safe to match inside hyphenated class names.
JUNK_HINT = re.compile(
    r"(?:^|[-_\s])(?:advert\w*|adsense|adslot|ad-slot|advert\w*|banner\w*|"
    r"cookie\w*|consent|newsletter|subscribe\w*|signup|share\w*|social\w*|"
    r"promo\w*|sponsor\w*|related|recommend\w*|comments?|disqus|sidebar|"
    r"widget\w*|popup|modal|overlay|breadcrumb\w*|pagination|pager|navbar|"
    r"toolbar|masthead|sr-only|visually-hidden|catlinks|mw-editsection|"
    r"navbox|infobox|noprint|printfooter|mw-jump|article-tags|post-tags|"
    r"tag-list|author-bio|author-box|about-author|metadata|affiliate\w*|"
    r"disclosure|cta|kit-embed|product-?card|product-?box|price-?box|"
    r"deal-?box|coupon)"
    r"(?:[-_\s]|$)",
    re.IGNORECASE,
)

# class/id fragments that mark the real content.
CONTENT_HINT = re.compile(
    r"(?:^|[-_\s])(?:article|content|post|entry|story|body|text|prose|markdown|"
    r"articlebody|article-body|post-body|entry-content|post-content)(?:[-_\s]|$)",
    re.IGNORECASE,
)

# Elements whose text we emit, in document order.
EMIT_TAGS = frozenset(
    "p li h1 h2 h3 h4 h5 h6 blockquote pre dd dt summary figcaption".split()
)

# Text blocks used to score container candidates.
SCORE_TAGS = frozenset("p li h1 h2 h3 h4 h5 h6 blockquote pre dd td th".split())

CANDIDATE_TAGS = frozenset("article main section div td body #document".split())

# Short lines that are almost always UI furniture rather than prose.
UI_LINE = re.compile(
    r"^(?:read more|read next|share(?: this)?|advertisement|sponsored|subscribe|"
    r"sign in|log in|sign up|cookies?|accept all|skip to content|"
    r"click here|back to top|print|email|tweet|copy link)\W*$",
    re.IGNORECASE,
)

# Commercial boilerplate: affiliate notes, buy buttons, price cells, and the
# price/cost tables that turn a guide into a shopping list.
DISCLOSURE_RE = re.compile(
    r"\b(?:affiliate|affiliates|commission|sponsored|paid partnership|"
    r"amazon associate)\b",
    re.IGNORECASE,
)

CTA_LINE = re.compile(
    r"^(?:buy(?:\s+now)?|shop\s+now|add\s+to\s+(?:cart|basket)|"
    r"check(?:\s+the)?(?:\s+current)?\s+price|see\s+(?:the\s+)?price|"
    r"view\s+(?:on|at)\s+amazon|get\s+it\s+on\s+amazon|check\s+it\s+out|"
    r"learn\s+more|read\s+more|view\s+deal|grab\s+(?:yours|it)|"
    r"buy\s+on\s+amazon|shop\s+the\s+kit)\b.{0,60}$",
    re.IGNORECASE,
)

MONEY_LINE = re.compile(
    r"^(?:[$€£]\s?\d[\d.,]*(?:\s*(?:-|–|—|to)\s*[$€£]?\s?\d[\d.,]*)?|free)$",
    re.IGNORECASE,
)

BARE_URL_LINE = re.compile(
    r"^(?:https?://|www\.)\S+$|^[\w-]+(?:\.[\w-]+){1,3}(?:/\S*)?$",
    re.IGNORECASE,
)

COMMERCIAL_TABLE = re.compile(
    r"\b(?:price|prices|cost|costs|buy|buying|shop|deals?|budget|"
    r"purchase|where\s+to\s+buy|amazon)\b",
    re.IGNORECASE,
)


@dataclass
class Article:
    url: str
    title: str = ""
    author: str = ""
    published: str = ""
    site_name: str = ""
    body: str = ""
    word_count: int = 0
    links: list[str] = field(default_factory=list)
    link_count: int = 0
    link_density: float = 0.0

    @property
    def is_listing(self) -> bool:
        """True for section pages, tag pages and other link-heavy indexes.

        Calibrated against real pages: a news front page shows roughly 0.24
        link text density and 8 links per 100 words, while its articles sit
        near 0.03 and 2.
        """
        if self.word_count == 0 or self.link_count < 20:
            return False
        return (
            self.link_density >= 0.18
            or self.link_count / self.word_count >= 0.05
        )


# --------------------------------------------------------------------------
# tree pruning
# --------------------------------------------------------------------------

def _is_junk_element(node: Node) -> bool:
    if node.tag in ROOT_TAGS:
        return False
    if node.tag in JUNK_TAGS:
        return True
    if node.classes & EXACT_JUNK_CLASSES:
        return True
    hint = node.describe()
    if hint and JUNK_HINT.search(hint):
        return True
    if "hidden" in node.attrs or node.attrs.get("aria-hidden") == "true":
        return True
    style = node.get("style").replace(" ", "").lower()
    return "display:none" in style or "visibility:hidden" in style


def _prune(node: Node, use_hints: bool = True) -> None:
    kept: list[Node | str] = []
    for child in node.children:
        if isinstance(child, Node):
            junk = (
                child.tag in JUNK_TAGS
                if not use_hints
                else _is_junk_element(child)
            )
            if junk:
                continue
            _prune(child, use_hints)
        kept.append(child)
    node.children = kept


# --------------------------------------------------------------------------
# metadata
# --------------------------------------------------------------------------

def _meta_map(root: Node) -> dict[str, str]:
    found: dict[str, str] = {}
    for node in root.iter():
        if node.tag != "meta":
            continue
        key = (node.get("property") or node.get("name") or node.get("itemprop")).lower()
        value = node.get("content").strip()
        if key and value and key not in found:
            found[key] = value
    return found


LD_JSON_BLOCK = re.compile(
    r'<script[^>]+type\s*=\s*["\']application/ld\+json["\'][^>]*>(.*?)</script>',
    re.S | re.I,
)


def _ld_objects(raw_html: str):
    """Yield every JSON-LD object found in the document."""
    for match in LD_JSON_BLOCK.finditer(raw_html):
        try:
            payload = json.loads(match.group(1).strip())
        except ValueError:
            continue
        yield from _iter_ld(payload)


def _iter_ld(payload):
    if isinstance(payload, list):
        for item in payload:
            yield from _iter_ld(item)
    elif isinstance(payload, dict):
        graph = payload.get("@graph")
        if isinstance(graph, list):
            for item in graph:
                yield from _iter_ld(item)
        yield payload


def _ld_name(value) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        return str(value.get("name") or "").strip()
    if isinstance(value, list):
        for item in value:
            name = _ld_name(item)
            if name:
                return name
    return ""


def _ld_fields(raw_html: str) -> dict[str, str]:
    """Pull headline/author/datePublished out of JSON-LD markup."""
    found: dict[str, str] = {}
    for obj in _ld_objects(raw_html):
        if not found.get("title"):
            found["title"] = _ld_name(obj.get("headline") or obj.get("name"))
        if not found.get("author"):
            found["author"] = _ld_name(obj.get("author") or obj.get("creator"))
        if not found.get("published"):
            found["published"] = str(
                obj.get("datePublished") or obj.get("dateCreated") or ""
            ).strip()
    return {k: v for k, v in found.items() if v}


def _pretty_from_url(value: str) -> str:
    """Turn a profile URL such as /author/adrian-horton into "Adrian Horton"."""
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https"):
        return ""
    slug = parts.path.rstrip("/").rsplit("/", 1)[-1]
    if not slug:
        return ""
    words = [w for w in re.split(r"[-_.]", slug) if w and not w.isdigit()]
    name = " ".join(w.capitalize() for w in words)
    return name if len(name) > 2 else ""


def _strip_site_suffix(title: str, site_name: str) -> str:
    if not title:
        return title
    for sep in (" | ", " - ", " — ", " · ", " :: ", " » "):
        if sep in title:
            head, _, tail = title.rpartition(sep)
            if tail.strip().lower() == site_name.strip().lower() and head.strip():
                return head.strip()
            if len(title) > 70 and len(head.strip()) >= 12:
                return head.strip()
    return title


def _first_text(root: Node, tags) -> str:
    for node in root.iter():
        if node.tag in tags:
            text = node.text()
            if text:
                return text
    return ""


def _extract_title(
    root: Node, meta: dict[str, str], body_node: Node | None, ld_title: str = ""
) -> str:
    site_name = meta.get("og:site_name", "")

    for key in ("og:title", "twitter:title", "headline"):
        candidate = meta.get(key, "").strip()
        if candidate:
            return _strip_site_suffix(candidate, site_name)

    if ld_title and len(ld_title) < 300:
        return _strip_site_suffix(ld_title, site_name)

    if body_node is not None:
        heading = _first_text(body_node, {"h1"}) or _first_text(body_node, {"h2"})
        if heading and len(heading) < 300:
            return heading

    doc_title = _first_text(root, {"title"})
    if doc_title:
        return _strip_site_suffix(doc_title, site_name)
    return _first_text(root, {"h1"})


def _extract_author(root: Node, meta: dict[str, str], ld_author: str = "") -> str:
    for key in ("author", "byl"):
        value = meta.get(key, "").strip()
        if value and not value.lower().startswith("http"):
            return value[:160]

    if ld_author:
        return ld_author[:160]

    for key in ("article:author", "creator"):
        value = meta.get(key, "").strip()
        if not value:
            continue
        pretty = _pretty_from_url(value)
        if pretty:
            return pretty

    handle = meta.get("twitter:creator", "").strip()
    if handle:
        return handle[:160]

    for node in root.iter():
        hint = node.describe().lower()
        if node.tag in ("a", "span", "div", "p") and (
            "author" in hint or "byline" in hint
        ):
            text = node.text()
            if 2 < len(text) < 160:
                return text
    return ""


def _extract_published(
    root: Node, meta: dict[str, str], ld_published: str = ""
) -> str:
    for key in (
        "article:published_time",
        "article:modified_time",
        "datepublished",
        "date",
        "pubdate",
        "publish-date",
    ):
        value = meta.get(key, "").strip()
        if value:
            return value
    if ld_published:
        return ld_published
    for node in root.iter():
        if node.tag == "time":
            value = (node.get("datetime") or node.text()).strip()
            if value:
                return value
    return ""


# --------------------------------------------------------------------------
# body scoring
# --------------------------------------------------------------------------

def _leaf_blocks(node: Node):
    for candidate in node.iter():
        if candidate is node or candidate.tag not in SCORE_TAGS:
            continue
        if any(d.tag in BLOCK_TAGS for d in candidate.iter() if d is not candidate):
            continue
        yield candidate


def _score(node: Node) -> float:
    text_len = 0
    link_len = 0
    for block in _leaf_blocks(node):
        text = block.text()
        if not text:
            continue
        text_len += min(len(text), 600)
        link_len += sum(len(a.text()) for a in block.iter() if a is not block and a.tag == "a")

    if not text_len:
        # Markup that uses divs instead of paragraphs still has to score.
        full = len(node.text())
        if full < 200:
            return 0.0
        text_len = full * 0.5
        link_len = sum(len(a.text()) for a in node.iter() if a is not node and a.tag == "a")

    link_density = min(link_len / max(text_len, 1), 1.0)
    score = text_len * (1.0 - 0.85 * link_density)
    hint = node.describe()
    if hint:
        if CONTENT_HINT.search(hint):
            score *= 1.3
        if JUNK_HINT.search(hint):
            score *= 0.35
    return score


def _best_container(root: Node) -> Node | None:
    best: Node | None = None
    best_score = 0.0
    for node in root.iter():
        if node is not root and node.tag not in CANDIDATE_TAGS:
            continue
        score = _score(node)
        if score > best_score:
            best, best_score = node, score
    return best


# --------------------------------------------------------------------------
# body rendering
# --------------------------------------------------------------------------

def _inside_table(node: Node) -> bool:
    parent = node.parent
    while parent is not None:
        if parent.tag == "table":
            return True
        parent = parent.parent
    return False


def _table_rows(table: Node, strip_commercial: bool) -> list[str]:
    """One line per table row: "Item | cost | note" instead of one cell per line."""
    rows: list[str] = []
    for row in table.iter():
        if row.tag != "tr":
            continue
        cells = [
            cell.text()
            for cell in row.children
            if isinstance(cell, Node) and cell.tag in ("td", "th")
        ]
        cells = [cell for cell in cells if cell]
        if cells:
            rows.append(" | ".join(cells))

    if strip_commercial and rows and COMMERCIAL_TABLE.search(rows[0]):
        return []  # a price/cost table is a shopping list, not prose
    return rows


def _anchor_ratio(node: Node, text: str) -> float:
    if not text:
        return 0.0
    anchored = sum(
        len(anchor.text()) for anchor in node.iter() if anchor is not node and anchor.tag == "a"
    )
    return min(1.0, anchored / len(text))


def _keep_line(text: str, strip_commercial: bool) -> bool:
    if len(text) < 2:
        return False
    if UI_LINE.match(text):
        return False
    if not strip_commercial:
        return True
    if len(text) < 240 and DISCLOSURE_RE.search(text):
        return False
    if CTA_LINE.match(text):
        return False
    if MONEY_LINE.match(text):
        return False
    if BARE_URL_LINE.match(text):
        return False
    return True


def _append(out: list[str], seen: set[str], text: str) -> None:
    key = text.lower()
    if key in seen:
        return
    seen.add(key)
    out.append(text)


def _render_body(container: Node, strip_commercial: bool = True) -> str:
    out: list[str] = []
    seen: set[str] = set()

    for node in container.iter():
        if node is container:
            continue

        if node.tag == "table":
            if _inside_table(node):
                continue
            for block in _table_rows(node, strip_commercial):
                _append(out, seen, block)
            continue

        if node.tag not in EMIT_TAGS:
            continue
        if any(d.tag in BLOCK_TAGS for d in node.iter() if d is not node):
            continue  # a wrapper; its children get emitted instead

        if node.tag == "pre":
            text = node.raw_text().rstrip()
            text = "\n".join(line.rstrip() for line in text.splitlines()).strip("\n")
        else:
            text = node.text()

        if not _keep_line(text, strip_commercial):
            continue
        if strip_commercial and _anchor_ratio(node, text) >= 0.85:
            continue  # a paragraph that is nothing but a link

        if node.tag in ("h1", "h2"):
            text = "## " + text
        elif node.tag in ("h3", "h4", "h5", "h6"):
            text = "### " + text
        _append(out, seen, text)

    return "\n\n".join(out)


def _harvest_text(container: Node, strip_commercial: bool = True) -> str:
    """Text harvest for markup without semantic paragraph tags.

    Runs of text are split at block boundaries; text inside links is dropped so
    menus do not leak into the article.
    """
    paragraphs: list[str] = []
    buffer: list[str] = []

    def flush() -> None:
        if not buffer:
            return
        text = normalize_space(" ".join(buffer))
        buffer.clear()
        if len(text) >= 2 and not UI_LINE.match(text):
            paragraphs.append(text)

    def walk(node: Node, in_link: bool) -> None:
        for child in node.children:
            if isinstance(child, str):
                if not in_link:
                    buffer.append(child)
                continue
            block = child.tag in BLOCK_TAGS
            if block:
                flush()
            walk(child, in_link or child.tag == "a")
            if block:
                flush()

    walk(container, container.tag == "a")
    flush()

    deduped: list[str] = []
    seen: set[str] = set()
    for paragraph in paragraphs:
        if not _keep_line(paragraph, strip_commercial):
            continue
        key = paragraph.lower()
        if key in seen:
            continue
        seen.add(key)
        deduped.append(paragraph)
    return "\n\n".join(deduped)


def _fallback_body(root: Node, strip_commercial: bool = True) -> str:
    paragraphs = []
    for node in root.iter():
        if node.tag in ("p", "li", "blockquote", "pre"):
            if any(d.tag in BLOCK_TAGS for d in node.iter() if d is not node):
                continue
            text = node.text()
            if _keep_line(text, strip_commercial):
                paragraphs.append(text)
    return "\n\n".join(paragraphs)


# --------------------------------------------------------------------------
# links
# --------------------------------------------------------------------------

def collect_links(root: Node, base_url: str) -> list[str]:
    links: list[str] = []
    seen: set[str] = set()
    for node in root.iter():
        if node.tag != "a":
            continue
        href = node.get("href").strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:", "data:")):
            continue
        absolute = urljoin(base_url, href)
        parts = urlsplit(absolute)
        if parts.scheme not in ("http", "https"):
            continue
        clean = parts._replace(fragment="").geturl()
        if clean in seen:
            continue
        seen.add(clean)
        links.append(clean)
    return links


# --------------------------------------------------------------------------
# entry point
# --------------------------------------------------------------------------

def extract_article(
    html: str, url: str, *, strip_commercial: bool = True
) -> Article:
    article = Article(url=url)
    ld = _ld_fields(html)
    root = parse(html)

    meta = _meta_map(root)
    article.site_name = meta.get("og:site_name", "").strip()

    canonical = ""
    for node in root.iter():
        if node.tag == "link" and node.get("rel").lower() == "canonical":
            href = node.get("href").strip()
            if href:
                canonical = urljoin(url, href)
            break
    if canonical:
        article.url = canonical

    # Links are harvested before pruning so no navigation is lost.
    article.links = collect_links(root, url)

    text_before = len(root.text())
    _prune(root, use_hints=True)
    if text_before and len(root.text()) < text_before * 0.4:
        # Something matched far too broadly; retry with tag-only pruning.
        root = parse(html)
        _prune(root, use_hints=False)

    container = _best_container(root)
    body = (
        _render_body(container, strip_commercial) if container is not None else ""
    )
    if container is not None:
        harvested = _harvest_text(container, strip_commercial)
        if len(harvested) > max(len(body) * 1.4, 200):
            body = harvested
    if len(body) < 200:
        fallback = _fallback_body(root, strip_commercial)
        if len(fallback) > len(body):
            body = fallback

    article.title = normalize_space(
        _extract_title(root, meta, container, ld.get("title", ""))
    )
    article.author = normalize_space(
        _extract_author(root, meta, ld.get("author", ""))
    )
    article.published = normalize_space(
        _extract_published(root, meta, ld.get("published", ""))
    )
    article.body = body
    article.word_count = len(body.split())

    if container is not None:
        container_text = len(container.text())
        anchor_text = sum(
            len(anchor.text()) for anchor in container.iter() if anchor.tag == "a"
        )
        article.link_count = sum(1 for anchor in container.iter() if anchor.tag == "a")
        article.link_density = round(
            min(1.0, anchor_text / container_text) if container_text else 0.0, 3
        )
    return article
