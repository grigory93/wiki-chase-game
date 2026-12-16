"""Unit tests for deterministic post-game awards calculation."""

from __future__ import annotations

from wiki_chase.awards import compute_awards, longest_dead_end_branch_depth
from wiki_chase.models import NodeStatus, TeamId, TeamState, TraceNode


def _node(
    node_id: str,
    parent_id: str | None,
    depth: int,
    status: NodeStatus,
) -> TraceNode:
    return TraceNode(
        node_id=node_id,
        parent_id=parent_id,
        canonical_title=f"Page {node_id}",
        display_title=f"Page {node_id}",
        depth=depth,
        status=status,
        entered_at_ms=depth * 1000,
    )


def test_longest_dead_end_branch_measures_deepest_abandoned_chain() -> None:
    team = TeamState(
        team_id=TeamId.A,
        name="Team A",
        current_node_id="n_4",
        nodes={
            "n_0": _node("n_0", None, 0, NodeStatus.ANCESTOR),
            "n_1": _node("n_1", "n_0", 1, NodeStatus.DEAD_END),
            "n_2": _node("n_2", "n_1", 2, NodeStatus.DEAD_END),
            "n_3": _node("n_3", "n_2", 3, NodeStatus.DEAD_END),
            "n_4": _node("n_4", "n_0", 1, NodeStatus.TARGET),
        },
        rollback_count=1,
    )
    assert longest_dead_end_branch_depth(team) == 3


def test_compute_awards_returns_winner_rabbit_hole_and_detours() -> None:
    team_a = TeamState(
        team_id=TeamId.A,
        name="Team A",
        current_node_id="n_2",
        nodes={
            "n_0": _node("n_0", None, 0, NodeStatus.ANCESTOR),
            "n_1": _node("n_1", "n_0", 1, NodeStatus.DEAD_END),
            "n_2": _node("n_2", "n_0", 1, NodeStatus.TARGET),
        },
        rollback_count=1,
        finished_at_ms=12_000,
    )
    team_b = TeamState(
        team_id=TeamId.B,
        name="Team B",
        current_node_id="n_0",
        nodes={
            "n_0": _node("n_0", None, 0, NodeStatus.ACTIVE),
            "n_1": _node("n_1", "n_0", 1, NodeStatus.DEAD_END),
            "n_2": _node("n_2", "n_1", 2, NodeStatus.DEAD_END),
            "n_3": _node("n_3", "n_0", 1, NodeStatus.DEAD_END),
        },
        rollback_count=2,
    )

    awards = compute_awards({TeamId.A: team_a, TeamId.B: team_b}, winner_team_id=TeamId.A)
    by_key = {a.key: a for a in awards}

    assert set(by_key.keys()) == {"winner", "biggest_rabbit_hole", "most_detours"}
    assert by_key["winner"].team_ids == [TeamId.A]
    assert "1 hop" in by_key["winner"].detail
    assert by_key["biggest_rabbit_hole"].team_ids == [TeamId.B]
    assert by_key["biggest_rabbit_hole"].detail == "Team B went 2 pages down a dead end."
    assert by_key["most_detours"].team_ids == [TeamId.B]
    assert by_key["most_detours"].detail == "Team B went back 2 times."


def test_compute_awards_omits_rollback_awards_when_zero_rollbacks_and_handles_ties() -> None:
    team_a = TeamState(
        team_id=TeamId.A,
        name="Team A",
        current_node_id="n_1",
        nodes={
            "n_0": _node("n_0", None, 0, NodeStatus.ANCESTOR),
            "n_1": _node("n_1", "n_0", 1, NodeStatus.TARGET),
        },
        rollback_count=0,
        finished_at_ms=5000,
    )
    team_b = TeamState(
        team_id=TeamId.B,
        name="Team B",
        current_node_id="n_0",
        nodes={"n_0": _node("n_0", None, 0, NodeStatus.ACTIVE)},
        rollback_count=0,
    )

    awards = compute_awards({TeamId.A: team_a, TeamId.B: team_b}, winner_team_id=TeamId.A)
    assert [a.key for a in awards] == ["winner"]

    # Tie case when both teams have equal dead-end depth and rollback count
    team_a.nodes["n_d"] = _node("n_d", "n_0", 1, NodeStatus.DEAD_END)
    team_a.rollback_count = 1
    team_b.nodes["n_d"] = _node("n_d", "n_0", 1, NodeStatus.DEAD_END)
    team_b.rollback_count = 1
    tied = compute_awards({TeamId.A: team_a, TeamId.B: team_b}, winner_team_id=None)
    by_key = {a.key: a for a in tied}
    assert "winner" not in by_key
    assert by_key["biggest_rabbit_hole"].team_ids == [TeamId.A, TeamId.B]
    assert by_key["biggest_rabbit_hole"].detail == (
        "Team A & Team B went 1 page down a dead end (tie)."
    )
    assert by_key["most_detours"].team_ids == [TeamId.A, TeamId.B]
    assert by_key["most_detours"].detail == "Team A & Team B went back 1 time (tie)."
