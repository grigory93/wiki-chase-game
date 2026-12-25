"""Wikipedia HTML sanitizer, section-grouped link extractor, and Match Point evaluator."""

from __future__ import annotations

import re
from collections import Counter
from urllib.parse import quote, unquote, urlparse

from bs4 import BeautifulSoup, Comment, Tag

from wiki_chase.models import ArticleData, ArticleLinkItem, ArticleLinkSection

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
_DECOMPOSE_TAG_NAMES: list[str] = list(DECOMPOSE_TAGS)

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
    ".sidebar",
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

_EXCLUDED_ANCHOR_CLASSES: frozenset[str] = frozenset(
    {"new", "external", "extiw", "mw-selflink", "selflink"}
)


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
    "span": {"class"},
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
        "mw-default-size",
    }
)

_WHITESPACE_RE = re.compile(r"\s+")
_FORMAT_CHARS_RE = re.compile(r"[\u200b-\u200f\ufeff\u00ad]+")
_POSSESSIVE_RE = re.compile(r"([^\W_])['’]s(?![^\W_])", re.UNICODE | re.IGNORECASE)
_WORD_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)
_PAREN_DISAMBIG_RE = re.compile(r"\s*\([^()]+\)\s*$")
_LABEL_STOP_WORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "that",
        "the",
        "this",
        "to",
        "was",
        "were",
        "with",
    }
)


def normalize_wiki_title(title: str) -> str:
    """Normalize a Wikipedia article title for case-insensitive canonical comparison."""
    base = title.split("#", 1)[0]
    cleaned = _WHITESPACE_RE.sub(" ", base.replace("_", " ")).strip()
    return cleaned.lower()


def build_source_url(canonical_title: str) -> str:
    """Return the canonical English Wikipedia article URL for attribution."""
    encoded = quote(canonical_title.replace(" ", "_"), safe="/():,'-")
    return f"https://en.wikipedia.org/wiki/{encoded}"


def _extract_clean_text(tag: Tag) -> str:
    """Extract readable text without splitting inline tags (H<sub>2</sub>O -> H2O), spacing <br>."""
    parts: list[str] = []
    for node in tag.descendants:
        if isinstance(node, Tag):
            if node.name == "br":
                parts.append(" ")
        elif isinstance(node, str):
            parts.append(str(node))
    raw = "".join(parts)
    without_format = _FORMAT_CHARS_RE.sub("", raw)
    return _WHITESPACE_RE.sub(" ", without_format).strip()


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
    if not _EXCLUDED_ANCHOR_CLASSES.isdisjoint(classes):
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
    heading_text = _WHITESPACE_RE.sub("_", _extract_clean_text(tag)).lower()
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
    """Remove excluded top-level sections (References, External links, etc.) and <section> wraps."""
    for sec in list(root.find_all("section")):
        if sec.parent is None or sec.decomposed:
            continue
        first_el = next((c for c in sec.children if isinstance(c, Tag)), None)
        if (
            first_el is not None
            and _is_section_boundary(first_el)
            and _is_excluded_section_heading(first_el)
        ):
            sec.decompose()

    children = [c for c in list(root.children) if isinstance(c, Tag)]
    removing = False
    for child in children:
        if _is_section_boundary(child):
            removing = _is_excluded_section_heading(child)
        elif child.name == "section":
            first_el = next((c for c in child.children if isinstance(c, Tag)), None)
            if first_el is not None and _is_section_boundary(first_el):
                removing = _is_excluded_section_heading(first_el)
        if removing:
            child.decompose()


def sanitize_img_src(src: str | None) -> str | None:
    """Allow only HTTPS images on upload.wikimedia.org (no userinfo, port, or root/traversal)."""
    if not src or not isinstance(src, str):
        return None
    cleaned = src.strip()
    if (
        not cleaned
        or "\\" in cleaned
        or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in cleaned)
    ):
        return None
    normalized = f"https:{cleaned}" if cleaned.startswith("//") else cleaned
    parsed = urlparse(normalized)
    if (
        parsed.scheme == "https"
        and parsed.netloc == "upload.wikimedia.org"
        and parsed.path.startswith("/")
        and len(parsed.path) > 1
        and ".." not in parsed.path.split("/")
    ):
        return normalized
    return None


_sanitize_img_src = sanitize_img_src


def strip_html_text(raw: str) -> str:
    """Strip HTML tags, format chars, and control/excess whitespace into single-line plain text."""
    if not raw:
        return ""
    if "<" in raw or "&" in raw:
        soup = BeautifulSoup(raw, "lxml")
        for block in soup.find_all(["p", "div", "li", "br"]):
            block.insert_after(" ")
        text = _extract_clean_text(soup)
    else:
        text = _FORMAT_CHARS_RE.sub("", raw)
    cleaned = "".join(ch if (ord(ch) >= 32 and ord(ch) != 127) else " " for ch in text)
    return _WHITESPACE_RE.sub(" ", cleaned).strip()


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
                tag.attrs.setdefault("alt", "")


