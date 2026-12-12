# Myriad FileGuard

**A local-first duplicate file and disk-space analyser that never deletes anything by accident.**

People accumulate thousands of files across `Downloads`, `Documents`, `Desktop` and external drives. Dead
copies of the same holiday photo, three versions of an invoice, a forgotten 4 GB installer — all of it
quietly eats disk space, and most "cleaner" tools either bury the risk behind a one-click button or hide
the files they touch.

Myriad FileGuard scans the folders **you choose**, proves which files are byte-identical with SHA-256,
shows you where your space actually went, and moves anything you remove into a **quarantine folder** so it
can be restored. Nothing is erased permanently until you explicitly purge it.

---

## Why this project exists

| Problem | How FileGuard answers it |
| --- | --- |
| "Which of these files are actually identical?" | A three-stage funnel: same size → quick head/tail hash → full SHA-256 confirmation. |
| "What is eating my disk?" | Per-category and per-folder storage breakdown, plus a large-file table with a configurable threshold. |
| "I'm scared a cleaner will delete something important" | Deletion is two-step (prepare → confirm with a single-use token), re-validated at execution time, and reversible. |
| "I don't want my file names in someone's cloud" | The app binds to `127.0.0.1`, makes no outbound requests, and keeps state in a local data folder. |
| "It has to work on my machine" | Pure Python standard library. No runtime dependencies. Runs on Windows, Linux and macOS. |

---

## Screenshots

Real captures go in [`docs/screenshots/`](docs/screenshots/README.md). Until then, the README shows a
wireframe placeholder:

![Myriad FileGuard placeholder](docs/screenshots/placeholder.svg)

---

## Features

Everything listed here is implemented and covered by the automated test suite.

### Scanning
- Scan up to 20 folders at once, with a built-in folder browser and quick-add buttons for
  `Downloads`, `Documents`, `Desktop` and `Pictures`.
- Skip noisy directories by default (`.git`, `node_modules`, `__pycache__`, `$RECYCLE.BIN`, …) and add
  your own excluded folder names in Settings.
- Options for hidden files, symbolic links, a minimum file size, the large-file threshold and full
  SHA-256 verification.
- Live progress: directories seen, files found, bytes read, hash progress and the current path.
- Cancel a running scan at any time; partial results remain usable.

### Duplicate detection
- Three-stage funnel so that hashing is only done where it can matter:
  1. group by exact byte size,
  2. compare a 16 KB head/tail sample,
  3. confirm with a streamed SHA-256 that can be cancelled.
- Duplicate groups are sorted by reclaimable bytes, and the first copy in each group is marked
  **Keep copy** so you cannot select it for removal.
- Hard links are recognised: extra names for the same inode are not counted as reclaimable space.
- A "Select all extra copies" shortcut selects every non-keep copy — you still review the list.

### Large files and storage
- Large-file table with a configurable threshold (default 50 MB), filterable by name or path.
- Storage breakdown by category (Images, Video, Audio, Documents, Archives, Code, Installers, Other) and
  per scanned root, drawn as CSS bar charts.
- Paginated, searchable, sortable table of every scanned file (by size, name, date or type).

### Safe removal
- Removal is always a two-step flow:
  1. `POST /api/delete/prepare` validates each path and returns a **single-use token** (5-minute TTL).
  2. `POST /api/delete/confirm` requires `confirm: true`, re-checks that each file is unchanged since
     review, then moves it.
- Protected system paths (`/etc`, `/usr`, `C:\Windows`, `C:\Program Files`, macOS `/System`, …) are
  rejected before anything is touched.
- Files land in a quarantine folder with a JSON manifest, and can be **restored** to their original
  location or **purged** permanently (with a separate explicit confirmation).
- Restoring never overwrites: a conflicting file gets a `.restored-N` suffix instead.

### Reports
- Export the current scan as **JSON**, **CSV** (UTF-8 with BOM, so Excel opens it cleanly) or
  **Markdown**, with a timestamped filename.

### Interface
- Dark and light themes, following the OS by default.
- Responsive layout down to phone width, keyboard shortcuts (`1`–`6`, `/`, `S`, `Esc`), skip link,
  visible focus rings, `aria-selected` tabs and reduced-motion support.
- Explicit empty, loading and error states everywhere; buttons disable while work is in flight.
- Toasts confirm every action, including failures.

---

## Technology stack

| Layer | Choice | Why |
| --- | --- | --- |
| Language | Python 3.10+ | Everywhere, no build step |
| HTTP server | `http.server.ThreadingHTTPServer` | Standard library, no dependencies |
| Hashing | `hashlib` (SHA-256) | Ships with Python |
| Persistence | JSON files (`settings.json`, per-batch `manifest.json`) | Human-readable, no database to install |
| Front end | Vanilla JS + hand-written CSS | No framework, no CDN, works offline |
| Tests | `pytest` | Only development dependency |

There is **no** `requirements.txt` runtime dependency. See [`requirements-dev.txt`](requirements-dev.txt)
for the test tooling.

---

## Installation

Requires **Python 3.10 or newer**. No third-party packages are needed to run the app.

```bash
# 1. Get the code
git clone https://github.com/<your-username>/myriad-fileguard.git
cd myriad-fileguard

# 2. (Optional but recommended) create a virtual environment
python -m venv .venv
# Windows:
.venv\Scripts\activate
# Linux / macOS:
source .venv/bin/activate

# 3. Install (optional: only needed for the `myriad-fileguard` command)
pip install .
```

You can also run it straight from the checkout without installing.

---

## Usage

```bash
# From the checkout, no installation required
python -m fileguard

# Or, if you installed it
myriad-fileguard
```

The browser opens at <http://127.0.0.1:8765/>.

