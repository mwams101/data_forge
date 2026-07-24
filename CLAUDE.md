# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

DataForge — a Django 5.2 web app for interactive tabular data cleaning (upload CSV/TSV/JSON → apply transforms in a browser workspace → export). Single Django app: `cleaner`. Only dependency is Django itself; the transformation code is pure standard library (no pandas). See `ARCHITECTURE.md` for the full picture.

## Commands

```powershell
python manage.py runserver          # run dev server at http://127.0.0.1:8000/
python manage.py migrate            # apply migrations (SQLite: db.sqlite3)
python manage.py makemigrations cleaner
python manage.py test cleaner       # run tests
python manage.py test cleaner.tests.SomeTestCase.test_name   # single test
```

There is no requirements.txt, linter config, or build step.

## Architecture essentials

- **The dataset is not in the database.** After upload, data lives in the Django session (DB-backed) as `list[dict[str, str]]` under keys `cleaner_data_{uid}` / `cleaner_headers_{uid}`. The DB models (`DataSession`, `OperationHistory` in `cleaner/models.py`) hold only metadata and the audit trail. `DataSession` is always fetched by `uid` **and** `request.session.session_key` — that pair is the ownership check; preserve it in any new view.
- **All cell values are strings** end-to-end. NA/missing detection goes through `services.is_na()` and the `NA_VALUES` set.
- **Services contract:** every transform in `cleaner/services.py` is a pure, Django-free function returning `(new_data, new_headers, rows_affected, description)`. It must copy the input (`copy_data`), never mutate. Many ops accept `'__all__'` as the column name to mean "all columns".
- **Adding a new operation** requires four edits: a service function in `services.py`, an `op_*` view in `views.py` (read session → call service → `_apply_op()` → flash message → redirect to workspace), a `path()` in `cleaner/urls.py`, and a form in `templates/cleaner/workspace.html`. All op views are `@require_POST` and follow the post/redirect/get pattern; keep new ones identical in shape.
- **Date conversion** (`convert_dates`) uses a custom token engine (`_parse_date_token`), not `strptime`. Tokens in `TOKEN_MAP` are replaced longest-first; when adding a token, insert it in the correct order or shorter tokens will corrupt it.
- **Templates:** all CSS lives inline in `templates/cleaner/base.html`; there are no static files. Rows are plain dicts, so templates use the custom `get_item` filter from `cleaner/templatetags/cleaner_extras.py` (`{{ row|get_item:header }}`).

## Gotchas

- If session data is missing (expired/cleared), every view must degrade by redirecting to `cleaner:upload` — follow the existing `if data is None` pattern.
- After changing session data, `_apply_op()` / `_set_session_data()` set `request.session.modified = True`; direct session writes elsewhere need the same.
- Headers are stored on `DataSession` as comma-joined text (`set_headers`/`get_headers`), so column names containing commas will break round-tripping — don't move validation onto these fields without accounting for that.
- Settings are dev-only (hardcoded `SECRET_KEY`, `DEBUG=True`, `ALLOWED_HOSTS=['*']`); don't treat them as production-ready.
