# Changelog

## 1.0.0 (2026-12-12)

First release.

- `scripts/hermes_rooms.py`: `doctor`, `list`, `show`, `create`, `set-members`, `leave`, `rename`, `settings`, `disband`.
- `scripts/hermes_agents.py`: `list`, `show`, `create`, `ask`, `rename`, `picture`, `look`, `handoff`, `delete`.
- `SKILL.md`: when to use each command, how to build an agent from material, and the safety rules.
- Key policy for new agents (`--keys provider|none|all`, `--keep-keys`).
- Backups before anything is overwritten or removed, and an admin log.
- Guards: stops outside the default Hermes home, refuses unknown agents, refuses to change rooms that have members from another machine.
- Offline tests in `tests/`.

Developed on Hermes Agent v1.0.2 (2026.9.24), macOS 27.2.
