# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Planned
- Saved scan snapshots to compare disk usage over time
- Optional perceptual duplicate detection for images
- Rule-based keep presets ("keep newest", "keep shortest path")
- PyInstaller packaging recipe for a single-file executable

## [1.0.0] - 2026-12-13

First working release.

### Added

**Scanning**
- Scan up to 20 folders at once, with a built-in folder browser and quick-add chips for
  `Downloads`, `Documents`, `Desktop` and `Pictures`.
- Configurable minimum file size, large-file threshold, hidden-file handling and symlink following.
- Default exclusion list for noise directories (`.git`, `node_modules`, `__pycache__`,
  `$RECYCLE.BIN`, …) plus user-defined extra exclusions in Settings.
- Live progress reporting: directories, files, bytes read, hash progress and current path.
- Cancellable scans; partial results stay usable.

**Duplicate detection**
- Three-stage funnel: size grouping → 16 KB head/tail sample hash → full streamed SHA-256.
- Duplicate groups sorted by reclaimable bytes; the first copy in each group is locked as
  the "keep copy" and cannot be selected for removal.
- Hard-link awareness: extra names for one inode are not counted as reclaimable space.
- Optional skip of full verification for a faster, clearly-labelled result.

**Storage analysis**
- Per-category and per-root byte breakdown rendered as bar charts.
- Paginated, searchable and sortable table of every scanned file (size, name, date, type).
- Large-file table with an adjustable threshold, filterable by name or path.

**Safe removal**
- Two-step removal: `prepare` validates paths and returns a single-use token with a 5-minute TTL;
  `confirm` requires an explicit flag and re-checks each file's device, inode, mtime and size.
- Protected system paths (`/etc`, `/usr`, `C:\Windows`, `C:\Program Files`, macOS `/System`, …)
  are rejected outright.
- Removed files move into a quarantine folder with a JSON manifest instead of being erased.
- Restore to the original location, with `.restored-N` renaming instead of overwriting.
- Permanent purge per batch or in bulk, each requiring its own confirmation.

**Reporting**
- Export a scan as JSON, CSV (UTF-8 with BOM for Excel) or Markdown.

**Interface**
- Dark and light themes, OS-following by default, persisted in local settings.
- Responsive layout down to phone width; keyboard shortcuts (`1`–`6`, `/`, `S`, `Esc`).
- Explicit empty, loading and error states; buttons disable while work is in flight.
- Accessible controls: skip link, focus rings, `aria-selected` tabs, live-region toasts,
  reduced-motion support.

**Security**
- Server binds to `127.0.0.1` only, and any other `--host` is refused.
- Per-process session token required on every API call, compared with `secrets.compare_digest`.
- Non-loopback `Host` headers rejected; no CORS support.
- Strict Content-Security-Policy, `nosniff` and `no-referrer` on all responses.
- Static serving resolves paths and cannot escape `fileguard/static`.
- Request bodies capped at 1 MB and required to be JSON objects.

### Testing
- 59 tests covering hashing, the duplicate funnel, cancellation, settings persistence, quarantine
  move/restore/purge, delete-token expiry and reuse, restore conflicts, path traversal, missing-token
  and unexpected-`Host` rejection, paging/filtering and all export formats.

### Known limitations
- Duplicate detection requires byte-identical content.
- Scan results are a snapshot and do not refresh after a removal.
- Purging a quarantine batch is irreversible.
- Quarantine lives on the same disk, so cross-filesystem moves are copy + delete.
- No single-file executable yet; distribution is `python -m fileguard`.
