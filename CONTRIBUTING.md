# Contributing

## Setup

Each folder is its own project. Work in the one you are changing.

| Folder | Setup | Checks |
| --- | --- | --- |
| `express/` | `npm install` | `npm run check` |
| `fastapi/` | `python3 -m venv .venv` and `.venv/bin/pip install -e '.[dev]'` | `ruff check .`, `ruff format --check .` and `mypy receiver` |
| `gin/` | none, Go downloads modules | `gofmt -l .`, `go vet ./...` and `go build ./...` |
| `dashboard/` | `npm install` | `npm run check` and `npm run build` |

Run `python scripts/lint_prose.py` from the repository root as well. The black-box tests in `tests/` start each receiver as a subprocess and run the same cases against all three: install the three receivers, then `python -m pip install -r tests/requirements.txt` and `python -m pytest tests -q`. Set `STACK=express`, `fastapi` or `gin` to run one. CI runs all of these.

## The shared behavior

The three receivers must behave the same way. A change to the HTTP contract, the SQLite schema or the message projection rules belongs in all three, and the dashboard must keep working with each of them. Say in the pull request how you checked each receiver.

The prose check fails on dashes, stock marketing words, "not just X but Y" phrasing, placeholder names and bold-label bullets. Add `lint-prose: ignore` to a line that has to stay as it is.

## Pull requests

- Make one change per pull request.
- Explain why the change is needed, not only what it does.
- Keep the existing style: typed code, no comments unless they are needed, and plain wording in docs and UI text.

## Reporting security issues

Open a private security advisory on GitHub. Do not file a public issue that contains credentials or phone numbers.
