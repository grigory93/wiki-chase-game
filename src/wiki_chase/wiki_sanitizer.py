"""Wikipedia HTML sanitizer, server-side opponent redactor, and Match Point evaluator."""

from __future__ import annotations

import re
from urllib.parse import quote, unquote, urlparse

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

from wiki_chase.models import ArticleData

EXCLUDED_NAMESPACES: frozenset[str] = frozenset(
    {
        "file",
        "image",
        "help",
        "wikipedia",
        "wp",
        "wt",
        "project",
        "special",
        "talk",
        "portal",
        "template",
        "category",
        "cat",
        "module",
        "draft",
        "book",
        "user",
        "media",
        "mediawiki",
        "timedtext",
        "mos",
        "gadget",
        "gadget definition",
        "h",
        "p",
        "t",
    }
)

EXCLUDED_SECTION_IDS: frozenset[str] = frozenset(
    {
        "references",
        "external_links",
        "notes",
        "further_reading",
        "footnotes",
        "bibliography",
        "citations",
        "sources",
        "works_cited",
    }
)

# Subtrees whose entire contents must be removed (defense-in-depth against XSS/mXSS)
DECOMPOSE_TAGS: frozenset[str] = frozenset(
    {
        "script",
        "style",
        "iframe",
        "object",
        "embed",
        "form",
        "input",
        "button",
        "textarea",
        "select",
        "noscript",
        "meta",
        "link",
        "base",
        "svg",
        "math",
        "template",
        "xmp",
        "noembed",
        "noframes",
        "title",
        "plaintext",
        "dialog",
        "audio",
        "video",
        "canvas",
    }
)
_DECOMPOSE_TAG_NAMES = sorted(DECOMPOSE_TAGS)

# Explicit allowlist of safe structural/formatting tags permitted in sanitized output
SAFE_TAGS: frozenset[str] = frozenset(
    {
        "p",
        "div",
        "span",
        "section",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "ul",
        "ol",
        "li",
        "dl",
        "dt",
        "dd",
        "table",
        "thead",
        "tbody",
        "tfoot",
        "tr",
        "th",
        "td",
        "caption",
        "figure",
        "figcaption",
        "a",
        "img",
        "b",
        "strong",
        "i",
        "em",
        "u",
        "s",
        "sub",
        "sup",
        "small",
        "blockquote",
        "pre",
        "code",
        "br",
        "hr",
        "abbr",
        "cite",
        "q",
    }
)

CHROME_SELECTORS: tuple[str, ...] = (
    ".navbox",
    ".navbox-styles",
    ".vertical-navbox",
    ".sistersitebox",
    ".metadata",
    "#catlinks",
    ".catlinks",
    ".reflist",
    ".references",
    ".mw-references-wrap",
    "sup.reference",
    ".mw-editsection",
    ".noprint",
    ".ambox",
    ".ombox",
    ".tmbox",
    ".fmbox",
    ".cmbox",
    ".mbox-small",
    ".mw-empty-elt",
    ".toc",
    "#toc",
    ".mw-jump-link",
    ".printfooter",
    ".portalbox",
    ".shortdescription",
    ".side-box",
)
_CHROME_CLASSES = frozenset(s[1:] for s in CHROME_SELECTORS if s.startswith("."))
_CHROME_IDS = frozenset(s[1:] for s in CHROME_SELECTORS if s.startswith("#"))


def _is_chrome_tag(tag: Tag) -> bool:
    """Match CHROME_SELECTORS (simple .class / #id / sup.reference) without soupsieve."""
    classes = tag.get("class")
    if classes and not _CHROME_CLASSES.isdisjoint(classes):
        return True
    if tag.name == "sup" and classes and "reference" in classes:
        return True
    return tag.get("id") in _CHROME_IDS


