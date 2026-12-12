# Contributing to Myriad FileGuard

Thanks for taking the time to help. This project is deliberately small: a standard-library
Python backend and a dependency-free front end. Keeping it that way is the main design constraint,
so a contribution that adds a runtime dependency needs a very good reason.

## Getting set up

```bash
git clone https://github.com/<your-username>/myriad-fileguard.git
cd myriad-fileguard

python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate

pip install -e .
pip install -r requirements-dev.txt
```

Run the app:

```bash
python -m fileguard
```

Run the tests:

```bash
python -m pytest -q
```

## What makes a good pull request

- **One topic per PR.** A bug fix should not also reformat three files.
- **Tests come with behaviour.** New scanner or API behaviour needs a test in `tests/`.
- **No new runtime dependencies.** `fileguard/` must keep running on a bare Python 3.10 install.
- **No outbound network calls.** The app is local-first by design; nothing may phone home.
- **No silent deletion.** Any change to the removal flow must keep it two-step, token-guarded,
  re-validated at execution time and reversible from quarantine.
- **Match the existing style.** Four spaces, type hints on public functions, docstrings on modules
  and non-obvious functions, no wildcard imports.

## Where things live

| Path | Responsibility |
| --- | --- |
| `fileguard/scanner.py` | Directory walk, the duplicate funnel, summaries |
| `fileguard/hasher.py` | Quick sample hash and streamed SHA-256 |
| `fileguard/store.py` | Settings, quarantine batches, delete tokens |
| `fileguard/safety.py` | Protected paths and delete-target validation |
| `fileguard/api.py` | HTTP routing, request validation, exports |
| `fileguard/static/` | HTML shell, CSS themes, all UI logic |

## Adding a test

`tests/conftest.py` gives you two fixtures:

- `tree` — a temporary folder with a known layout: three identical files, one same-size/different-bytes
  file, two empty files, and a 200 KB file.
- `server` — a real HTTP server on an ephemeral loopback port, plus `server.json(path, method, payload)`
  which already handles the session token.

```python
def test_my_new_behaviour(server, tree):
    status, payload, _ = server.json("/api/scan", "POST", {"roots": [str(tree)]})
    assert status == 202
```

## Reporting a bug

Include:

1. Your OS and `python --version`.
2. What you did, what you expected, what happened.
3. The console output where the app was started.
4. If a scan misbehaved, the shape of the folder (counts, sizes, whether symlinks or hard links are
   involved) — **not** your real file names or contents.

## Code of conduct

Be direct, be kind, assume good faith. Harassment or personal attacks are not welcome here.

## License

By contributing you agree that your work is released under the [MIT License](LICENSE).
