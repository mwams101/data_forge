"""
cleaner/views.py
Handles file upload, all transformation operations, and export.
Data is stored in Django's session between requests.
"""
import json
import uuid

from django.contrib import messages
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .models import DataSession, OperationHistory
from . import services


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

SESSION_DATA_KEY = "cleaner_data_{uid}"
SESSION_HEADERS_KEY = "cleaner_headers_{uid}"


def _data_key(uid):
    return SESSION_DATA_KEY.format(uid=uid)


def _headers_key(uid):
    return SESSION_HEADERS_KEY.format(uid=uid)


def _get_session_data(request, uid):
    """Return (data, headers) from session, or (None, None) if missing."""
    data = request.session.get(_data_key(uid))
    headers = request.session.get(_headers_key(uid))
    return data, headers


def _set_session_data(request, uid, data, headers):
    request.session[_data_key(uid)] = data
    request.session[_headers_key(uid)] = headers
    request.session.modified = True


def _apply_op(request, uid, op_name, new_data, new_headers, rows_affected, description):
    """Persist an operation: update session, DataSession, and OperationHistory."""
    _set_session_data(request, uid, new_data, new_headers)

    ds = get_object_or_404(DataSession, uid=uid, session_key=request.session.session_key)
    ds.set_visible(new_headers)
    ds.row_count_current = len(new_data)
    ds.add_log(op_name, description)
    ds.save()

    OperationHistory.objects.create(
        session=ds,
        op_type=op_name,
        params={},          # callers may enrich this
        description=description,
        rows_affected=rows_affected,
    )
    return ds


# ─────────────────────────────────────────────────────────────────────────────
# 1. Upload
# ─────────────────────────────────────────────────────────────────────────────

def upload(request):
    """GET: render upload form. POST: parse file, create DataSession."""
    if request.method == "POST":
        uploaded = request.FILES.get("file")
        if not uploaded:
            messages.error(request, "No file selected.")
            return redirect("cleaner:upload")

        fmt = request.POST.get("file_format", "csv")
        separator = request.POST.get("separator", ",") or ","

        try:
            content = uploaded.read().decode("utf-8", errors="replace")
            headers, data = services.parse_file(content, fmt, separator)
        except Exception as exc:
            messages.error(request, f"Could not parse file: {exc}")
            return redirect("cleaner:upload")

        if not headers:
            messages.error(request, "File appears to be empty or has no columns.")
            return redirect("cleaner:upload")

        if not request.session.session_key:
            request.session.create()

        uid = str(uuid.uuid4())
        ds = DataSession.objects.create(
            session_key=request.session.session_key,
            uid=uid,
            original_filename=uploaded.name,
            file_format=fmt,
            separator=separator,
            row_count_original=len(data),
            row_count_current=len(data),
        )
        ds.set_headers(headers)
        ds.set_visible(headers)
        ds.save()

        _set_session_data(request, uid, data, headers)
        return redirect("cleaner:workspace", uid=uid)

    return render(request, "cleaner/upload.html")


# ─────────────────────────────────────────────────────────────────────────────
# 2. Workspace (main editor view)
# ─────────────────────────────────────────────────────────────────────────────

def workspace(request, uid):
    ds = get_object_or_404(DataSession, uid=uid, session_key=request.session.session_key)
    data, headers = _get_session_data(request, uid)

    if data is None:
        messages.warning(request, "Session data expired. Please re-upload your file.")
        return redirect("cleaner:upload")

    preview = data[:100]
    op_log = ds.get_log()
    history = ds.operations.order_by("-applied_at")[:20]
    all_headers = ds.get_headers()

    ctx = {
        "ds": ds,
        "headers": headers,
        "all_headers": all_headers,
        "preview": preview,
        "total_rows": len(data),
        "op_log": op_log,
        "history": history,
    }
    return render(request, "cleaner/workspace.html", ctx)


# ─────────────────────────────────────────────────────────────────────────────
# 3. Select / reorder columns
# ─────────────────────────────────────────────────────────────────────────────

