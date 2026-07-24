"""
cleaner/urls.py
"""
from django.urls import path
from . import views

app_name = "cleaner"

urlpatterns = [
    # ── Upload ──────────────────────────────────────────────
    path("", views.upload, name="upload"),

    # ── Merge ───────────────────────────────────────────────
    path("merge/", views.merge, name="merge"),

    # ── Workspace ───────────────────────────────────────────
    path("<uuid:uid>/", views.workspace, name="workspace"),

    # ── Operations ──────────────────────────────────────────
    path("<uuid:uid>/op/select-columns/",      views.op_select_columns,      name="op_select_columns"),
    path("<uuid:uid>/op/rename-columns/",      views.op_rename_columns,      name="op_rename_columns"),
    path("<uuid:uid>/op/trim-whitespace/",     views.op_trim_whitespace,     name="op_trim_whitespace"),
    path("<uuid:uid>/op/change-case/",         views.op_change_case,         name="op_change_case"),
    path("<uuid:uid>/op/remove-duplicates/",   views.op_remove_duplicates,   name="op_remove_duplicates"),
    path("<uuid:uid>/op/replace-nas/",         views.op_replace_nas,         name="op_replace_nas"),
    path("<uuid:uid>/op/replace-by-condition/",views.op_replace_by_condition,name="op_replace_by_condition"),
    path("<uuid:uid>/op/remove-special-chars/",views.op_remove_special_chars,name="op_remove_special_chars"),
    path("<uuid:uid>/op/convert-dates/",       views.op_convert_dates,       name="op_convert_dates"),
    path("<uuid:uid>/op/scientific-notation/", views.op_scientific_notation, name="op_scientific_notation"),
    path("<uuid:uid>/op/combine-columns/",     views.op_combine_columns,     name="op_combine_columns"),
    path("<uuid:uid>/op/shift-values/",        views.op_shift_values,        name="op_shift_values"),
    path("<uuid:uid>/op/fill-defaults/",       views.op_fill_defaults,       name="op_fill_defaults"),
    path("<uuid:uid>/op/add-column/",          views.op_add_column,          name="op_add_column"),
    path("<uuid:uid>/op/map-value/",           views.op_map_value,           name="op_map_value"),

    # ── Export ──────────────────────────────────────────────
    path("<uuid:uid>/export/", views.export, name="export"),
    path("<uuid:uid>/export/values/", views.export_value_counts, name="export_value_counts"),
    path("<uuid:uid>/export/filtered/", views.export_filtered, name="export_filtered"),

    # ── AJAX ────────────────────────────────────────────────
    path("<uuid:uid>/history.json", views.session_history, name="session_history"),
]