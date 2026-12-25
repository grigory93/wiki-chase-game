"""Unit tests for Wikipedia HTML sanitization, section link extraction, and Match Point checks."""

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

    assert not hasattr(article, "opponent_html")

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

    # Section grouping orders Overview -> Quick Facts -> See also
    assert [(s.section_id, s.title) for s in article.link_sections] == [
        ("sec-overview", "Overview"),
        ("sec-infobox", "Quick Facts"),
        ("sec-1", "See also"),
    ]
    assert [item.target_title for item in article.link_sections[0].links] == [
        "Tennis",
        "Grand Slam (tennis)",
        "Bananas",
    ]
    assert [item.target_title for item in article.link_sections[1].links] == ["Switzerland"]
    assert [item.target_title for item in article.link_sections[2].links] == ["Rafael Nadal"]
    assert 'data-section-id="sec-infobox"' in article.own_html
    assert 'data-section-id="sec-1"' in article.own_html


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
      <p style="color:red"><b>Secret Title</b> links to <a href="/wiki/Valid_Link">valid</a>.</p>
      <img src="https://evil.example/tracker.png" alt="tracker" />
      <img src="https://evil.example\\@upload.wikimedia.org/a.png" alt="backslash" />
      <img src="https://user@upload.wikimedia.org/a.png" alt="userinfo" />
      <img src="https://upload.wikimedia.org:8443/a.png" alt="badport" />
      <img src="https://upload.wikimedia.org/wikipedia/commons/no_alt.png" />
      <div class="mw-heading mw-heading2"><h2 id="References">References</h2></div>
      <p><a href="/wiki/Should_Be_Removed">ref</a></p>
    </div>
    """
    article = sanitize_wikipedia_html("Secret Title", "<i>Secret</i> Title", html)
    assert article.display_title == "Secret Title"
    assert "Saved in parser cache" not in article.own_html
    assert "style=" not in article.own_html.lower()
    assert "evil.example" not in article.own_html
    assert "user@upload" not in article.own_html
    assert ":8443" not in article.own_html
    assert 'alt=""' in article.own_html
    assert "Should_Be_Removed" not in article.own_html
    assert list(article.link_map.values()) == ["Valid Link"]


def test_sanitizer_retains_colon_articles_and_decomposes_math_dialog_and_talk_namespaces() -> None:
    html = """
    <div class="mw-parser-output">
      <p><b>Ada Lovelace</b> pioneered <b><a href="/wiki/Computer_program">computing</a></b>.</p>
      <div class="mw-heading mw-heading2"><h2 id="Legacy">Ada Lovelace Legacy</h2></div>
      <p>Later historians kept <b>bold emphasis</b> in body text.</p>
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
    assert "<math" not in article.own_html.lower()
    assert "<dialog" not in article.own_html.lower()
    assert set(article.link_map.values()) == {"Computer program", "Star Wars: Episode IV"}
    assert [(s.section_id, s.title) for s in article.link_sections] == [
        ("sec-overview", "Overview"),
        ("sec-1", "Ada Lovelace Legacy"),
    ]