@require_POST
def op_select_columns(request, uid):
    data, headers = _get_session_data(request, uid)
    if data is None:
        messages.error(request, "Session expired.")
        return redirect("cleaner:upload")

    selected = request.POST.getlist("columns")
    if not selected:
        messages.error(request, "Select at least one column.")
        return redirect("cleaner:workspace", uid=uid)

    new_data, new_headers, affected, desc = services.select_columns(data, headers, selected)
    _apply_op(request, uid, "select_columns", new_data, new_headers, affected, desc)
    messages.success(request, desc)
    return redirect("cleaner:workspace", uid=uid)


# ─────────────────────────────────────────────────────────────────────────────
# 4. Rename columns
# ─────────────────────────────────────────────────────────────────────────────

@require_POST
def op_rename_columns(request, uid):
    data, headers = _get_session_data(request, uid)
    if data is None:
        messages.error(request, "Session expired.")
        return redirect("cleaner:upload")

    rename_map = {}
    for h in headers:
        new_name = request.POST.get(f"rename_{h}", "").strip()
        if new_name and new_name != h:
            rename_map[h] = new_name

    if not rename_map:
        messages.info(request, "No renames specified.")
        return redirect("cleaner:workspace", uid=uid)

    new_data, new_headers, affected, desc = services.rename_columns(data, headers, rename_map)
    _apply_op(request, uid, "rename_columns", new_data, new_headers, affected, desc)
    messages.success(request, desc)
    return redirect("cleaner:workspace", uid=uid)


# ─────────────────────────────────────────────────────────────────────────────
# 5. Scientific notation
# ─────────────────────────────────────────────────────────────────────────────

@require_POST
def op_scientific_notation(request, uid):
    data, headers = _get_session_data(request, uid)
    if data is None:
        return redirect("cleaner:upload")

    col = request.POST.get("col", "__all__")
    mode = request.POST.get("mode", "expand")

    try:
        new_data, new_headers, affected, desc = services.handle_scientific_notation(
            data, headers, col, mode
        )
    except Exception as exc:
        messages.error(request, str(exc))
        return redirect("cleaner:workspace", uid=uid)

    _apply_op(request, uid, "scientific_notation", new_data, new_headers, affected, desc)
    messages.success(request, desc)
    return redirect("cleaner:workspace", uid=uid)


# ─────────────────────────────────────────────────────────────────────────────
# 6. Convert dates
# ─────────────────────────────────────────────────────────────────────────────

@require_POST
def op_convert_dates(request, uid):
    data, headers = _get_session_data(request, uid)
    if data is None:
        return redirect("cleaner:upload")

    col = request.POST.get("col", "")
    from_fmt = request.POST.get("from_fmt", "")
    to_fmt = request.POST.get("to_fmt", "")

    if not (col and from_fmt and to_fmt):
        messages.error(request, "Column, source format, and target format are all required.")
        return redirect("cleaner:workspace", uid=uid)

    try:
        new_data, new_headers, affected, desc = services.convert_dates(
            data, headers, col, from_fmt, to_fmt
        )
    except Exception as exc:
        messages.error(request, str(exc))
        return redirect("cleaner:workspace", uid=uid)

    _apply_op(request, uid, "convert_dates", new_data, new_headers, affected, desc)
    messages.success(request, desc)
    return redirect("cleaner:workspace", uid=uid)


# ─────────────────────────────────────────────────────────────────────────────
# 7. Remove special characters
# ─────────────────────────────────────────────────────────────────────────────

@require_POST
def op_remove_special_chars(request, uid):
    data, headers = _get_session_data(request, uid)
    if data is None:
        return redirect("cleaner:upload")

    col = request.POST.get("col", "__all__")
    pattern = request.POST.get("pattern", r"[^a-zA-Z0-9\s]")

    try:
        new_data, new_headers, affected, desc = services.remove_special_characters(
            data, headers, col, pattern
        )
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("cleaner:workspace", uid=uid)

    _apply_op(request, uid, "remove_special_chars", new_data, new_headers, affected, desc)
    messages.success(request, desc)
    return redirect("cleaner:workspace", uid=uid)


# ─────────────────────────────────────────────────────────────────────────────
# 8. Combine columns
# ─────────────────────────────────────────────────────────────────────────────

