"""Phase 1: clean + extract title, meta, headings, main text, JSON-LD, author/date, outbound links.

Two tools, two jobs:
  - trafilatura finds the *main content* and drops boilerplate (nav, footer, cookie banners,
    sidebars). Its markdown output keeps `##` heading markers and lists, which chunking needs.
  - BeautifulSoup reads the *page structure* the rules check: <title>, meta tags, the full
    H1–H3 outline, JSON-LD blocks. trafilatura throws most of that away, by design.

DOM fallback: on some marketing pages trafilatura keeps the text but loses every heading, which
would leave chunking nothing to split on. If that happens and the page clearly has headings, the
main text is rebuilt from the DOM in document order instead (`main_source = "dom_fallback"`).

Signal sources: author and dates can come from markup (JSON-LD, meta tags, rel=author) or from
trafilatura's text heuristics. Heuristic guesses are often wrong (a name from a testimonial, the
copyright year as a date), so every value records where it came from and the rules can treat a
guess as a weaker signal than markup an AI crawler can read directly.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from urllib.parse import urljoin, urlsplit

import trafilatura
from bs4 import BeautifulSoup, Comment, NavigableString, Tag

from core.errors import UnreadablePage

# JS-rendered detection (PRD §4.2)
THIN_WORDS = 150  # below this, warn if the page also looks script-heavy
EMPTY_WORDS = 30  # below this, there is nothing to audit: 422
LARGE_HTML_BYTES = 30_000
SCRIPT_HEAVY_RATIO = 0.30  # inline script characters / total HTML characters
SCRIPT_HEAVY_COUNT = 20
SPA_ROOT_IDS = ("root", "__next", "app", "__nuxt", "svelte", "___gatsby")

# DOM fallback
FALLBACK_MIN_HEADINGS = 3  # page must have at least this many H1–H3 for the fallback to make sense
FALLBACK_MIN_WORD_RATIO = 0.5  # fallback text must keep at least half of trafilatura's words

JS_WARNING = (
    "Page content appears to load via JavaScript; this audit can only read server-rendered HTML."
)

_WS = re.compile(r"\s+")
_SPACE_BEFORE_PUNCT = re.compile(r"\s+([,.;:!?)])")
_MD_LINK = re.compile(r"(?<!!)\[([^\]]*)\]\(\s*([^)\s]+)[^)]*\)")
_MD_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_MD_HEADING = re.compile(r"^#{1,6} ", re.M)
_WORD = re.compile(r"\w+(?:[-'’]\w+)*")
_TWO_PART_SUFFIXES = {"co", "com", "org", "net", "ac", "gov", "edu", "ltd", "plc"}
_SOCIAL_WORDS = {"x", "twitter", "github", "linkedin", "mastodon", "bluesky", "homepage",
                 "facebook", "instagram", "youtube", "website", "threads"}

# never visible as page text
_INVISIBLE_TAGS = {"script", "style", "noscript", "template", "svg", "button", "select", "iframe", "head"}
# page chrome, skipped by the DOM fallback
_CHROME_TAGS = {"nav", "aside", "form", "dialog"}
_HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
_TEXT_BLOCKS = {"p", "li", "blockquote", "td", "th", "dd", "dt", "figcaption", "pre"}


@dataclass
class Extracted:
    url: str
    title: str | None
    meta_description: str | None
    canonical: str | None
    lang: str | None
    headings: list[dict]  # [{"level": 1-3, "text": str}] in document order, whole page
    main_markdown: str  # main content with heading markers, input for chunking
    main_text: str  # same content as plain text
    main_source: str  # "trafilatura" | "dom_fallback"
    word_count: int
    jsonld_types: list[str]
    author: str | None
    published: str | None
    modified: str | None
    signal_sources: dict  # {"author"|"published"|"modified": "jsonld"|"meta"|"rel"|"heuristic"|None}
    outbound_links: int  # links in the main content pointing to another site
    html_bytes: int
    script_count: int
    script_bytes: int
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


# ---------------------------------------------------------------- small helpers


def _clean(text: str | None) -> str | None:
    if text is None:
        return None
    text = _SPACE_BEFORE_PUNCT.sub(r"\1", _WS.sub(" ", text)).strip()
    return text or None


def _is_hidden(tag: Tag) -> bool:
    if tag.has_attr("hidden") or (tag.get("aria-hidden") or "").lower() == "true":
        return True
    return bool(re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", tag.get("style") or "", re.I))


def visible_text(tag: Tag, md_links: bool = False) -> str:
    """Text a reader would see: skips scripts, buttons, hidden and aria-hidden elements.

    With md_links=True, links come out as [text](href) so outbound links can be counted later.
    """
    parts: list[str] = []
    for child in tag.children:
        if isinstance(child, Comment):
            continue
        if isinstance(child, NavigableString):
            parts.append(str(child))
        elif isinstance(child, Tag):
            if child.name in _INVISIBLE_TAGS or _is_hidden(child):
                continue
            if child.name == "br":
                parts.append(" ")
            elif md_links and child.name == "a" and child.get("href"):
                text = _clean(visible_text(child))
                if text:
                    parts.append(f" [{text}]({child['href'].strip()}) ")
            else:
                parts.append(" " + visible_text(child, md_links) + " ")
    return _clean("".join(parts)) or ""


def _meta(soup: BeautifulSoup, *, name: str | None = None, prop: str | None = None, itemprop: str | None = None):
    """Content of the first <meta> whose name/property/itemprop matches (case-insensitive)."""
    for tag in soup.find_all("meta"):
        if name and (tag.get("name") or "").lower() == name:
            pass
        elif prop and (tag.get("property") or "").lower() == prop:
            pass
        elif itemprop and (tag.get("itemprop") or "").lower() == itemprop:
            pass
        else:
            continue
        value = _clean(tag.get("content"))
        if value:
            return value
    return None


def _first(*candidates: tuple[str, str | None]) -> tuple[str | None, str | None]:
    """First (value, source) pair with a value, else (None, None)."""
    for source, value in candidates:
        if value:
            return value, source
    return None, None


def _clean_heuristic_author(name: str | None) -> str | None:
    """trafilatura sometimes glues social link labels onto a byline: 'Jane Doe X GitHub LinkedIn'."""
    if not name:
        return None
    words = name.split()
    while words and words[-1].lower() in _SOCIAL_WORDS:
        words.pop()
    return " ".join(words) or None


def site_key(host: str) -> str:
    """Rough 'same site' key: blog.example.com and www.example.com both give example.com.

    Handles two-part country suffixes like .co.uk without a full public-suffix list; good enough
    to tell "links to another site" from "links within this site".
    """
    labels = host.lower().strip(".").split(".")
    if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in _TWO_PART_SUFFIXES:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


_MD_ESCAPE = re.compile(r"\\([\\`*_{}\[\]()#+\-.!|~>&<\s])")


def markdown_to_text(md: str) -> str:
    text = _MD_IMAGE.sub("", md)
    text = _MD_LINK.sub(r"\1", text)
    text = re.sub(r"^\s{0,3}(#{1,6}|[-*+]|\d+[.)]|>)\s+", "", text, flags=re.M)
    # emphasis markers sit at word edges (*bold*, _it_); underscores inside words (user_id) and
    # escaped characters (\*) stay
    # removed outright, not replaced by a space: "**stale**." must become "stale." not "stale ."
    text = re.sub(r"(?<![\w\\])[*_]+|(?<!\\)[*_]+(?!\w)", "", text)
    text = re.sub(r"(?<!\\)`+", "", text)  # inline code: "`fetch()`." -> "fetch()."
    text = re.sub(r"(?<!\\)\|+", " ", text)  # table cell separators
    # undo markdown escapes last ("\*" -> "*", "\&" -> "&"); a backslash before a space is dropped
    text = _MD_ESCAPE.sub(lambda m: " " if m.group(1).isspace() else m.group(1), text)
    return re.sub(r"[ \t]+", " ", text).strip()


def count_words(text: str) -> int:
    return len(_WORD.findall(text))


# ---------------------------------------------------------------- JSON-LD


def _walk_jsonld(node, types: list[str], found: dict):
    if isinstance(node, list):
        for item in node:
            _walk_jsonld(item, types, found)
        return
    if not isinstance(node, dict):
        return
    t = node.get("@type")
    for name in t if isinstance(t, list) else [t]:
        if isinstance(name, str) and name not in types:
            types.append(name)
    for key in ("author", "datePublished", "dateModified"):
        if key in node and key not in found:
            found[key] = node[key]
    for value in node.values():
        if isinstance(value, (dict, list)):
            _walk_jsonld(value, types, found)


def _jsonld_author_name(value) -> str | None:
    if isinstance(value, str):
        return _clean(value)
    if isinstance(value, dict):
        return _clean(value.get("name")) if isinstance(value.get("name"), str) else None
    if isinstance(value, list):
        names = [n for n in (_jsonld_author_name(v) for v in value) if n]
        return ", ".join(names) or None
    return None


def parse_jsonld(soup: BeautifulSoup) -> tuple[list[str], dict]:
    """Return (all @type values, first author/datePublished/dateModified seen). Bad JSON is skipped."""
    types: list[str] = []
    found: dict = {}
    for tag in soup.find_all("script", attrs={"type": re.compile(r"application/ld\+json", re.I)}):
        raw = (tag.string or tag.get_text() or "").strip()
        raw = re.sub(r"^\s*(<!--|<!\[CDATA\[)|(-->|\]\]>)\s*$", "", raw)
        try:
            data = json.loads(raw, strict=False)
        except (json.JSONDecodeError, ValueError):
            continue
        _walk_jsonld(data, types, found)
    return types, found


# ---------------------------------------------------------------- DOM fallback


def dom_markdown(soup: BeautifulSoup) -> str:
    """Main text rebuilt from the DOM in document order, with heading markers.

    Starts from <main> (or role=main, else <body>) and skips nav, aside, forms and hidden parts.
    Header/footer are skipped unless they sit inside an <article> (an article header holds the H1).
    """
    root = soup.find("main") or soup.find(attrs={"role": "main"}) or soup.body or soup
    lines: list[str] = []

    def walk(node: Tag, in_article: bool):
        for child in node.children:
            if not isinstance(child, Tag):
                text = _clean(str(child)) if isinstance(child, NavigableString) and not isinstance(child, Comment) else None
                if text and count_words(text) >= 3:  # loose text directly inside a div
                    lines.append(text)
                continue
            name = child.name
            if name in _INVISIBLE_TAGS or name in _CHROME_TAGS or _is_hidden(child):
                continue
            if name in ("header", "footer") and not in_article:
                continue
            if name in _HEADING_TAGS:
                text = visible_text(child)
                if text:
                    lines.append(f"{'#' * int(name[1])} {text}")
            elif name in _TEXT_BLOCKS:
                text = visible_text(child, md_links=True)
                if text:
                    lines.append(f"- {text}" if name == "li" else text)
            else:
                walk(child, in_article or name == "article")

    walk(root, in_article=root.name == "article")
    # drop exact repeats (carousels and responsive layouts often render the same text twice)
    seen, out = set(), []
    for line in lines:
        if line not in seen:
            seen.add(line)
            out.append(line)
    return "\n\n".join(out)


# ---------------------------------------------------------------- main entry


def extract(html: str, url: str) -> Extracted:
    """Pull everything later phases need out of one HTML page. Raises UnreadablePage (422)."""
    soup = BeautifulSoup(html, "lxml")

    # --- structure (BeautifulSoup)
    title = _clean(soup.title.get_text()) if soup.title else None
    meta_description = _meta(soup, name="description")
    canonical = None
    for link in soup.find_all("link", href=True):
        rels = link.get("rel") or []
        rels = rels if isinstance(rels, list) else [rels]
        if "canonical" in [r.lower() for r in rels]:
            canonical = urljoin(url, link["href"].strip())
            break
    lang = _clean(soup.html.get("lang")) if soup.html else None

    headings = []
    for h in soup.find_all(["h1", "h2", "h3"]):
        if _is_hidden(h):
            continue
        text = visible_text(h)
        if text:
            headings.append({"level": int(h.name[1]), "text": text})

    jsonld_types, ld = parse_jsonld(soup)

    # --- script weight (for JS-rendered detection); JSON-LD is data, not app code
    scripts = [s for s in soup.find_all("script") if "ld+json" not in (s.get("type") or "").lower()]
    script_bytes = sum(len(s.string or "") for s in scripts)
    html_bytes = len(html.encode("utf-8", errors="ignore"))

    # --- main content: trafilatura first, DOM fallback if it lost every heading
    main_markdown = trafilatura.extract(
        html,
        url=url,
        output_format="markdown",
        include_formatting=True,
        include_links=True,
        include_tables=True,
        include_images=False,
        include_comments=False,
    ) or ""
    main_source = "trafilatura"
    word_count = count_words(markdown_to_text(main_markdown))
    if not _MD_HEADING.search(main_markdown) and len(headings) >= FALLBACK_MIN_HEADINGS:
        fallback = dom_markdown(soup)
        fallback_words = count_words(markdown_to_text(fallback))
        if _MD_HEADING.search(fallback) and fallback_words >= FALLBACK_MIN_WORD_RATIO * word_count:
            main_markdown, main_source, word_count = fallback, "dom_fallback", fallback_words
    main_text = markdown_to_text(main_markdown)

    # --- author and dates: page markup first, trafilatura's guesses last (and labelled as such)
    tmeta = trafilatura.extract_metadata(html, default_url=url)
    rel_author = next(
        (_clean(t.get_text(" ")) for t in soup.find_all(attrs={"rel": "author"}) if t.name != "link"), None
    )
    author, author_src = _first(
        ("jsonld", _jsonld_author_name(ld.get("author"))),
        ("meta", _meta(soup, name="author")),
        ("meta", _meta(soup, prop="article:author")),
        ("meta", _meta(soup, itemprop="author")),
        ("rel", rel_author),
        ("heuristic", _clean_heuristic_author(tmeta.author) if tmeta else None),
    )
    published, published_src = _first(
        ("jsonld", ld.get("datePublished") if isinstance(ld.get("datePublished"), str) else None),
        ("meta", _meta(soup, prop="article:published_time")),
        ("meta", _meta(soup, itemprop="datepublished")),
        ("meta", _meta(soup, name="date")),
        ("meta", _meta(soup, name="pubdate")),
        ("heuristic", tmeta.date if tmeta else None),
    )
    modified, modified_src = _first(
        ("jsonld", ld.get("dateModified") if isinstance(ld.get("dateModified"), str) else None),
        ("meta", _meta(soup, prop="article:modified_time")),
        ("meta", _meta(soup, prop="og:updated_time")),
        ("meta", _meta(soup, itemprop="datemodified")),
    )

    # --- outbound links inside the main content
    page_site = site_key(urlsplit(url).hostname or "")
    outbound = 0
    for _, href in _MD_LINK.findall(main_markdown):
        target = urlsplit(urljoin(url, href))
        if target.scheme in ("http", "https") and target.hostname and site_key(target.hostname) != page_site:
            outbound += 1

    # --- JS-rendered detection
    has_spa_root = any(soup.find(id=i) for i in SPA_ROOT_IDS)
    script_heavy = (
        (html_bytes >= LARGE_HTML_BYTES and script_bytes / max(html_bytes, 1) >= SCRIPT_HEAVY_RATIO)
        or len(scripts) >= SCRIPT_HEAVY_COUNT
        or has_spa_root
    )
    warnings: list[str] = []
    if word_count < EMPTY_WORDS:
        if script_heavy:
            raise UnreadablePage(JS_WARNING, code="js_rendered")
        raise UnreadablePage("No readable main content was found on this page.", code="no_main_content")
    if word_count < THIN_WORDS and script_heavy:
        warnings.append(JS_WARNING)

    return Extracted(
        url=url,
        title=title,
        meta_description=meta_description,
        canonical=canonical,
        lang=lang,
        headings=headings,
        main_markdown=main_markdown,
        main_text=main_text,
        main_source=main_source,
        word_count=word_count,
        jsonld_types=jsonld_types,
        author=author,
        published=published,
        modified=modified,
        signal_sources={"author": author_src, "published": published_src, "modified": modified_src},
        outbound_links=outbound,
        html_bytes=html_bytes,
        script_count=len(scripts),
        script_bytes=script_bytes,
        warnings=warnings,
    )
