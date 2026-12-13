"""Unit tests for Wikipedia HTML sanitization, server-side redaction, and Match Point checks."""

from __future__ import annotations

from wiki_chase.wiki_sanitizer import (
    has_match_point,
    normalize_wiki_title,
    sanitize_wikipedia_html,
)

SAMPLE_WIKI_HTML = """
<div class="mw-parser-output">
  <script>alert("xss")</script>
  <style>.evil { display: none; }</style>
  <iframe src="https://evil.example/frame"></iframe>
  <table class="infobox biography vcard">
    <caption class="infobox-title">Roger Federer</caption>
    <tr><th class="infobox-above">Roger Federer</th></tr>
    <tr>
      <td class="infobox-image">
        <span typeof="mw:File">
          <a href="/wiki/File:Roger_Federer_2015.jpg" class="mw-file-description">
            <img
              src="//upload.wikimedia.org/wikipedia/commons/thumb/a/ab/Roger_Federer_2015.jpg/220px-Roger_Federer_2015.jpg"
              alt="Roger Federer serving at Wimbledon" width="220" height="300"
            />
          </a>
        </span>
        <div class="infobox-caption">Federer at the 2015 Wimbledon Championships</div>
      </td>
    </tr>
    <tr>
      <th scope="row">Country</th>
      <td><a href="/wiki/Switzerland" title="Switzerland">Switzerland</a></td>
    </tr>
  </table>
  <p>
    <b>Roger Federer</b> is a Swiss former professional
    <a href="/wiki/Tennis" title="Tennis" onclick="evil()">tennis</a> player
    who won 20
    <a href="/wiki/Grand_Slam_(tennis)#Singles" title="Grand Slam (tennis)">Grand Slam</a>
    titles and eats <a href="/wiki/Bananas">bananas</a>.
    <sup class="reference"><a href="#cite_note-1">[1]</a></sup>
  </p>
  <p>
    He avoids <a href="/wiki/NonExistentPage" class="new">red links</a>,
    <a href="/wiki/Special:Random">special pages</a>,
    <a href="/wiki/Help:Contents">help pages</a>,
    <a href="/wiki/Category:Tennis_players">categories</a>,
    and <a href="https://example.com/external" class="external">external sites</a>.
  </p>
  <figure class="mw-default-size">
    <a href="/wiki/File:Swiss_Flag.svg">
      <img
        src="https://upload.wikimedia.org/wikipedia/commons/Swiss_Flag.svg"
        alt="Flag of Switzerland"
      />
    </a>
    <figcaption>Swiss flag caption text</figcaption>
  </figure>
  <h2><span id="See_also">See also</span><span class="mw-editsection">[edit]</span></h2>
  <ul>
    <li><a href="/wiki/Rafael_Nadal">Rafael Nadal</a></li>
  </ul>
  <h2><span id="References">References</span></h2>
  <div class="reflist"><ol><li><a href="/wiki/Hidden_Ref_Target">Ref link</a></li></ol></div>
  <h2><span id="External_links">External links</span></h2>
  <ul><li><a href="/wiki/Hidden_External_Section_Link">Should be stripped</a></li></ul>
  <div class="navbox">
    <a href="/wiki/Navbox_Shortcut">Navbox shortcut</a>
  </div>
  <div id="catlinks">
    <a href="/wiki/Category_Shortcut">Category bar shortcut</a>
  </div>
</div>
"""


def test_normalize_wiki_title_handles_underscores_fragments_and_casing() -> None:
    assert normalize_wiki_title("Grand_Slam_(tennis)#Singles") == "grand slam (tennis)"
    assert normalize_wiki_title("  banana  ") == "banana"
    assert normalize_wiki_title("Roger_Federer") == "roger federer"


def test_sanitizer_strips_xss_and_disallowed_sections_and_links() -> None:
    article = sanitize_wikipedia_html(
        canonical_title="Roger Federer",
        display_title="Roger Federer",
        raw_html=SAMPLE_WIKI_HTML,
    )

    # No scripts, styles, iframes, or inline JS event handlers
    assert "<script" not in article.own_html.lower()
    assert "<style" not in article.own_html.lower()
    assert "<iframe" not in article.own_html.lower()
    assert "onclick" not in article.own_html.lower()
    assert "javascript:" not in article.own_html.lower()

    # Disallowed sections/chrome removed
    assert "Navbox shortcut" not in article.own_html
    assert "Category bar shortcut" not in article.own_html
    assert "Hidden_Ref_Target" not in article.own_html
    assert "Should be stripped" not in article.own_html
    assert "[edit]" not in article.own_html
    assert "[1]" not in article.own_html

    # Valid body + infobox + See also links kept as data-link-id without raw href
    targets = set(article.link_map.values())
    assert targets == {"Switzerland", "Tennis", "Grand Slam (tennis)", "Bananas", "Rafael Nadal"}
    assert 'href="' not in article.own_html

    # Red links, non-article namespaces, and external links are NOT in link_map
    assert "NonExistentPage" not in targets
    assert "Special:Random" not in targets
    assert "Help:Contents" not in targets
    assert "Category:Tennis_players" not in targets
    assert "File:Roger_Federer_2015.jpg" not in targets

    # Own pane retains Wikimedia HTTPS image and canonical Wikipedia source URL
    expected_img = (
        "https://upload.wikimedia.org/wikipedia/commons/thumb/a/ab/Roger_Federer_2015.jpg"
    )
    assert expected_img in article.own_html
    assert article.source_url == "https://en.wikipedia.org/wiki/Roger_Federer"