@require_POST
def op_combine_columns(request, uid):
    data, headers = _get_session_data(request, uid)
    if data is None:
        return redirect("cleaner:upload")

    source_cols = request.POST.getlist("source_cols")
    separator = request.POST.get("separator", " ")
    new_name = request.POST.get("new_name", "combined").strip()
    keep_originals = request.POST.get("keep_originals") == "1"

    try:
        new_data, new_headers, affected, desc = services.combine_columns(
            data, headers, source_cols, separator, new_name, keep_originals
        )
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("cleaner:workspace", uid=uid)

    _apply_op(request, uid, "combine_columns", new_data, new_headers, affected, desc)
    messages.success(request, desc)
    return redirect("cleaner:workspace", uid=uid)


# ─────────────────────────────────────────────────────────────────────────────
# 9. Change case
# ─────────────────────────────────────────────────────────────────────────────

@require_POST
def op_change_case(request, uid):
    data, headers = _get_session_data(request, uid)
    if data is None:
        return redirect("cleaner:upload")

    col = request.POST.get("col", "__all__")
    case_type = request.POST.get("case_type", "lower")

    new_data, new_headers, affected, desc = services.change_case(data, headers, col, case_type)
    _apply_op(request, uid, "change_case", new_data, new_headers, affected, desc)
    messages.success(request, desc)
    return redirect("cleaner:workspace", uid=uid)


# ─────────────────────────────────────────────────────────────────────────────
# 10. Replace NAs
# ─────────────────────────────────────────────────────────────────────────────

@require_POST
def op_replace_nas(request, uid):
    data, headers = _get_session_data(request, uid)
    if data is None:
        return redirect("cleaner:upload")

    col = request.POST.get("col", "__all__")
    fill_value = request.POST.get("fill_value", "")

    new_data, new_headers, affected, desc = services.replace_nas(data, headers, col, fill_value)
    _apply_op(request, uid, "replace_nas", new_data, new_headers, affected, desc)
    messages.success(request, desc)
    return redirect("cleaner:workspace", uid=uid)


# ─────────────────────────────────────────────────────────────────────────────
# 11. Replace by condition
# ─────────────────────────────────────────────────────────────────────────────

@require_POST
def op_replace_by_condition(request, uid):
    data, headers = _get_session_data(request, uid)
    if data is None:
        return redirect("cleaner:upload")

    col = request.POST.get("col", "__all__")
    mode = request.POST.get("mode", "exact")
    find_value = request.POST.get("find_value", "")
    replace_value = request.POST.get("replace_value", "")

    try:
        new_data, new_headers, affected, desc = services.replace_by_condition(
            data, headers, col, mode, find_value, replace_value
        )
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("cleaner:workspace", uid=uid)

    _apply_op(request, uid, "replace_by_condition", new_data, new_headers, affected, desc)
    messages.success(request, desc)
    return redirect("cleaner:workspace", uid=uid)


# ─────────────────────────────────────────────────────────────────────────────
# 12. Shift values
# ─────────────────────────────────────────────────────────────────────────────

@require_POST
def op_shift_values(request, uid):
    data, headers = _get_session_data(request, uid)
    if data is None:
        return redirect("cleaner:upload")

    from_col = request.POST.get("from_col", "")
    to_col = request.POST.get("to_col", "").strip()
    condition = request.POST.get("condition", "contains")
    condition_value = request.POST.get("condition_value", "")
    remove_from_source = request.POST.get("remove_from_source") == "1"

    if not (from_col and to_col):
        messages.error(request, "Source and target columns are required.")
        return redirect("cleaner:workspace", uid=uid)

    try:
        new_data, new_headers, affected, desc = services.shift_values(
            data, headers, from_col, to_col, condition, condition_value, remove_from_source
        )
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("cleaner:workspace", uid=uid)

    _apply_op(request, uid, "shift_values", new_data, new_headers, affected, desc)
    messages.success(request, desc)
    return redirect("cleaner:workspace", uid=uid)


# ─────────────────────────────────────────────────────────────────────────────
# 13. Fill defaults
# ─────────────────────────────────────────────────────────────────────────────

