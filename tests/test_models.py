"""Unit tests for configuration and domain models."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from wiki_chase.config import Settings
from wiki_chase.models import (
    ArticleData,
    ArticleLinkItem,
    ArticleLinkSection,
    Award,
    CreateRoomRequest,
    DramaAlert,
    GameMode,
    NodeStatus,
    Player,
    RoomPhase,
    TeamId,
    TeamState,
    TraceEvent,
    TraceNode,
)


def test_settings_defaults_are_safe_and_compliant() -> None:
    settings = Settings()
    assert settings.app_port == 8000
    assert settings.wiki_api_url == "https://en.wikipedia.org/w/api.php"
    assert "WikiChase" in settings.wiki_user_agent
    assert settings.wiki_cache_max_entries == 200
    assert settings.min_outgoing_links == 10
    assert settings.min_incoming_links == 10
    assert settings.countdown_seconds == 3


def test_room_phase_enum_contains_all_spec_phases() -> None:
    expected = {
        "LOBBY",
        "TEAM_ASSIGNMENT",
        "PAGE_PICK",
        "COUNTDOWN",
        "RACING",
        "WINNER_DECLARED",
        "FINISHED_CONTINUE",
        "REVEAL",
        "ENDED",
    }
    assert {phase.value for phase in RoomPhase} == expected


def test_create_room_request_validates_time_limit() -> None:
    default_req = CreateRoomRequest()
    assert default_req.mode == GameMode.TWO_TEAM
    assert default_req.time_limit_seconds is None

    timed_req = CreateRoomRequest(mode=GameMode.SOLO, time_limit_seconds=600)
    assert timed_req.time_limit_seconds == 600

    with pytest.raises(ValidationError):
        CreateRoomRequest(time_limit_seconds=10)

    with pytest.raises(ValidationError):
        CreateRoomRequest(time_limit_seconds=7201)


def test_trace_node_and_team_state_metrics() -> None:
    root = TraceNode(
        node_id="n_0",
        parent_id=None,
        canonical_title="Roger Federer",
        display_title="Roger Federer",
        depth=0,
        status=NodeStatus.ANCESTOR,
        entered_at_ms=0,
        left_at_ms=1200,
    )
    dead_leaf = TraceNode(
        node_id="n_1",
        parent_id="n_0",
        canonical_title="Switzerland",
        display_title="Switzerland",
        depth=1,
        status=NodeStatus.DEAD_END,
        entered_at_ms=1200,
        left_at_ms=2500,
        clicked_link_id="L1",
    )
    active = TraceNode(
        node_id="n_2",
        parent_id="n_0",
        canonical_title="Tennis",
        display_title="Tennis",
        depth=1,
        status=NodeStatus.ACTIVE,
        entered_at_ms=3000,
        clicked_link_id="L2",
    )
    team = TeamState(
        team_id=TeamId.A,
        name="Team A",
        driver_player_id="p_1",
        current_node_id="n_2",
        nodes={"n_0": root, "n_1": dead_leaf, "n_2": active},
        total_moves=3,
        rollback_count=1,
    )

    assert team.active_hops == 1
    assert team.dead_end_count == 1
    assert [n.node_id for n in team.active_path()] == ["n_0", "n_2"]


def test_article_data_and_award_and_alert_models() -> None:
    assert "opponent_html" not in ArticleData.model_fields

    section = ArticleLinkSection(
        section_id="sec-overview",
        title="Overview",
        links=[ArticleLinkItem(link_id="L1", label="Plant", target_title="Plant")],
    )
    article = ArticleData(
        canonical_title="Banana",
        display_title="Banana",
        source_url="https://en.wikipedia.org/wiki/Banana",
        own_html="<p>Fruit</p>",
        link_map={"L1": "Plant"},
        link_sections=[section],
        normalized_targets={"plant"},
    )
    assert article.outgoing_link_count == 1
    assert article.link_sections[0].links[0].target_title == "Plant"

    with pytest.raises(ValidationError):
        ArticleData(
            canonical_title="Banana",
            display_title="Banana",
            source_url="https://en.wikipedia.org/wiki/Banana",
            own_html="<p>Fruit</p>",
            opponent_html="<p>Legacy</p>",  # type: ignore[call-arg]
        )

    with pytest.raises(ValidationError):
        ArticleLinkItem(
            link_id="L1",
            label="Plant",
            target_title="Plant",
            extra_field="nope",  # type: ignore[call-arg]
        )

    with pytest.raises(ValidationError):
        ArticleLinkSection(
            section_id="sec-1",
            title="History",
            unexpected="nope",  # type: ignore[call-arg]
        )

    with pytest.raises(ValidationError):
        CreateRoomRequest(unknown_field="nope")  # type: ignore[call-arg]

    player = Player(player_id="p_1", client_token="tok_1", nickname="Alice", is_host=True)
    assert player.is_host is True
    assert player.connected is True

    alert = DramaAlert(kind="match_point", team_id=TeamId.B, message="Opponent is 1 click away!")
    assert alert.steps == 0

    event = TraceEvent(
        seq=1,
        timestamp_ms=1500,
        team_id=TeamId.A,
        kind="move",
        from_node_id="n_0",
        to_node_id="n_1",
        clicked_link_id="L1",
    )
    assert event.steps_rolled_back == 0

    award = Award(key="winner", title="Winner", team_ids=[TeamId.A], detail="Reached Target first")
    assert award.team_ids == [TeamId.A]