def test_section_extraction_handles_edge_cases_deduplication_selflinks_and_inline_tags() -> None:
    from bs4 import BeautifulSoup

    html = """
    <div class="mw-parser-output">
      <div class="sidebar">
        <h2>Sidebar Heading</h2>
        <a href="/wiki/Sidebar_Leak">Sidebar Leak</a>
      </div>
      <table class="infobox">
        <tr><th>No links in first infobox</th><td>Plain text</td></tr>
      </table>
      <table class="infobox">
        <tr><th>Formula</th><td><a href="/wiki/Water">H<sub>2</sub>O</a></td></tr>
        <tr><th>Duplicate</th><td><a href="/wiki/water">water again</a></td></tr>
      </table>
      <table class="infobox">
        <tr><th>Second Box</th><td><a href="/wiki/Atom">Atom</a></td></tr>
      </table>
      <p>
        <a class="mw-selflink" href="/wiki/Chemistry">Chemistry</a>
        <a class="selflink" href="/wiki/Other_Self">Other Self</a>
        <a class="extiw" href="/wiki/wikt:chem">chem</a>
        <a href="/wiki/chemistry">lowercase self</a>
        <a href="/wiki/Chemistry#History">Self fragment</a>
        <a href="/wiki/Zero_Width">\u200b\ufeff\u00ad </a>
        <a href="/wiki/1990s"><i>1990</i>s</a>
        <a href="/wiki/Two_Lines">Line 1<br/>Line 2</a>
        <a href="/wiki/Water">water in lead</a>
      </p>
      <blockquote>
        <h2>Quoted Heading</h2>
        <p><a href="/wiki/Quote_Link">Quote Link</a></p>
      </blockquote>
      <table>
        <tr><td><h2>Table Heading</h2><a href="/wiki/Table_Link">Table Link</a></td></tr>
      </table>
      <h2><math><mi>x</mi></math></h2>
      <section>
        <h2>Empty Section Before History</h2>
        <p>No links in this preceding section.</p>
      </section>
      <section>
        <div class="mw-heading mw-heading2">
          <h2 id="History" data-section-id="spoof">History</h2>
        </div>
        <h3 id="Notes">Field Notes Subheading</h3>
        <p><a href="/wiki/Alchemy">the ancient art</a> and <a href="/wiki/Alchemy">Alchemy</a>.</p>
        <table class="infobox">
          <tr><td><a href="/wiki/Mid_Article_Box">Mid-article infobox link</a></td></tr>
        </table>
      </section>
      <section>
        <h2 id="Notes">Notes</h2>
        <p><a href="/wiki/Section_Notes_Leak">Notes leak</a></p>
      </section>
      <section>
        <h2>See also</h2>
        <p><a href="/wiki/Physics">Physics</a></p>
      </section>
      <h2 id="References">References</h2>
      <p><a href="/wiki/Section_Ref_Leak">Ref leak</a></p>
      <h2 id="Further_reading">Further reading</h2>
      <p><a href="/wiki/Section_Ext_Leak">Ext leak</a></p>
    </div>
    """
    article = sanitize_wikipedia_html("Chemistry", "Chemistry", html)

    # Excluded leaks, self-links, extiw, and zero-width-only anchors are completely absent
    targets = set(article.link_map.values())
    for forbidden in (
        "Sidebar Leak",
        "Chemistry",
        "chemistry",
        "Other Self",
        "wikt:chem",
        "Zero Width",
        "Section Notes Leak",
        "Section Ref Leak",
        "Section Ext Leak",
    ):
        assert forbidden not in targets
    assert 'data-section-id="spoof"' not in article.own_html

    # Duplicate links remain in link_map (raw anchor count) while normalized_targets deduplicates
    assert article.outgoing_link_count == 12
    assert len(article.normalized_targets) == 9

    # Valid sections: Overview -> Quick Facts -> History (sec-1) -> See also (sec-2)
    assert [(s.section_id, s.title) for s in article.link_sections] == [
        ("sec-overview", "Overview"),
        ("sec-infobox", "Quick Facts"),
        ("sec-1", "History"),
        ("sec-2", "See also"),
    ]

    # Blockquote and table <h2> links remain in Overview without creating sections
    overview_items = [(i.label, i.target_title) for i in article.link_sections[0].links]
    assert overview_items == [
        ("1990s", "1990s"),
        ("Line 1 Line 2", "Two Lines"),
        ("water in lead", "Water"),
        ("Quote Link", "Quote Link"),
        ("Table Link", "Table Link"),
    ]

    # Quick Facts keeps first link_id ("L1"), merges 3rd box, and stamps 2nd (first non-empty) box
    qf_items = article.link_sections[1].links
    assert [(i.link_id, i.label, i.target_title) for i in qf_items] == [
        ("L1", "H2O", "Water"),
        ("L3", "Atom", "Atom"),
    ]
    parsed_own = BeautifulSoup(article.own_html, "lxml")
    infoboxes = parsed_own.select("table.infobox")
    assert infoboxes[0].get("data-section-id") is None
    assert infoboxes[1].get("data-section-id") == "sec-infobox"
    assert infoboxes[2].get("data-section-id") is None
    assert len(parsed_own.select("h2[data-section-id]")) == 2

    # Mid-article infobox stays inside History section; first Alchemy link_id retained
    history_items = [(i.label, i.target_title) for i in article.link_sections[2].links]
    assert history_items == [
        ("the ancient art", "Alchemy"),
        ("Mid-article infobox link", "Mid Article Box"),
    ]
    assert [(i.label, i.target_title) for i in article.link_sections[3].links] == [
        ("Physics", "Physics")
    ]

    # Per-anchor section, label, primary nav link, and prose duplicate lists stay synced
    # even across multiple infoboxes and after an empty <h2> section
    assert article.link_labels["L1"] == "H2O"
    assert article.link_labels["L2"] == "water again"
    assert article.link_section_ids["L1"] == "sec-infobox"
    assert article.link_section_ids["L2"] == "sec-infobox"
    assert article.section_primary_links["sec-infobox:water"] == "L1"
    assert article.section_prose_links["sec-infobox:water"] == ["L1", "L2"]

    # Overview Water link stays isolated from Quick Facts Water links
    overview_water_id = article.link_sections[0].links[2].link_id
    assert article.link_section_ids[overview_water_id] == "sec-overview"
    assert article.section_primary_links["sec-overview:water"] == overview_water_id
    assert article.section_prose_links["sec-overview:water"] == [overview_water_id]

    # History (after empty <h2>) maps both duplicate Alchemy anchors to sec-1 (not sec-2)
    history_alchemy_primary = article.link_sections[2].links[0].link_id
    assert article.section_primary_links["sec-1:alchemy"] == history_alchemy_primary
    alchemy_ids = article.section_prose_links["sec-1:alchemy"]
    assert len(alchemy_ids) == 2
    assert alchemy_ids[0] == history_alchemy_primary
    assert all(article.link_section_ids[lid] == "sec-1" for lid in alchemy_ids)
    assert set(article.link_section_ids) == set(article.link_labels) == set(article.link_map)
    assert sum(len(v) for v in article.section_prose_links.values()) == article.outgoing_link_count