SAFE_ATTRS: dict[str, set[str]] = {
    "a": {"class", "role", "tabindex", "data-link-id"},
    "img": {"src", "alt", "width", "height", "loading", "class"},
    "td": {"colspan", "rowspan", "class"},
    "th": {"colspan", "rowspan", "scope", "class"},
    "table": {"class"},
    "caption": {"class"},
    "tr": {"class"},
    "div": {"class"},
    "span": {"class", "data-link-id", "aria-hidden"},
    "figure": {"class"},
    "figcaption": {"class"},
    "p": {"class"},
    "ul": {"class"},
    "ol": {"class"},
    "li": {"class"},
    "h2": {"class"},
    "h3": {"class"},
    "h4": {"class"},
}

ALLOWED_CLASSES: frozenset[str] = frozenset(
    {
        "wiki-link",
        "infobox",
        "infobox-title",
        "infobox-above",
        "infobox-subheader",
        "infobox-header",
        "infobox-image",
        "infobox-caption",
        "infobox-label",
        "infobox-data",
        "wikitable",
        "thumb",
        "thumbcaption",
        "gallery",
        "gallerybox",
        "gallerytext",
        "tmulti",
        "tsingle",
        "mw-heading",
        "mw-heading2",
        "mw-heading3",
        "mw-selflink",
        "mw-default-size",
        "redacted-link",
        "redacted-block",
        "redacted-image",
    }
)

_WHITESPACE_RE = re.compile(r"\s+")
_PAREN_DISAMBIG_RE = re.compile(r"\s*\([^)]*\)\s*$")


def normalize_wiki_title(title: str) -> str:
    """Normalize a Wikipedia article title for case-insensitive canonical comparison."""
    base = title.split("#", 1)[0]
    cleaned = _WHITESPACE_RE.sub(" ", base.replace("_", " ")).strip()
    return cleaned.lower()


def build_source_url(canonical_title: str) -> str:
    """Return the canonical English Wikipedia article URL for attribution."""
    encoded = quote(canonical_title.replace(" ", "_"), safe="/():,'-")
    return f"https://en.wikipedia.org/wiki/{encoded}"


def _is_excluded_namespace(prefix: str) -> bool:
    norm = _WHITESPACE_RE.sub(" ", prefix.replace("_", " ")).strip().lower()
    if norm in EXCLUDED_NAMESPACES:
        return True
    if norm.endswith(" talk"):
        base = norm[: -len(" talk")].strip()
        if base in EXCLUDED_NAMESPACES:
            return True
    return False


def _extract_valid_wiki_target(anchor: Tag) -> str | None:
    """Extract canonical-form target title from an eligible ns=0 blue link, else None."""
    classes = set(anchor.get("class") or [])
    if "new" in classes or "external" in classes or "extiw" in classes:
        return None

    href = anchor.get("href")
    if not isinstance(href, str) or not href.startswith("/wiki/"):
        return None

    raw_path = href[len("/wiki/") :]
    raw_title = raw_path.split("#", 1)[0].split("?", 1)[0]
    if not raw_title:
        return None

    decoded = unquote(raw_title).replace("_", " ").strip()
    if not decoded:
        return None

    if ":" in decoded:
        prefix = decoded.split(":", 1)[0]
        if _is_excluded_namespace(prefix):
            return None

    return decoded


def _is_excluded_section_heading(tag: Tag) -> bool:
    """Detect headings like References / External links in both legacy and mw-heading markup."""
    candidates: list[str] = []
    if tag.get("id"):
        candidates.append(str(tag.get("id")))
    for child in tag.find_all(["h2", "h3", "span"], recursive=True):
        if child.get("id"):
            candidates.append(str(child.get("id")))
    heading_text = _WHITESPACE_RE.sub("_", tag.get_text(" ", strip=True)).lower()
    candidates.append(heading_text)

    for candidate in candidates:
        norm = candidate.strip().lower().replace(" ", "_")
        if norm in EXCLUDED_SECTION_IDS:
            return True
    return False


def _is_section_boundary(tag: Tag) -> bool:
    if tag.name == "h2":
        return True
    if tag.name == "div" and "mw-heading2" in (tag.get("class") or []):
        return True
    return False