```bash
python -m fileguard --port 9000        # different port
python -m fileguard --no-browser       # don't open a browser
python -m fileguard --help             # all options
```

Convenience launchers are included: `./run.sh` (Linux/macOS) and `run.bat` (Windows).

### A typical session

1. **Scan** — add a folder (type it, use *Browse…*, or click a quick-add chip).
2. Leave *Verify duplicates with full SHA-256* enabled and press **Start scan**.
3. Watch progress; the summary shows files scanned, total size, duplicate groups and reclaimable space.
4. **Duplicates** — expand a group, check the copies you don't need (the *Keep copy* row is locked),
   then press **Review removal…**.
5. Confirm the file list and tick the acknowledgement checkbox. The files move to quarantine.
6. **Quarantine** — restore the batch if you changed your mind, or purge it to reclaim the space.
7. **Export** a JSON/CSV/Markdown report from the Scan tab if you want a record.

> Re-scan after removing files: the result panel is a snapshot taken at scan time and is labelled as
> such. Nothing is recalculated silently behind your back.

### Configuration

Settings live in a per-user data folder (printed in *Settings → About*):

| Platform | Location |
| --- | --- |
| Linux | `$XDG_DATA_HOME/myriad-fileguard` (default `~/.local/share/myriad-fileguard`) |
| macOS | `~/Library/Application Support/myriad-fileguard` |
| Windows | `%APPDATA%\myriad-fileguard` |

Override it with the `FILEGUARD_DATA_DIR` environment variable — handy for portable setups and tests.

```
myriad-fileguard/
├── settings.json        # theme, thresholds, recent folders
└── quarantine/
    └── <batch-id>/
        ├── files/       # the moved files, prefixed with an index
        └── manifest.json
```

Deleting the data folder resets the app; the quarantine batches go with it.

---

## Project structure

```
myriad-fileguard/
├── fileguard/
│   ├── __init__.py         # version and app name
│   ├── __main__.py         # argparse entry point (python -m fileguard)
│   ├── cli.py              # console-script shim
│   ├── api.py              # HTTP routing, validation, export, delete flow
│   ├── scanner.py          # directory walk + duplicate funnel + summaries
│   ├── hasher.py           # quick head/tail hash and streamed SHA-256
│   ├── store.py            # settings, quarantine, single-use delete tokens
│   ├── safety.py           # protected-path and delete-target guards
│   ├── utils.py            # formatting, categories, root normalisation
│   └── static/
│       ├── index.html      # single-page UI shell
│       ├── styles.css      # dark/light themes, responsive layout
│       └── app.js          # all UI behaviour (no framework)
├── tests/
│   ├── conftest.py         # temp trees + live server fixtures
│   ├── test_hasher.py
│   ├── test_scanner.py
│   ├── test_api.py
│   ├── test_store.py
│   └── test_utils_safety.py
├── docs/screenshots/       # screenshot placeholders and capture instructions
├── .github/workflows/tests.yml
├── pyproject.toml
├── requirements-dev.txt
├── run.sh / run.bat
├── CONTRIBUTING.md
├── CHANGELOG.md
└── LICENSE
```

---

## Running the tests

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

The suite (59 tests) runs against real temporary directories and a real HTTP server on an ephemeral
loopback port. It covers hashing, the duplicate funnel, cancellation, settings persistence, quarantine
move/restore/purge, delete-token expiry and single use, restore conflicts, path-traversal attempts,
missing-token and unexpected-`Host` rejection, paging/filtering and every export format.

---

## Security model

FileGuard is a local tool, and it behaves like one:

- The server binds to `127.0.0.1` only and refuses any other `--host`.
- Every API call needs a per-process session token injected into the page (compared with
  `secrets.compare_digest`); a random web page in the same browser cannot drive it.
- Requests with a non-loopback `Host` header are rejected, and there is no CORS support at all.
- A strict `Content-Security-Policy` blocks inline script, inline style, remote script and framing.
- `X-Content-Type-Options: nosniff` and `Referrer-Policy: no-referrer` on every response.
- Static file serving resolves paths and refuses anything outside `fileguard/static`.
- Request bodies are capped at 1 MB and must be JSON objects.
- No outbound network requests, no telemetry, no accounts, no API keys.

---

## Roadmap

- [ ] Save and reload previous scan snapshots (compare space usage over time)
- [ ] Perceptual (image) duplicate detection as an opt-in extra
- [ ] Native folder picker via a small optional backend where available
- [ ] Rule-based "keep newest" / "keep shortest path" selection presets
- [ ] Scheduled scans with a local summary file
- [ ] Packaging as a single-file executable (`pyinstaller` recipe)

Have a different priority? Open an issue — small, focused changes are welcome.

---

## Known limitations

- **Duplicates need identical bytes.** Files with the same content but different metadata (or re-encoded
  images) are not reported; that is deliberate.
- **Large scans take time.** Hashing is I/O bound; a multi-terabyte drive can take minutes. The progress
  bar and Cancel button exist for exactly this reason.
- **Results are a snapshot.** After removing files the summary and charts still show the old numbers until
  you scan again. The UI says so rather than silently refreshing.
- **No undo for purge.** Restoring works until you purge a batch; purging is permanent by design.
- **Quarantine lives on the same disk.** Moving a file is instantaneous on one filesystem; across
  filesystems it becomes a copy + delete, so free space does not immediately grow.
- **Permissions.** Files and folders the current user cannot read are counted as skipped, not scanned.
- **No single-file binary yet.** Distribution is `python -m fileguard` (or `pip install .`); packaging is
  on the roadmap.
- **Browser UI.** There is no native window; the app serves a local page. It is fully offline but does
  need a browser.

---

## License

MIT — see [LICENSE](LICENSE).
