# Wiki Race Game

A real-time, head-to-head Wikipedia racing game for two teams (plus Solo Time-Trial mode), built with Python and designed to run locally or on Google Cloud Run.

## Specification

See [docs/spec/README.md](docs/spec/README.md) and [docs/spec/001-v1-core-game/spec.md](docs/spec/001-v1-core-game/spec.md).

## Development

This project is managed with [`uv`](https://docs.astral.sh/uv/).

### Restoring Project Agent Skills

Project-scoped agent skills are tracked in `skills-lock.json` (while `.agents/skills/` is git-ignored). To restore them on a fresh clone:

```bash
npx skills install
```