def _strip_excluded_sections(root: Tag) -> None:
    """Remove excluded top-level sections (References, External links, etc.) and their content."""
    children = [c for c in list(root.children) if isinstance(c, Tag)]
    removing = False
    for child in children:
        if _is_section_boundary(child):
            removing = _is_excluded_section_heading(child)
        if removing:
            child.decompose()


def _sanitize_img_src(src: str | None) -> str | None:
    """Allow only HTTPS images hosted on upload.wikimedia.org."""
    if not src or not isinstance(src, str):
        return None
    normalized = f"https:{src}" if src.startswith("//") else src
    parsed = urlparse(normalized)
    if parsed.scheme == "https" and parsed.hostname == "upload.wikimedia.org":
        return normalized
    return None


def _enforce_tag_and_attr_allowlist(root: Tag) -> None:
    """Decompose dangerous subtrees, unwrap unknown tags, and keep allowlisted attributes only."""
    for tag in root.find_all(_DECOMPOSE_TAG_NAMES):
        if not tag.decomposed:
            tag.decompose()

    for tag in list(root.find_all(True)):
        if tag.parent is None:
            continue
        if tag.name not in SAFE_TAGS:
            tag.unwrap()
            continue

        allowed_attrs = SAFE_ATTRS.get(tag.name, set())
        new_attrs: dict[str, object] = {}
        for attr, val in list(tag.attrs.items()):
            if attr not in allowed_attrs:
                continue
            if attr == "class":
                raw_classes = val if isinstance(val, list) else [val]
                kept = [c for c in raw_classes if c in ALLOWED_CLASSES]
                if kept:
                    new_attrs["class"] = kept
            elif attr == "src" and tag.name == "img":
                safe_src = _sanitize_img_src(str(val))
                if safe_src:
                    new_attrs["src"] = safe_src
            else:
                new_attrs[attr] = val
        tag.attrs = new_attrs
        if tag.name == "img":
            if "src" not in tag.attrs:
                tag.decompose()
            else:
                tag.attrs["loading"] = "lazy"


def _redacted_bars(text: str, min_len: int = 4, max_len: int = 22) -> str:
    length = max(min_len, min(max_len, len(text.strip()) or min_len))
    return "█" * length


def _build_title_pattern(canonical_title: str, display_title: str) -> re.Pattern[str] | None:
    """Build case-insensitive regex matching article title (and base title before parens)."""
    candidates: list[str] = []
    for raw in (canonical_title, display_title):
        cleaned = _WHITESPACE_RE.sub(" ", raw).strip()
        if len(cleaned) >= 3:
            candidates.append(cleaned)
        base = _PAREN_DISAMBIG_RE.sub("", cleaned).strip()
        if len(base) >= 3 and base not in candidates:
            candidates.append(base)
    if not candidates:
        return None
    candidates.sort(key=len, reverse=True)
    joined = "|".join(re.escape(c) for c in candidates)
    return re.compile(rf"(?i)\b(?:{joined})\b")


def _redact_title_mentions_in_tag(soup: BeautifulSoup, root: Tag, pattern: re.Pattern[str]) -> None:
    """Replace subject-title text occurrences inside a subtree without touching redacted pills."""
    for text_node in list(root.find_all(string=True)):
        parent = text_node.parent
        if parent is None or not isinstance(text_node, NavigableString):
            continue
        parent_classes = set(parent.get("class") or [])
        if "redacted-link" in parent_classes or "redacted-block" in parent_classes:
            continue
        raw = str(text_node)
        if not pattern.search(raw):
            continue
        parts = pattern.split(raw)
        matches = pattern.findall(raw)
        fragment = soup.new_tag("span")
        for idx, part in enumerate(parts):
            if part:
                fragment.append(NavigableString(part))
            if idx < len(matches):
                block = soup.new_tag(
                    "span",
                    attrs={"class": "redacted-block", "aria-hidden": "true"},
                )
                block.string = _redacted_bars(matches[idx])
                fragment.append(block)
        text_node.replace_with(fragment)
        fragment.unwrap()