def _is_inside_non_section_block(tag: Tag, root: Tag) -> bool:
    for parent in tag.parents:
        if parent is root:
            break
        if parent.name in {"table", "blockquote"}:
            return True
    return False


def _find_enclosing_infobox(tag: Tag, root: Tag) -> Tag | None:
    for parent in tag.parents:
        if parent is root:
            break
        if parent.name == "table" and "infobox" in (parent.get("class") or []):
            return parent
    return None


def _record_section_links(
    sec_id: str,
    items: list[ArticleLinkItem],
    raw_links: list[tuple[str, str]],
    link_section_ids: dict[str, str],
    section_primary_links: dict[str, str],
    section_prose_links: dict[str, list[str]],
) -> None:
    for item in items:
        key = f"{sec_id}:{normalize_wiki_title(item.target_title)}"
        section_primary_links[key] = item.link_id
    for lid, target_norm in raw_links:
        link_section_ids[lid] = sec_id
        key = f"{sec_id}:{target_norm}"
        section_prose_links.setdefault(key, []).append(lid)


def _extract_link_sections(
    root: Tag,
    link_map: dict[str, str],
    link_labels: dict[str, str],
) -> tuple[
    list[ArticleLinkSection],
    dict[str, str],
    dict[str, str],
    dict[str, list[str]],
]:
    """Group eligible links into Overview, lead Quick Facts, and body <h2> sections."""
    overview_items: list[ArticleLinkItem] = []
    overview_seen: set[str] = set()
    overview_raw: list[tuple[str, str]] = []

    quick_facts_items: list[ArticleLinkItem] = []
    quick_facts_seen: set[str] = set()
    quick_facts_raw: list[tuple[str, str]] = []
    first_lead_infobox_with_links: Tag | None = None

    body_buckets: list[tuple[Tag, str, list[ArticleLinkItem], set[str], list[tuple[str, str]]]] = []
    seen_body_h2 = False

    for el in root.find_all(["h2", "a"]):
        if el.name == "h2":
            if _is_inside_non_section_block(el, root):
                continue
            heading_title = _extract_clean_text(el)
            if not heading_title:
                continue
            seen_body_h2 = True
            body_buckets.append((el, heading_title, [], set(), []))
            continue

        # el.name == "a"
        if "wiki-link" not in (el.get("class") or []):
            continue
        link_id = str(el.get("data-link-id") or "")
        target_title = link_map.get(link_id)
        if not target_title:
            continue
        label = link_labels.get(link_id) or _extract_clean_text(el)
        if not label:
            continue
        target_norm = normalize_wiki_title(target_title)

        if not seen_body_h2:
            infobox_tbl = _find_enclosing_infobox(el, root)
            if infobox_tbl is not None:
                if first_lead_infobox_with_links is None:
                    first_lead_infobox_with_links = infobox_tbl
                quick_facts_raw.append((link_id, target_norm))
                if target_norm not in quick_facts_seen:
                    quick_facts_seen.add(target_norm)
                    quick_facts_items.append(
                        ArticleLinkItem(link_id=link_id, label=label, target_title=target_title)
                    )
            else:
                overview_raw.append((link_id, target_norm))
                if target_norm not in overview_seen:
                    overview_seen.add(target_norm)
                    overview_items.append(
                        ArticleLinkItem(link_id=link_id, label=label, target_title=target_title)
                    )
        else:
            _h2_tag, _title, items, seen, raw_links = body_buckets[-1]
            raw_links.append((link_id, target_norm))
            if target_norm not in seen:
                seen.add(target_norm)
                items.append(
                    ArticleLinkItem(link_id=link_id, label=label, target_title=target_title)
                )

    sections: list[ArticleLinkSection] = []
    link_section_ids: dict[str, str] = {}
    section_primary_links: dict[str, str] = {}
    section_prose_links: dict[str, list[str]] = {}

    if overview_items:
        _record_section_links(
            "sec-overview",
            overview_items,
            overview_raw,
            link_section_ids,
            section_primary_links,
            section_prose_links,
        )
        sections.append(
            ArticleLinkSection(section_id="sec-overview", title="Overview", links=overview_items)
        )
    if quick_facts_items:
        if first_lead_infobox_with_links is not None:
            first_lead_infobox_with_links.attrs["data-section-id"] = "sec-infobox"
        _record_section_links(
            "sec-infobox",
            quick_facts_items,
            quick_facts_raw,
            link_section_ids,
            section_primary_links,
            section_prose_links,
        )
        sections.append(
            ArticleLinkSection(
                section_id="sec-infobox",
                title="Quick Facts",
                links=quick_facts_items,
            )
        )

    sec_index = 0
    for h2_tag, heading_title, items, _seen, raw_links in body_buckets:
        if not items:
            continue
        sec_index += 1
        sec_id = f"sec-{sec_index}"
        h2_tag.attrs["data-section-id"] = sec_id
        _record_section_links(
            sec_id,
            items,
            raw_links,
            link_section_ids,
            section_primary_links,
            section_prose_links,
        )
        sections.append(ArticleLinkSection(section_id=sec_id, title=heading_title, links=items))

    return sections, link_section_ids, section_primary_links, section_prose_links


