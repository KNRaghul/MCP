# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.2.0] - 2026-11-30

### Added
- **auto_healer**: supervised upstream that restarts automatically. If the upstream dies
  while idle, it is restarted before the next call is forwarded. If it dies mid-call, it is
  restarted and the client gets a one-line hint; the call is never replayed.
- **auto_healer**: pass-through for upstream resources, resource templates and prompts.
- **auto_healer**: follows upstream `notifications/tools/list_changed` (re-reads the list
  before routing) and forwards list-changed notifications to the client.
- **auto_healer**: `--no-local-validation` flag to let the upstream judge arguments.
- **auto_healer**: telemetry retention with `--telemetry-days` / `HEALER_TELEMETRY_DAYS`.
- **privacy_handoff**: secret scan. A `public` value or goal that still looks sensitive
  after known values are tokenized (email, IP, internal hostname, API key, JWT, private key,
  `password=...`) is stored `local_only`; responses report `tier_auto_upgraded` and
  `upgrade_reason`.
- **privacy_handoff**: `remove_task_fact` tool. The removed value's token stays, so the value
  remains redacted.
- **privacy_handoff**: opt-in host variants (`--scrub-variants` / `HANDOFF_SCRUB_VARIANTS=1`).
  `db-prod-01.corp.internal` also hides `db-prod-01`.
- **privacy_handoff**: opt-in encryption at rest (`HANDOFF_KEY`, Fernet, plus keyed HMAC
  digests). Wrong-key and mode-mismatch opens are refused. Needs the `encryption` extra.
- **local_batch**: progress notifications per item from `run_verified_batch`.
- **local_batch**: crash-safe streaming. Rows are appended to `<batch_id>.jsonl.partial` as
  they finish, and `resume_batch_id` re-runs only the missing rows.
- **local_batch**: background jobs with `start_batch`, `get_batch_status` and `cancel_batch`.
  Batches interrupted by a restart are reported as `interrupted` and can be resumed.
- **local_batch**: `read_batch_results` can page rows of a batch that is still running.
- **shared**: HTTP bearer-token auth (`--auth-token` / `MCP_AUTH_TOKEN`). A warning is logged
  for a non-loopback bind without a token. `privacy_handoff --mode local` refuses that bind.
- Open-source project files: MIT license, contributing guide, code of conduct, security
  policy, issue and PR templates, CI workflow, Dependabot, Dockerfile and pre-commit config.

### Changed
- Dependency pin is now `mcp>=2.3,<3` (was `mcp>=1.12`, which allowed an incompatible 1.x).
- Development status is now Beta. License is MIT.

### Fixed
- `local_batch`: when one item fails fatally, sibling items are cancelled before the
  artifact file closes, so nothing is written after a failure.

## 0.1.0 - 2026-11-30 (unpublished)

### Added
- Initial release: `auto_healer` (deterministic tool-call repair proxy with SQLite
  telemetry), `privacy_handoff` (tiered-privacy task envelopes with reversible tokens) and
  `local_batch` (hardware-aware, schema-verified batch inference with JSONL artifacts).
- stdio purity guard and dual stdio / streamable-http transport for every server.

[Unreleased]: https://github.com/KNRaghul/mcp-suite/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/KNRaghul/mcp-suite/releases/tag/v0.2.0
