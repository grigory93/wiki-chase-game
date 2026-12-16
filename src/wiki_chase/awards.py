"""Deterministic post-game awards calculator for Wiki Chase V1."""

from __future__ import annotations

from wiki_chase.models import Award, NodeStatus, TeamId, TeamState


def longest_dead_end_branch_depth(team: TeamState) -> int:
    """Return the maximum number of consecutive dead-end nodes along any abandoned branch."""
    memo: dict[str, int] = {}

    def chain_len(node_id: str) -> int:
        if node_id in memo:
            return memo[node_id]
        node = team.nodes.get(node_id)
        if node is None or node.status != NodeStatus.DEAD_END:
            return 0
        parent_id = node.parent_id
        parent = team.nodes.get(parent_id) if parent_id else None
        if parent is not None and parent.status == NodeStatus.DEAD_END:
            length = 1 + chain_len(parent.node_id)
        else:
            length = 1
        memo[node_id] = length
        return length

    best = 0
    for node_id, node in team.nodes.items():
        if node.status == NodeStatus.DEAD_END:
            best = max(best, chain_len(node_id))
    return best


def compute_awards(
    teams: dict[TeamId, TeamState],
    winner_team_id: TeamId | None,
) -> list[Award]:
    """Compute the 3 deterministic V1 awards: Winner, Biggest Rabbit Hole, and Most Detours."""
    awards: list[Award] = []

    # 1. Winner
    if winner_team_id is not None and winner_team_id in teams:
        winner = teams[winner_team_id]
        seconds = (winner.finished_at_ms or 0) / 1000.0
        hop_word = "hop" if winner.active_hops == 1 else "hops"
        awards.append(
            Award(
                key="winner",
                title="Winner",
                team_ids=[winner_team_id],
                detail=(
                    f"{winner.name} reached the target in {seconds:.1f}s "
                    f"({winner.active_hops} {hop_word})."
                ),
            )
        )

    ordered_ids = [tid for tid in (TeamId.A, TeamId.B) if tid in teams]

    # 2. Biggest Rabbit Hole (longest single abandoned dead-end branch)
    branch_depths = {tid: longest_dead_end_branch_depth(teams[tid]) for tid in ordered_ids}
    max_depth = max(branch_depths.values(), default=0)
    if max_depth > 0:
        holders = [tid for tid in ordered_ids if branch_depths[tid] == max_depth]
        holder_names = " & ".join(teams[tid].name for tid in holders)
        suffix = " (tie)" if len(holders) > 1 else ""
        page_word = "page" if max_depth == 1 else "pages"
        awards.append(
            Award(
                key="biggest_rabbit_hole",
                title="Biggest Rabbit Hole",
                team_ids=holders,
                detail=f"{holder_names} went {max_depth} {page_word} down a dead end{suffix}.",
            )
        )

    # 3. Most Detours (highest rollback count)
    rollbacks = {tid: teams[tid].rollback_count for tid in ordered_ids}
    max_rollbacks = max(rollbacks.values(), default=0)
    if max_rollbacks > 0:
        holders = [tid for tid in ordered_ids if rollbacks[tid] == max_rollbacks]
        holder_names = " & ".join(teams[tid].name for tid in holders)
        suffix = " (tie)" if len(holders) > 1 else ""
        time_word = "time" if max_rollbacks == 1 else "times"
        awards.append(
            Award(
                key="most_detours",
                title="Most Detours",
                team_ids=holders,
                detail=f"{holder_names} went back {max_rollbacks} {time_word}{suffix}.",
            )
        )

    return awards
