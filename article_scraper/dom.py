"""A tiny, dependency-free HTML tree builder built on top of ``html.parser``.

Only what we need for article extraction exists here: a forgiving tree, text
gathering, and iteration in document order.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser

__all__ = [
    "Node",
    "parse",
    "BLOCK_TAGS",
    "WS_RE",
    "normalize_space",
]

VOID_TAGS = frozenset(
    "area base br col embed hr img input link meta param source track wbr".split()
)

BLOCK_TAGS = frozenset(
    "address article aside blockquote caption details div dl dd dt fieldset "
    "figcaption figure footer form h1 h2 h3 h4 h5 h6 header hgroup hr li main "
    "nav ol p pre section table tbody td tfoot th thead tr ul".split()
)

# Opening these implicitly closes a still-open sibling of the same kind.
IMPLIED_END = {
    "p": frozenset({"p"}),
    "li": frozenset({"li"}),
    "dt": frozenset({"dt", "dd"}),
    "dd": frozenset({"dt", "dd"}),
    "tr": frozenset({"tr", "td", "th", "caption"}),
    "td": frozenset({"td", "th"}),
    "th": frozenset({"td", "th"}),
    "option": frozenset({"option"}),
    "optgroup": frozenset({"option", "optgroup"}),
}

# Content inside these is never useful text, so we do not even build nodes.
RAW_SKIP = frozenset(
    "script style noscript svg canvas template iframe object embed math".split()
)

WS_RE = re.compile(r"\s+")


def normalize_space(text: str) -> str:
    """Collapse every run of whitespace into a single space."""
    return WS_RE.sub(" ", text).strip()


class Node:
    """An element node. Text children are plain ``str``."""

    __slots__ = ("tag", "attrs", "children", "parent")

    def __init__(self, tag: str, attrs: dict | None = None) -> None:
        self.tag = tag
        self.attrs = attrs or {}
        self.children: list[Node | str] = []
        self.parent: Node | None = None

    # -- construction -----------------------------------------------------
    def add_child(self, child: "Node") -> None:
        child.parent = self
        self.children.append(child)

    def add_text(self, text: str) -> None:
        if not text:
            return
        if self.children and isinstance(self.children[-1], str):
            self.children[-1] += text
        else:
            self.children.append(text)

    # -- attribute helpers ------------------------------------------------
    def get(self, name: str, default: str = "") -> str:
        value = self.attrs.get(name)
        return default if value is None else value

    @property
    def classes(self) -> set[str]:
        return set(self.get("class").split())

    @property
    def ident(self) -> str:
        return self.get("id")

    def describe(self) -> str:
        return f"{self.get('class')} {self.get('id')}".strip()

    # -- traversal --------------------------------------------------------
    def iter(self):
        """Yield this node and every element descendant, in document order."""
        stack = [self]
        while stack:
            node = stack.pop()
            yield node
            for child in reversed(node.children):
                if isinstance(child, Node):
                    stack.append(child)

    def find_all(self, tags) -> list["Node"]:
        return [n for n in self.iter() if n.tag in tags]

    def text(self) -> str:
        """Collapsed visible text of every descendant."""
        parts: list[str] = []

        def walk(node: "Node") -> None:
            for child in node.children:
                if isinstance(child, str):
                    parts.append(child)
                else:
                    block = child.tag in BLOCK_TAGS
                    if block:
                        parts.append(" ")
                    walk(child)
                    if block:
                        parts.append(" ")

        walk(self)
        return normalize_space("".join(parts))

    def raw_text(self) -> str:
        """Text with its original whitespace, for ``<pre>`` style content."""
        parts: list[str] = []

        def walk(node: "Node") -> None:
            for child in node.children:
                if isinstance(child, str):
                    parts.append(child)
                else:
                    walk(child)

        walk(self)
        return "".join(parts)

    def has_block_child(self) -> bool:
        return any(isinstance(c, Node) and c.tag in BLOCK_TAGS for c in self.children)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<Node {self.tag} class={self.get('class')!r}>"


class _TreeBuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Node("#document")
        self._stack: list[Node] = [self.root]
        self._skip_tag: str | None = None
        self._skip_depth = 0

    # -- helpers ----------------------------------------------------------
    @property
    def _current(self) -> Node:
        return self._stack[-1]

    def _close_implied(self, tag: str) -> None:
        closers = IMPLIED_END.get(tag)
        if not closers:
            return
        while len(self._stack) > 1 and self._stack[-1].tag in closers:
            self._stack.pop()

    # -- HTMLParser hooks -------------------------------------------------
    def handle_starttag(self, tag, attrs):
        if self._skip_tag is not None:
            if tag == self._skip_tag:
                self._skip_depth += 1
            return
        if tag in RAW_SKIP:
            self._skip_tag = tag
            self._skip_depth = 1
            return

        self._close_implied(tag)
        node = Node(tag, {k: ("" if v is None else v) for k, v in attrs})
        self._current.add_child(node)
        if tag not in VOID_TAGS:
            self._stack.append(node)

    def handle_endtag(self, tag):
        if self._skip_tag is not None:
            if tag == self._skip_tag:
                self._skip_depth -= 1
                if self._skip_depth <= 0:
                    self._skip_tag = None
                    self._skip_depth = 0
            return
        if tag in VOID_TAGS:
            return
        for index in range(len(self._stack) - 1, 0, -1):
            if self._stack[index].tag == tag:
                del self._stack[index:]
                return

    def handle_data(self, data):
        if self._skip_tag is not None:
            return
        self._current.add_text(data)


def parse(html: str) -> Node:
    """Parse ``html`` into a tree whose root is a ``#document`` node."""
    builder = _TreeBuilder()
    try:
        builder.feed(html)
        builder.close()
    except Exception:  # html.parser is forgiving, but never let a page crash us
        pass
    return builder.root