def test_sanitize_img_src_blocks_userinfo_root_and_traversal() -> None:
    from wiki_chase.wiki_sanitizer import sanitize_img_src

    assert (
        sanitize_img_src("https://upload.wikimedia.org/wikipedia/commons/thumb/a.jpg")
        == "https://upload.wikimedia.org/wikipedia/commons/thumb/a.jpg"
    )
    for rejected in (
        "https://upload.wikimedia.org",
        "https://upload.wikimedia.org/",
        "https://user:pass@upload.wikimedia.org/wikipedia/a.jpg",
        "https://upload.wikimedia.org:8443/wikipedia/a.jpg",
        "https://upload.wikimedia.org/wikipedia/../secret.jpg",
        "https://upload.wikimedia.org/a\x7f.jpg",
        "http://upload.wikimedia.org/wikipedia/a.jpg",
    ):
        assert sanitize_img_src(rejected) is None


def test_section_extraction_when_overview_empty_or_no_eligible_links() -> None:
    no_links = sanitize_wikipedia_html(
        "Stub", "Stub", "<div class='mw-parser-output'><p>Hi</p></div>"
    )
    assert no_links.link_sections == []
    assert no_links.outgoing_link_count == 0

    only_body = sanitize_wikipedia_html(
        "Topic",
        "Topic",
        "<div class='mw-parser-output'><p>No lead links.</p><h2>Details</h2>"
        "<p><a href='/wiki/Alpha'>Alpha</a></p></div>",
    )
    assert [(s.section_id, s.title) for s in only_body.link_sections] == [("sec-1", "Details")]


def test_term_count_whole_page_cross_section_possessives_and_boundaries() -> None:
    html = """
    <div class="mw-parser-output">
      <p>
        <a href="/wiki/Sudan">Sudan</a> borders the Nile. Sudan's capital is Khartoum.
        In modern history, SUDAN and Sudan\u2019s neighbors shaped regional trade.
        This article celebrates art, though heart and cartoon are unrelated.
        <a href="/wiki/Art">art</a> is vital.
      </p>
      <h2>History</h2>
      <p>
        Earlier maps showed <a href="/wiki/Sudan">the country</a> and Sudan again.
      </p>
    </div>
    """
    article = sanitize_wikipedia_html("Nile Basin", "Nile Basin", html)
    by_sec = {
        s.section_id: {item.target_title: item.term_count for item in s.links}
        for s in article.link_sections
    }

    # "Sudan" appears 5 times total across sanitized page:
    # 1 linked + "Sudan's" + "SUDAN" + "Sudan’s" + "Sudan" in History
    assert by_sec["sec-overview"]["Sudan"] == 5
    # Cross-section duplicate receives the exact same whole-page term_count
    assert by_sec["sec-1"]["Sudan"] == 5
    # Whole-word boundaries: "art" appears twice ("celebrates art" + linked "art"),
    # NOT in "article", "heart", or "cartoon"
    assert by_sec["sec-overview"]["Art"] == 2


def test_term_count_canonical_first_disambiguator_fallback_and_floor() -> None:
    html = """
    <div class="mw-parser-output">
      <p>
        The <a href="/wiki/Second_Sudanese_Civil_War">war</a> followed a long war,
        another war, and yet another war. Scholars cite the Second Sudanese Civil War once more.
        <a href="/wiki/Mercury_(planet)">Mercury</a> orbits closest to the Sun.
        Mercury has no moons, and Mercury's core is dense.
        <a href="/wiki/United_Kingdom">Britain</a> influenced trade; Britain grew fast.
        <a href="/wiki/Obscure_Target">a</a> and <a href="/wiki/Another_Target">the</a>.
      </p>
    </div>
    """
    article = sanitize_wikipedia_html("Astronomy and History", "Astronomy and History", html)
    counts = {item.target_title: item.term_count for item in article.link_sections[0].links}

    # Canonical title ("Second Sudanese Civil War") matches 1 time in prose -> canonical wins,
    # generic piped label "war" (4 occurrences) must NOT inflate the tile.
    assert counts["Second Sudanese Civil War"] == 1
    # Parenthetical disambiguator stripped ("Mercury (planet)" -> "Mercury"): 3 mentions
    assert counts["Mercury (planet)"] == 3
    # Canonical title "United Kingdom" occurs 0 times -> falls back to eligible label "Britain" (2)
    assert counts["United Kingdom"] == 2
    # 1-char / stop-word labels with 0 canonical mentions clamp to floor of 1
    assert counts["Obscure Target"] == 1
    assert counts["Another Target"] == 1


