# Statement of Intent: Chess-Like Turn-Based Mode

**Date:** 2026-12-26
**Issue:** https://github.com/grigory93/wiki-chase-game/issues/21
**Status:** Confirmed via `interview-me`; open trade-offs resolved in `idea-refine` and spec review
**Refined Concept:** [docs/ideas/chess-mode.md](../ideas/chess-mode.md) · **Spec:** [docs/spec/011-chess-mode/SPEC.md](../spec/011-chess-mode/SPEC.md)

## Problem & Goals

Real-time 2-Team Race rewards frantic clicking speed, leaving little room for deliberate route planning, team discussion, or direct tactical interference between sides. Players want a turn-based, chess-clocked 2-Team mode where teams alternate single-link moves on a shared Start → Target race, manage per-team chess clocks, and contend over shared Wikipedia links across both `Article` and `Treemap` views.

## Confirmed Statement of Intent

- **Outcome:** A turn-based, chess-clocked 2-Team mode (`Team chess`) where teams alternate single moves (a forward hop or a rollback of any depth) on a shared Start → Target race, each navigating their own independent `Article` or `Treemap` view, while every page a team enters becomes permanently unavailable to the other team everywhere it appears.
- **User:** Two teams (`Driver` + `Viewers` per side, scaling naturally to 1v1) who want deliberate, tactical team play rather than speed clicking.
- **Why now:** Real-time 2-Team Race rewards raw clicking speed; alternating turns with chess clocks and link blocking create space for team discussion and graph reading (including planning on the opponent's clock) alongside real clock budgeting and route-denial tension.
- **Success:** Host picks a Fischer time control (`Blitz 3+3`, `Rapid 5+5` default, `Rapid 10+10`, `Classical 20+20`) and a board (`Fog of war` default or `Open board`); teams alternate turns with clear turn announcements and server-authoritative per-team clocks (ticking only on your turn, running out loses on time); both sides can browse `Article`, `Treemap`, `Page Links`, `Matches`, and Trace anytime, and Viewers can suggest links anytime, while only the active team's Driver can move; blocked links are disabled consistently across all views; if the 1st team reaches `Target` on move N, the 2nd team gets its matching move N (reaching `Target` too = **Draw**, otherwise the 1st team wins); having no legal moves is a **Draw**; matches end straight in `REVEAL`.
- **Constraint:** Fits Wiki Chase's server-authoritative, in-memory, strict-CSP, zero-dependency stack and WCAG 2.2 AA rules (never color alone for blocked links or the active turn), without changing existing `Team Race` or `Solo` rules.
- **Out of Scope:** Draw offers, resign, premoves, ratings/history, AI opponents, Solo chess, a move-history sidebar, and automatic/highlighted final-hop behavior across modes (`docs/BACKLOG.md` #12).

## Resolved Trade-offs

- **Visibility:** `Fog of war` vs `Open board` is a Host room setting (Fog by default).
- **Blocking:** Scorched-Earth — a page a team enters stays blocked for the other team for the rest of the match, even after rollback. `Start` and `Target` are never blocked; a team is never blocked by its own pages.
- **Clocks:** Fischer chess clocks named by chess convention; Wikipedia loading time never counts against a team.
- **Rollback:** A one-step `Back` or a multi-hop Trace rollback each costs one move.