def _tokenize_for_count(text: str) -> tuple[str, ...]:
    """Tokenize text into lowercase Unicode word tokens, stripping English possessive clitics."""
    cleaned = _FORMAT_CHARS_RE.sub("", text)
    cleaned = _POSSESSIVE_RE.sub(r"\1", cleaned)
    return tuple(_WORD_TOKEN_RE.findall(cleaned.lower()))


def _is_eligible_fallback_label(label: str, label_tokens: tuple[str, ...]) -> bool:
    """Reject empty, 1-char, or pure stop-word labels as term-count fallbacks."""
    if len(label.strip()) <= 1 or not label_tokens:
        return False
    return any(tok not in _LABEL_STOP_WORDS for tok in label_tokens)


def _count_term_tokens(
    phrase: tuple[str, ...],
    tokens: list[str],
    unigram_counts: Counter[str],
    token_positions: dict[str, list[int]],
) -> int:
    """Count every matching start position of a tokenized phrase across page tokens."""
    k = len(phrase)
    if k == 0:
        return 0
    if k == 1:
        return unigram_counts.get(phrase[0], 0)
    rarest_idx = min(range(k), key=lambda idx: unigram_counts.get(phrase[idx], 0))
    rarest_tok = phrase[rarest_idx]
    if unigram_counts.get(rarest_tok, 0) == 0:
        return 0
    positions = token_positions.get(rarest_tok)
    if not positions:
        return 0
    phrase_list = list(phrase)
    n_tokens = len(tokens)
    hits = 0
    for pos in positions:
        start = pos - rarest_idx
        if start >= 0 and start + k <= n_tokens and tokens[start : start + k] == phrase_list:
            hits += 1
    return hits


def _populate_link_term_counts(
    root: Tag,
    sections: list[ArticleLinkSection],
    article_canonical_title: str = "",
) -> None:
    """Compute whole-page whole-word term_count once per target and assign across sections."""
    if not sections:
        return

    excluded_base_norms: set[str] = set()
    if article_canonical_title:
        excluded_base_norms.add(normalize_wiki_title(article_canonical_title))
        article_base = _PAREN_DISAMBIG_RE.sub("", article_canonical_title).strip()
        if article_base:
            excluded_base_norms.add(normalize_wiki_title(article_base))

    grouped_items: dict[str, list[ArticleLinkItem]] = {}
    for section in sections:
        for item in section.links:
            target_norm = normalize_wiki_title(item.target_title)
            grouped_items.setdefault(target_norm, []).append(item)

    if not grouped_items:
        return

    tokens = list(_tokenize_for_count(root.get_text(" ", strip=True)))
    unigram_counts = Counter(tokens)

    # Pre-compute canonical phrases (full + disambiguator-stripped) and eligible fallback labels
    canonical_phrases_by_target: dict[str, list[tuple[str, ...]]] = {}
    fallback_phrases_by_target: dict[str, list[tuple[str, ...]]] = {}
    rarest_tokens_needed: set[str] = set()

    def _register_phrase(phrase: tuple[str, ...]) -> None:
        if len(phrase) >= 2 and all(unigram_counts.get(t, 0) > 0 for t in phrase):
            rarest_tok = min(phrase, key=lambda t: unigram_counts.get(t, 0))
            rarest_tokens_needed.add(rarest_tok)

    for target_norm, items in grouped_items.items():
        canonical_title = items[0].target_title
        canon_tokens = _tokenize_for_count(canonical_title)
        canon_list: list[tuple[str, ...]] = []
        if canon_tokens:
            canon_list.append(canon_tokens)
            _register_phrase(canon_tokens)
        base_title = _PAREN_DISAMBIG_RE.sub("", canonical_title).strip()
        if (
            base_title
            and base_title != canonical_title
            and normalize_wiki_title(base_title) not in excluded_base_norms
        ):
            base_tokens = _tokenize_for_count(base_title)
            if base_tokens and base_tokens != canon_tokens:
                canon_list.append(base_tokens)
                _register_phrase(base_tokens)
        canonical_phrases_by_target[target_norm] = canon_list

        seen_labels: set[tuple[str, ...]] = set()
        fallback_list: list[tuple[str, ...]] = []
        for item in items:
            lbl_tokens = _tokenize_for_count(item.label)
            if lbl_tokens in seen_labels or not _is_eligible_fallback_label(item.label, lbl_tokens):
                continue
            seen_labels.add(lbl_tokens)
            fallback_list.append(lbl_tokens)
            _register_phrase(lbl_tokens)
        fallback_phrases_by_target[target_norm] = fallback_list

    # Index token positions ONLY for rarest tokens needed by multi-word phrases
    token_positions: dict[str, list[int]] = {}
    if rarest_tokens_needed:
        for idx, tok in enumerate(tokens):
            if tok in rarest_tokens_needed:
                token_positions.setdefault(tok, []).append(idx)

    for target_norm, items in grouped_items.items():
        canonical_hits = max(
            (
                _count_term_tokens(phrase, tokens, unigram_counts, token_positions)
                for phrase in canonical_phrases_by_target[target_norm]
            ),
            default=0,
        )
        if canonical_hits > 0:
            term_count = canonical_hits
        else:
            label_hits = max(
                (
                    _count_term_tokens(phrase, tokens, unigram_counts, token_positions)
                    for phrase in fallback_phrases_by_target[target_norm]
                ),
                default=0,
            )
            term_count = max(1, label_hits)

        for item in items:
            item.term_count = term_count