def _is_heading_boundary_in_lead(tag: Tag) -> bool:
    if tag.name in {"h2", "h3"}:
        return True
    classes = set(tag.get("class") or [])
    if "mw-heading2" in classes or "mw-heading3" in classes:
        return True
    return tag.find(["h2", "h3"]) is not None


def _redact_lead_bold(soup: BeautifulSoup, container: Tag) -> None:
    """Redact bolded subject mentions in lead paragraphs before the first section heading."""

    def _walk_lead(node: Tag) -> bool:
        for child in list(node.children):
            if not isinstance(child, Tag):
                continue
            if _is_heading_boundary_in_lead(child):
                return True
            if child.name == "p":
                for bold in list(child.find_all(["b", "strong"])):
                    # Preserve redacted-link pills inside bold tags so click-flash link_id survives
                    if bold.find(class_="redacted-link") is not None:
                        for text_child in list(bold.find_all(string=True)):
                            parent = text_child.parent
                            if parent is not None and "redacted-link" in (
                                parent.get("class") or []
                            ):
                                continue
                            if str(text_child).strip():
                                span = soup.new_tag(
                                    "span",
                                    attrs={"class": "redacted-block", "aria-hidden": "true"},
                                )
                                span.string = _redacted_bars(str(text_child))
                                text_child.replace_with(span)
                    else:
                        bold_text = bold.get_text(" ", strip=True)
                        span = soup.new_tag(
                            "span",
                            attrs={"class": "redacted-block", "aria-hidden": "true"},
                        )
                        span.string = _redacted_bars(bold_text)
                        bold.replace_with(span)
            elif child.name in {"section", "div"} and "infobox" not in (child.get("class") or []):
                if _walk_lead(child):
                    return True
        return False

    _walk_lead(container)


def _replace_media_box(soup: BeautifulSoup, box: Tag) -> None:
    """Replace an image container cleanly without breaking table cells (td/th)."""
    placeholder = soup.new_tag("div", attrs={"class": "redacted-image", "aria-hidden": "true"})
    if box.name in {"td", "th"}:
        box.clear()
        box.append(placeholder)
    else:
        box.replace_with(placeholder)


def _build_opponent_html(own_html: str, canonical_title: str, display_title: str) -> str:
    """Server-side redactor: strips titles, lead bold, links, and images + captions/alt/URLs."""
    soup = BeautifulSoup(own_html, "lxml")
    container = soup.body or soup

    # 1. Replace image/gallery wrappers and any infobox cell containing an image
    for img_box in list(
        container.select("figure, .thumb, .infobox-image, .gallerybox, .tmulti, .tsingle")
    ):
        if img_box.parent is None:
            continue
        _replace_media_box(soup, img_box)

    for td in list(container.select(".infobox td")):
        if td.parent is not None and td.find("img") is not None:
            _replace_media_box(soup, td)

    for img in list(container.find_all("img")):
        placeholder = soup.new_tag("div", attrs={"class": "redacted-image", "aria-hidden": "true"})
        img.replace_with(placeholder)

    # Remove any leftover caption blocks (standard, thumb, infobox, gallery)
    for caption in list(
        container.select("figcaption, .thumbcaption, .infobox-caption, .gallerytext")
    ):
        caption.decompose()

    # 2. Redact infobox title, captions, header cells, and self-links
    for header in list(
        container.select(
            ".infobox-title, .infobox caption, .infobox-above, "
            ".infobox-subheader, .infobox-header, .infobox th, .mw-selflink"
        )
    ):
        text = header.get_text(" ", strip=True)
        header.clear()
        if text:
            span = soup.new_tag("span", attrs={"class": "redacted-block", "aria-hidden": "true"})
            span.string = _redacted_bars(text)
            header.append(span)

    # 3. Replace every eligible internal blue link FIRST so data-link-id survives bolded lead links
    for link in list(container.select("a.wiki-link")):
        link_id = str(link.get("data-link-id", ""))
        link_text = link.get_text(" ", strip=True)
        pill = soup.new_tag(
            "span",
            attrs={
                "class": "redacted-link",
                "data-link-id": link_id,
                "aria-hidden": "true",
            },
        )
        pill.string = _redacted_bars(link_text)
        link.replace_with(pill)

    # 4. Redact bolded article subject/title mentions in lead paragraphs (before first section)
    _redact_lead_bold(soup, container)

    # 5. Redact exact subject-title occurrences in infobox data cells and section headings
    title_pattern = _build_title_pattern(canonical_title, display_title)
    if title_pattern is not None:
        for target_el in list(container.select(".infobox td, h2, h3, h4")):
            _redact_title_mentions_in_tag(soup, target_el, title_pattern)

    return container.decode_contents()