def test_term_count_does_not_strip_disambiguator_to_current_article_title() -> None:
    html = """
    <div class="mw-parser-output">
      <p>
        For other uses, see <a href="/wiki/Sudan_(disambiguation)">Sudan (disambiguation)</a>.
        Sudan is a country in Africa. Sudan borders Egypt and Sudan has the Nile.
        Sudan's capital is Khartoum.
        <a href="/wiki/Egypt">Egypt</a> lies to the north.
      </p>
    </div>
    """
    article = sanitize_wikipedia_html("Sudan", "Sudan", html)
    counts = {item.target_title: item.term_count for item in article.link_sections[0].links}

    # Stripping "(disambiguation)" yields the current article's own title ("Sudan"),
    # so it must NOT inherit the 4+ mentions of the current page's title.
    assert counts["Sudan (disambiguation)"] == 1
    assert counts["Egypt"] == 2

    # Same guard when the current article itself is parenthetically disambiguated:
    # on "Mercury (planet)", "Mercury (disambiguation)" must NOT inherit mentions of "Mercury".
    planet_html = """
    <div class="mw-parser-output">
      <p>
        See <a href="/wiki/Mercury_(disambiguation)">Mercury (disambiguation)</a> and
        <a href="/wiki/Mercury_(element)">Mercury (element)</a>.
        Mercury is the smallest planet. Mercury orbits the Sun quickly, and Mercury has craters.
        <a href="/wiki/Venus">Venus</a> is next.
      </p>
    </div>
    """
    planet_article = sanitize_wikipedia_html("Mercury (planet)", "Mercury (planet)", planet_html)
    planet_counts = {
        item.target_title: item.term_count for item in planet_article.link_sections[0].links
    }
    assert planet_counts["Mercury (disambiguation)"] == 1
    assert planet_counts["Mercury (element)"] == 1
    assert planet_counts["Venus"] == 1


def test_term_count_overlapping_multiword_phrases_counted_independently() -> None:
    html = """
    <div class="mw-parser-output">
      <p>
        The <a href="/wiki/United_States">United States</a> formed the
        <a href="/wiki/United_States_Army">United States Army</a>.
        Later, the United States Army expanded across the United States.
      </p>
    </div>
    """
    article = sanitize_wikipedia_html("Military History", "Military History", html)
    counts = {item.target_title: item.term_count for item in article.link_sections[0].links}

    # "United States" occurs 4 times (including inside both "United States Army" phrases)
    assert counts["United States"] == 4
    # "United States Army" occurs 2 times independently
    assert counts["United States Army"] == 2


def test_term_count_added_latency_under_50ms_on_synthetic_mega_article() -> None:
    import statistics
    import time

    from bs4 import BeautifulSoup

    from wiki_chase.wiki_sanitizer import _populate_link_term_counts

    # Build a synthetic ~10,000-word article with 500 unique links across 10 sections
    section_parts = []
    for s in range(10):
        links_html = " ".join(f'<a href="/wiki/Topic_{s}_{i}">Topic {s} {i}</a>' for i in range(50))
        prose = " ".join(
            f"Topic {s} {i % 50} appears in regional history and science commentary."
            for i in range(110)
        )
        section_parts.append(f"<h2>Section {s}</h2><p>{links_html} {prose}</p>")
    raw_html = f'<div class="mw-parser-output">{"".join(section_parts)}</div>'

    article = sanitize_wikipedia_html("Mega Topic", "Mega Topic", raw_html)
    assert len(article.normalized_targets) == 500
    assert all(item.term_count >= 1 for sec in article.link_sections for item in sec.links)

    # Measure ONLY the term-counting pass (median of 5 runs) to enforce the < 50 ms budget
    root = BeautifulSoup(article.own_html, "lxml")
    elapsed_ms: list[float] = []
    for _ in range(5):
        t0 = time.perf_counter()
        _populate_link_term_counts(root, article.link_sections)
        elapsed_ms.append((time.perf_counter() - t0) * 1000.0)
    assert statistics.median(elapsed_ms) < 50.0, f"Median term count took {elapsed_ms} ms"