def test_opponent_redactor_leaks_zero_titles_links_or_image_metadata() -> None:
    article = sanitize_wikipedia_html(
        canonical_title="Roger Federer",
        display_title="Roger Federer",
        raw_html=SAMPLE_WIKI_HTML,
    )
    opp = article.opponent_html
    opp_lower = opp.lower()

    # Main title, infobox title, and bolded lead title must NOT leak
    assert "roger federer" not in opp_lower
    assert "federer" not in opp_lower

    # Link targets and link display texts must NOT leak
    for forbidden in (
        "switzerland",
        "tennis",
        "grand slam",
        "bananas",
        "rafael nadal",
        "data-target",
        "href=",
    ):
        assert forbidden not in opp_lower, f"Leaked forbidden string in opponent_html: {forbidden}"

    # Images must be neutral placeholders with ZERO image URLs, filenames, alt text, or captions
    assert "<img" not in opp_lower
    assert "upload.wikimedia.org" not in opp_lower
    assert "roger_federer_2015.jpg" not in opp_lower
    assert "wimbledon" not in opp_lower
    assert "swiss_flag.svg" not in opp_lower
    assert "swiss flag caption" not in opp_lower
    assert "redacted-image" in opp

    # Surrounding non-link prose and link IDs for click-flash MUST remain present
    assert "is a Swiss former professional" in opp
    assert "redacted-link" in opp
    for link_id in article.link_map:
        assert f'data-link-id="{link_id}"' in opp


def test_match_point_detects_direct_and_redirect_aliases() -> None:
    article = sanitize_wikipedia_html(
        canonical_title="Roger Federer",
        display_title="Roger Federer",
        raw_html=SAMPLE_WIKI_HTML,
    )

    # Direct match
    assert has_match_point(article, {"tennis"}) is True
    # Redirect alias match: page links to "Bananas", canonical Target is "Banana"
    assert has_match_point(article, {"banana", "bananas"}) is True
    # No match
    assert has_match_point(article, {"antarctica"}) is False


def test_sanitizer_strips_parser_comments_modern_mw_headings_and_external_images() -> None:
    html = """
    <div class="mw-parser-output">
      <!-- Saved in parser cache with key enwiki:Secret_Title -->
      <p><b>Secret Title</b> links to <a href="/wiki/Valid_Link">valid</a>.</p>
      <img src="https://evil.example/tracker.png" alt="tracker" />
      <div class="mw-heading mw-heading2"><h2 id="References">References</h2></div>
      <p><a href="/wiki/Should_Be_Removed">ref</a></p>
    </div>
    """
    article = sanitize_wikipedia_html("Secret Title", "<i>Secret</i> Title", html)
    assert article.display_title == "Secret Title"
    assert "Saved in parser cache" not in article.own_html
    assert "secret_title" not in article.opponent_html.lower()
    assert "secret title" not in article.opponent_html.lower()
    assert "evil.example" not in article.own_html
    assert "Should_Be_Removed" not in article.own_html
    assert list(article.link_map.values()) == ["Valid Link"]


def test_opponent_redactor_preserves_table_cells_lead_link_ids_and_body_bold() -> None:
    html = """
    <div class="mw-parser-output">
      <table class="infobox">
        <tr><td class="infobox-image">
          <img src="https://upload.wikimedia.org/wikipedia/commons/a.jpg" alt="Portrait" />
          <div class="infobox-caption">Secret Portrait Caption</div>
        </td></tr>
        <tr><th>Full name</th><td class="infobox-data">Ada Lovelace</td></tr>
      </table>
      <p><b>Ada Lovelace</b> pioneered <b><a href="/wiki/Computer_program">computing</a></b>.</p>
      <div class="mw-heading mw-heading2"><h2 id="Legacy">Ada Lovelace Legacy</h2></div>
      <p>Later historians kept <b>bold emphasis</b> in body text.</p>
      <ul class="gallery">
        <li class="gallerybox">
          <img src="https://upload.wikimedia.org/wikipedia/commons/b.jpg" alt="Gallery pic" />
          <div class="gallerytext">Secret gallery caption text</div>
        </li>
      </ul>
      <math><mi>x</mi></math>
      <dialog open>Spoofed modal</dialog>
      <p>
        <a href="/wiki/Star_Wars:_Episode_IV">Star Wars</a>
        <a href="/wiki/Wikipedia_talk:Sandbox">Talk link</a>
        <a href="/wiki/WP:NPOV">Shortcut</a>
      </p>
    </div>
    """
    article = sanitize_wikipedia_html("Ada Lovelace", "<i>Ada</i> (pioneer)", html)
    assert article.display_title == "Ada (pioneer)"

    # Tag allowlist decomposed math/dialog; colon title kept, talk/WP namespaces rejected
    assert "<math" not in article.own_html.lower()
    assert "<dialog" not in article.own_html.lower()
    assert set(article.link_map.values()) == {"Computer program", "Star Wars: Episode IV"}

    opp = article.opponent_html
    opp_lower = opp.lower()
    # Zero leaks from infobox data, captions, gallery, or headings
    assert "ada lovelace" not in opp_lower
    assert "secret portrait caption" not in opp_lower
    assert "secret gallery caption" not in opp_lower
    assert "<img" not in opp_lower
    # Infobox image cell kept valid <td> wrapper instead of foster-parented <div>
    assert '<td class="infobox-image"><div aria-hidden="true" class="redacted-image">' in opp
    # Bolded lead link kept its data-link-id for click flashes
    comp_link_id = next(k for k, v in article.link_map.items() if v == "Computer program")
    assert f'data-link-id="{comp_link_id}"' in opp
    # Body bold text AFTER modern mw-heading2 is NOT redacted
    assert "<b>bold emphasis</b>" in opp