def sanitize_wikipedia_html(
    canonical_title: str,
    display_title: str,
    raw_html: str,
) -> ArticleData:
    """Sanitize raw Wikipedia HTML into own-team HTML and server-redacted opponent HTML."""
    soup = BeautifulSoup(raw_html, "lxml")

    # Strip all HTML comments (MediaWiki embeds parser cache comments containing article titles)
    for comment in soup.find_all(string=lambda text: isinstance(text, Comment)):
        comment.extract()

    # One find_all(list) walk instead of one walk per tag name (73ms -> 42ms per pass).
    for tag in soup.find_all(_DECOMPOSE_TAG_NAMES):
        if not tag.decomposed:
            tag.decompose()

    root = soup.select_one(".mw-parser-output") or soup.body or soup

    # Strip Wikipedia chrome, navboxes, categories, citations, edit links.
    # A single pure-Python class/id scan is ~13x faster than 27 soupsieve select() walks
    # (United States: 357ms -> 26ms) with byte-identical output.
    for tag in root.find_all(_is_chrome_tag):
        if tag.parent is not None and not tag.decomposed:
            tag.decompose()

    # Strip References / External links / Notes / Further reading sections
    _strip_excluded_sections(root)

    # Rewrite links: keep only eligible ns=0 article links with sequential data-link-id
    link_map: dict[str, str] = {}
    normalized_targets: set[str] = set()
    link_counter = 0

    for anchor in list(root.find_all("a")):
        # Image-wrapping anchors should unwrap cleanly so images stay visible but non-clickable
        if anchor.find("img") is not None:
            anchor.unwrap()
            continue

        # Keep mw-selflink as a span so the opponent redactor can redact it
        if "mw-selflink" in (anchor.get("class") or []):
            anchor.name = "span"
            anchor.attrs = {"class": ["mw-selflink"]}
            continue

        target = _extract_valid_wiki_target(anchor)
        if target is None:
            anchor.unwrap()
            continue

        link_counter += 1
        link_id = f"L{link_counter}"
        link_map[link_id] = target
        normalized_targets.add(normalize_wiki_title(target))

        anchor.attrs = {
            "class": ["wiki-link"],
            "role": "button",
            "tabindex": "0",
            "data-link-id": link_id,
        }

    # Enforce strict tag & attribute allowlist across the entire tree
    _enforce_tag_and_attr_allowlist(root)

    clean_display_title = (
        _WHITESPACE_RE.sub(" ", BeautifulSoup(display_title, "lxml").get_text()).strip()
        or canonical_title
    )
    own_html = root.decode_contents()
    opponent_html = _build_opponent_html(
        own_html,
        canonical_title=canonical_title,
        display_title=clean_display_title,
    )

    return ArticleData(
        canonical_title=canonical_title,
        display_title=clean_display_title,
        source_url=build_source_url(canonical_title),
        own_html=own_html,
        opponent_html=opponent_html,
        link_map=link_map,
        normalized_targets=normalized_targets,
    )


def has_match_point(article: ArticleData, target_aliases: set[str]) -> bool:
    """Return True if any eligible outgoing link matches Target or its redirect aliases."""
    if not target_aliases:
        return False
    return bool(article.normalized_targets & target_aliases)