@require_POST
def op_fill_defaults(request, uid):
    data, headers = _get_session_data(request, uid)
    if data is None:
        return redirect("cleaner:upload")

    col = request.POST.get("col", "")
    default_value = request.POST.get("default_value", "")
    only_empty = request.POST.get("only_empty") != "0"

    if not col:
        messages.error(request, "Column is required.")
        return redirect("cleaner:workspace", uid=uid)

    new_data, new_headers, affected, desc = services.fill_defaults(
        data, headers, col, default_value, only_empty
    )
    _apply_op(request, uid, "fill_defaults", new_data, new_headers, affected, desc)
    messages.success(request, desc)
    return redirect("cleaner:workspace", uid=uid)


# ─────────────────────────────────────────────────────────────────────────────
# 14. Add column
# ─────────────────────────────────────────────────────────────────────────────

@require_POST
def op_add_column(request, uid):
    data, headers = _get_session_data(request, uid)
    if data is None:
        return redirect("cleaner:upload")

    col_name = request.POST.get("col_name", "").strip()
    default_value = request.POST.get("default_value", "")
    position = request.POST.get("position", "end")

    if not col_name:
        messages.error(request, "Column name is required.")
        return redirect("cleaner:workspace", uid=uid)

    try:
        new_data, new_headers, affected, desc = services.add_column(
            data, headers, col_name, default_value, position
        )
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("cleaner:workspace", uid=uid)

    _apply_op(request, uid, "add_column", new_data, new_headers, affected, desc)
    messages.success(request, desc)
    return redirect("cleaner:workspace", uid=uid)


# ─────────────────────────────────────────────────────────────────────────────
# 15. Trim whitespace
# ─────────────────────────────────────────────────────────────────────────────

@require_POST
def op_trim_whitespace(request, uid):
    data, headers = _get_session_data(request, uid)
    if data is None:
        return redirect("cleaner:upload")

    col = request.POST.get("col", "__all__")
    new_data, new_headers, affected, desc = services.trim_whitespace(data, headers, col)
    _apply_op(request, uid, "trim_whitespace", new_data, new_headers, affected, desc)
    messages.success(request, desc)
    return redirect("cleaner:workspace", uid=uid)


# ─────────────────────────────────────────────────────────────────────────────
# 16. Remove duplicates
# ─────────────────────────────────────────────────────────────────────────────

@require_POST
def op_remove_duplicates(request, uid):
    data, headers = _get_session_data(request, uid)
    if data is None:
        return redirect("cleaner:upload")

    keep = request.POST.get("keep", "first")
    new_data, new_headers, affected, desc = services.remove_duplicates(data, headers, keep)
    _apply_op(request, uid, "remove_duplicates", new_data, new_headers, affected, desc)
    messages.success(request, desc)
    return redirect("cleaner:workspace", uid=uid)


# ─────────────────────────────────────────────────────────────────────────────
# 17. Export
# ─────────────────────────────────────────────────────────────────────────────

def export(request, uid):
    ds = get_object_or_404(DataSession, uid=uid, session_key=request.session.session_key)
    data, headers = _get_session_data(request, uid)

    if data is None:
        messages.error(request, "Session expired — please re-upload.")
        return redirect("cleaner:upload")

    fmt = request.GET.get("fmt", ds.file_format)
    separator = request.GET.get("separator", ds.separator) or ","

    content, content_type, ext = services.export_data(data, headers, fmt, separator)
    stem = ds.original_filename.rsplit(".", 1)[0]
    filename = f"{stem}_cleaned.{ext}"

    response = HttpResponse(content, content_type=f"{content_type}; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


# ─────────────────────────────────────────────────────────────────────────────
# 18. Session history (AJAX helper)
# ─────────────────────────────────────────────────────────────────────────────

def session_history(request, uid):
    """Return the operation log as JSON for dynamic updates."""
    ds = get_object_or_404(DataSession, uid=uid, session_key=request.session.session_key)
    ops = list(
        ds.operations.values("op_type", "description", "rows_affected", "applied_at")
        .order_by("applied_at")
    )
    for op in ops:
        op["applied_at"] = op["applied_at"].isoformat()
    return JsonResponse({"operations": ops, "row_count": ds.row_count_current})