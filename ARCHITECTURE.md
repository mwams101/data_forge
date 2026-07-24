# DataForge — Architecture

DataForge is a single-app Django project for interactive tabular data cleaning. A user uploads a CSV/TSV/JSON file, applies a sequence of transformations in a browser workspace, and downloads the cleaned result. There is no user authentication — ownership is tied to the browser session.

## Stack

- **Django 5.2** (the only dependency; `services.py` uses only the Python standard library — no pandas/numpy)
- **SQLite** (`db.sqlite3`) for metadata and Django's DB-backed sessions
- Server-rendered templates with inline CSS/JS; no static file pipeline, no frontend framework

## Project layout

```
data_forge/          Django project (settings, root urls, wsgi/asgi)
cleaner/             The single app — all functionality lives here
  services.py        Pure data-transformation functions (no Django imports)
  views.py           Thin HTTP wrappers around services
  models.py          DataSession + OperationHistory (metadata/audit only)
  urls.py            One POST endpoint per operation, keyed by session uid
  templatetags/      get_item / replace filters for dict access in templates
templates/cleaner/   base.html (all CSS), upload.html, workspace.html
```

## Data flow

```
upload (POST)
  └─ services.parse_file() → (headers, list-of-dicts, all values str)
       ├─ DataSession row created (metadata + uid)
       └─ dataset stored in Django session under cleaner_data_{uid}
             │
workspace/<uid>/          renders first 100 rows + operation forms
  └─ op_* view (POST)     one endpoint per transform
       ├─ reads dataset from session
       ├─ calls the matching services.* function
       ├─ _apply_op(): writes new data back to session,
       │   updates DataSession counters/log,
       │   creates an OperationHistory row
       └─ redirects back to workspace (post/redirect/get)
             │
export/<uid>/?fmt=csv|tsv|json
  └─ services.export_data() → file download
```

## Key design decisions

### 1. Two-tier storage
The **actual dataset never touches the database as rows**. It lives in the Django session (DB-backed, `SESSION_ENGINE = db`, 24 h cookie age) as a `list[dict[str, str]]` plus a parallel `headers` list. Only **metadata** is persisted in models:

- `DataSession` — filename, format, separator, header lists (comma-joined text), row counts, and a JSON operation log. Looked up by `uid` **and** `session_key`, which is what enforces per-browser ownership.
- `OperationHistory` — one row per applied transform (op type, params, description, rows affected) for the audit trail shown in the workspace and served as JSON at `<uid>/history.json`.

Consequence: if the session expires or cookies are cleared, the data is gone (views detect this and redirect to upload) even though the `DataSession` row survives.

### 2. Services layer contract
Every transform in `cleaner/services.py` is a pure function with a uniform signature:

```python
def some_op(data, headers, ...params) -> (new_data, new_headers, rows_affected, description)
```

They copy the input (`copy_data`), never mutate in place, and know nothing about Django. All cell values are strings throughout the pipeline; missing-ness is defined by the `NA_VALUES` set + `is_na()`. Many ops accept the sentinel column name `'__all__'` to apply across every column.

### 3. Views are deliberately thin
Each `op_*` view follows the same template: read session data → validate POST params → call service → `_apply_op()` → flash message → redirect. The shared persistence logic lives only in `_apply_op()` (`cleaner/views.py`). Adding a new operation means: one service function, one `op_*` view, one `urls.py` entry, one form in `workspace.html`.

### 4. Custom date-format engine
`convert_dates` does not use `strptime`. `_parse_date_token()` compiles a user-facing token template (`YYYY`, `MM`, `D`, `h12`, `A`, `.f`, …) into a regex, and `_format_date()` re-emits with the target template. Token order in `TOKEN_MAP` matters (longest first) — be careful when adding tokens.

### 5. Frontend
All styling is a single `<style>` block in `templates/cleaner/base.html` (dark theme, CSS variables). `workspace.html` is one large page of operation forms posting to the individual endpoints. Templates use the custom `get_item` filter because rows are plain dicts keyed by header name.

## Endpoints

| URL | Purpose |
|---|---|
| `/` | Upload form / file parsing |
| `/merge/` | Merge 2+ CSV/TSV files into one dataset — union/intersection (match columns by name) or positional (match by column position onto user-supplied names), optional source-file column — then continue in the normal workspace |
| `/<uid>/` | Workspace (100-row preview + op forms + history) |
| `/<uid>/op/<name>/` | 15 POST-only transform endpoints (incl. `map-value`, which writes into a *different* column than it tests — unlike `replace-by-condition`) |
| `/<uid>/export/?fmt=&filename=` | Download cleaned data (csv/tsv/json); optional `filename` sets a custom name (sanitised to a safe basename; extension follows `fmt`) |
| `/<uid>/export/values/?col=&min_count=&fmt=` | Download a value→count table for one column (the "common values"); `min_count` filters to repeated values |
| `/<uid>/export/filtered/?col=&mode=&value=&sort_col=&sort_dir=&fmt=&filename=` | Download only rows where `col` meets a condition (equals/contains/regex/gt/lt/empty…), optionally sorted; source data unchanged |
| `/<uid>/history.json` | Operation log as JSON (AJAX) |
| `/admin/` | Standard Django admin (no models registered) |

## Known constraints

- Settings are development-grade: hardcoded `SECRET_KEY`, `DEBUG = True`, `ALLOWED_HOSTS = ['*']`.
- Upload limit is 50 MB (`DATA_UPLOAD_MAX_MEMORY_SIZE`), but the whole dataset is serialized into the session on every request, so large files are slow by design.
- There is no undo: `OperationHistory` records what happened but no snapshots are kept, so operations are irreversible within a session.
- Test coverage (`cleaner/tests.py`) currently covers only the merge feature; the other transforms are untested.