def sanitize_wikipedia_html(
    canonical_title: str,
    display_title: str,
    raw_html: str,
) -> ArticleData:
    """Sanitize raw Wikipedia HTML into own-team HTML and structured section-grouped links."""
    soup = BeautifulSoup(raw_html, "lxml")

    # Strip all HTML comments (MediaWiki embeds parser cache comments containing article titles)
    for comment in soup.find_all(string=lambda text: isinstance(text, Comment)):
        comment.extract()

    for tag in soup.find_all(_DECOMPOSE_TAG_NAMES):
        if not tag.decomposed:
            tag.decompose()

    root = soup.select_one(".mw-parser-output") or soup.body or soup

    # Strip Wikipedia chrome, navboxes, sidebars, categories, citations, edit links
    for tag in root.find_all(_is_chrome_tag):
        if tag.parent is not None and not tag.decomposed:
            tag.decompose()

    # Strip References / External links / Notes / Further reading sections
    _strip_excluded_sections(root)

    # Rewrite links: keep only eligible non-empty, non-self ns=0 article links
    canonical_norm = normalize_wiki_title(canonical_title)
    link_map: dict[str, str] = {}
    link_labels: dict[str, str] = {}
    normalized_targets: set[str] = set()
    link_counter = 0

    for anchor in list(root.find_all("a")):
        # Image-wrapping anchors should unwrap cleanly so images stay visible but non-clickable
        if anchor.find("img") is not None:
            anchor.unwrap()
            continue

        target = _extract_valid_wiki_target(anchor)
        if target is None or normalize_wiki_title(target) == canonical_norm:
            anchor.unwrap()
            continue

        label = _extract_clean_text(anchor)
        if not label:
            anchor.unwrap()
            continue

        link_counter += 1
        link_id = f"L{link_counter}"
        link_map[link_id] = target
        link_labels[link_id] = label
        normalized_targets.add(normalize_wiki_title(target))

        anchor.attrs = {
            "class": ["wiki-link"],
            "role": "button",
            "tabindex": "0",
            "data-link-id": link_id,
        }

    # Enforce strict tag & attribute allowlist across the entire tree
    _enforce_tag_and_attr_allowlist(root)

    # Extract section-grouped links & stamp trusted data-section-id attributes BEFORE serialization
    (
        link_sections,
        link_section_ids,
        section_primary_links,
        section_prose_links,
    ) = _extract_link_sections(root, link_map, link_labels)
    _populate_link_term_counts(root, link_sections, canonical_title)

    clean_display_title = (
        _WHITESPACE_RE.sub(" ", BeautifulSoup(display_title, "lxml").get_text()).strip()
        or canonical_title
    )
    own_html = root.decode_contents()

    return ArticleData(
        canonical_title=canonical_title,
        display_title=clean_display_title,
        source_url=build_source_url(canonical_title),
        own_html=own_html,
        link_map=link_map,
        link_labels=link_labels,
        link_section_ids=link_section_ids,
        section_primary_links=section_primary_links,
        section_prose_links=section_prose_links,
        link_sections=link_sections,
        normalized_targets=normalized_targets,
    )


def has_match_point(article: ArticleData, target_aliases: set[str]) -> bool:
    """Return True if any eligible outgoing link matches Target or its redirect aliases."""
    if not target_aliases:
        return False
    return bool(article.normalized_targets & target_aliases)
