from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase

from . import services
from .models import DataSession, OperationHistory
from .views import _safe_filename_stem


class SafeFilenameStemTests(TestCase):
    """Unit tests for the export-filename sanitiser."""

    def test_blank_falls_back(self):
        self.assertEqual(_safe_filename_stem("", "fallback"), "fallback")
        self.assertEqual(_safe_filename_stem("   ", "fallback"), "fallback")

    def test_strips_matching_extension(self):
        self.assertEqual(_safe_filename_stem("report.csv", "fb"), "report")
        self.assertEqual(_safe_filename_stem("report.JSON", "fb"), "report")

    def test_keeps_inner_dots_and_spaces(self):
        self.assertEqual(_safe_filename_stem("q3 report.v2", "fb"), "q3 report.v2")

    def test_strips_directory_components(self):
        self.assertEqual(_safe_filename_stem("../../etc/passwd", "fb"), "passwd")
        self.assertEqual(_safe_filename_stem(r"C:\secret\data", "fb"), "data")

    def test_removes_header_injection_and_illegal_chars(self):
        self.assertEqual(
            _safe_filename_stem('a"b\r\nX: y', "fb"), "abX y")

    def test_only_illegal_chars_falls_back(self):
        self.assertEqual(_safe_filename_stem("***", "fb"), "fb")
        self.assertEqual(_safe_filename_stem("..", "fb"), "fb")


class MergeDatasetsServiceTests(TestCase):
    """Unit tests for services.merge_datasets (pure function)."""

    def setUp(self):
        self.ds_a = ("a.csv",
                     ["id", "name"],
                     [{"id": "1", "name": "alice"}, {"id": "2", "name": "bob"}])
        self.ds_b = ("b.csv",
                     ["id", "age"],
                     [{"id": "3", "age": "30"}])

    def test_union_keeps_all_columns(self):
        headers, data, desc = services.merge_datasets([self.ds_a, self.ds_b], "union")
        self.assertEqual(headers, ["id", "name", "age"])
        self.assertEqual(len(data), 3)
        self.assertEqual(data[0], {"id": "1", "name": "alice", "age": ""})
        self.assertEqual(data[2], {"id": "3", "name": "", "age": "30"})

    def test_intersection_keeps_common_columns(self):
        headers, data, desc = services.merge_datasets([self.ds_a, self.ds_b], "intersection")
        self.assertEqual(headers, ["id"])
        self.assertEqual([r["id"] for r in data], ["1", "2", "3"])

    def test_source_column_records_filename(self):
        headers, data, _ = services.merge_datasets(
            [self.ds_a, self.ds_b], "union", "source_file")
        self.assertIn("source_file", headers)
        self.assertEqual([r["source_file"] for r in data], ["a.csv", "a.csv", "b.csv"])

    def test_source_column_collision_raises(self):
        with self.assertRaises(ValueError):
            services.merge_datasets([self.ds_a, self.ds_b], "union", "id")

    def test_single_file_raises(self):
        with self.assertRaises(ValueError):
            services.merge_datasets([self.ds_a])

    def test_no_common_columns_raises(self):
        ds_c = ("c.csv", ["x"], [{"x": "9"}])
        with self.assertRaises(ValueError):
            services.merge_datasets([self.ds_a, ds_c], "intersection")

    def test_positional_maps_by_position_ignoring_headers(self):
        # Same column COUNT, different header NAMES.
        ds_x = ("x.csv", ["a", "b"],
                [{"a": "1", "b": "alice"}])
        ds_y = ("y.csv", ["foo", "bar"],
                [{"foo": "2", "bar": "bob"}])
        headers, data, _ = services.merge_datasets(
            [ds_x, ds_y], "positional", new_columns=["id", "name"])
        self.assertEqual(headers, ["id", "name"])
        self.assertEqual(data, [{"id": "1", "name": "alice"},
                                {"id": "2", "name": "bob"}])

    def test_positional_with_source_column(self):
        ds_x = ("x.csv", ["a", "b"], [{"a": "1", "b": "alice"}])
        ds_y = ("y.csv", ["foo", "bar"], [{"foo": "2", "bar": "bob"}])
        headers, data, _ = services.merge_datasets(
            [ds_x, ds_y], "positional",
            source_col="src", new_columns=["id", "name"])
        self.assertEqual(headers, ["id", "name", "src"])
        self.assertEqual([r["src"] for r in data], ["x.csv", "y.csv"])

    def test_positional_column_count_mismatch_raises(self):
        ds_x = ("x.csv", ["a", "b"], [{"a": "1", "b": "2"}])
        ds_y = ("y.csv", ["p", "q", "r"], [{"p": "3", "q": "4", "r": "5"}])
        with self.assertRaisesRegex(ValueError, "y.csv"):
            services.merge_datasets(
                [ds_x, ds_y], "positional", new_columns=["c1", "c2"])

    def test_positional_requires_new_columns(self):
        with self.assertRaises(ValueError):
            services.merge_datasets([self.ds_a, self.ds_b], "positional")

    def test_positional_duplicate_names_raise(self):
        ds_x = ("x.csv", ["a", "b"], [{"a": "1", "b": "2"}])
        ds_y = ("y.csv", ["c", "d"], [{"c": "3", "d": "4"}])
        with self.assertRaises(ValueError):
            services.merge_datasets(
                [ds_x, ds_y], "positional", new_columns=["dup", "dup"])


class MergeViewTests(TestCase):
    """Integration tests for the /merge/ flow through workspace and export."""

    def _post_merge(self, **extra):
        f1 = SimpleUploadedFile("jan.csv", b"id,name\n1,alice\n2,bob\n")
        f2 = SimpleUploadedFile("feb.csv", b"id,name,city\n3,carol,paris\n")
        payload = {"files": [f1, f2], "file_format": "csv",
                   "separator": ",", "mode": "union"}
        payload.update(extra)
        return self.client.post("/merge/", payload)

    def test_get_renders_form(self):
        resp = self.client.get("/merge/")
        self.assertEqual(resp.status_code, 200)
        self.assertTemplateUsed(resp, "cleaner/merge.html")

    def test_merge_creates_session_and_workspace_renders(self):
        resp = self._post_merge()
        self.assertEqual(resp.status_code, 302)

        ds = DataSession.objects.get()
        self.assertEqual(ds.original_filename, "jan_merged.csv")
        self.assertEqual(ds.row_count_current, 3)
        self.assertEqual(ds.get_headers(), ["id", "name", "city"])

        op = OperationHistory.objects.get(session=ds)
        self.assertEqual(op.op_type, "merge_files")
        self.assertEqual(op.rows_affected, 3)
        self.assertEqual(op.params["files"], ["jan.csv", "feb.csv"])

        ws = self.client.get(resp.url)
        self.assertEqual(ws.status_code, 200)
        self.assertEqual(ws.context["total_rows"], 3)
        self.assertEqual(ws.context["headers"], ["id", "name", "city"])

    def test_merge_with_source_column(self):
        resp = self._post_merge(add_source="1", source_col="source_file")
        ws = self.client.get(resp.url)
        self.assertEqual(ws.context["headers"], ["id", "name", "city", "source_file"])
        self.assertEqual(ws.context["preview"][0]["source_file"], "jan.csv")
        self.assertEqual(ws.context["preview"][2]["source_file"], "feb.csv")

    def test_merged_data_exports_as_csv(self):
        resp = self._post_merge()
        uid = resp.url.strip("/")
        exp = self.client.get(f"/{uid}/export/?fmt=csv")
        self.assertEqual(exp.status_code, 200)
        self.assertIn("jan_merged_cleaned.csv", exp["Content-Disposition"])
        body = exp.content.decode()
        self.assertEqual(body.splitlines()[0], "id,name,city")
        self.assertEqual(len(body.splitlines()), 4)

    def test_merged_data_exports_as_tsv(self):
        resp = self._post_merge()
        uid = resp.url.strip("/")
        exp = self.client.get(f"/{uid}/export/?fmt=tsv")
        self.assertEqual(exp.content.decode().splitlines()[0], "id\tname\tcity")

    def test_tsv_input_files(self):
        t1 = SimpleUploadedFile("a.tsv", b"x\ty\n1\t2\n")
        t2 = SimpleUploadedFile("b.tsv", b"x\ty\n3\t4\n")
        resp = self.client.post("/merge/", {
            "files": [t1, t2], "file_format": "tsv", "mode": "union"})
        ws = self.client.get(resp.url)
        self.assertEqual(ws.context["total_rows"], 2)
        self.assertEqual(ws.context["headers"], ["x", "y"])

    def test_single_file_rejected(self):
        f1 = SimpleUploadedFile("only.csv", b"a\n1\n")
        resp = self.client.post(
            "/merge/",
            {"files": [f1], "file_format": "csv", "separator": ","},
            follow=True)
        msgs = [str(m) for m in resp.context["messages"]]
        self.assertIn("Select at least 2 files to merge.", msgs)
        self.assertEqual(DataSession.objects.count(), 0)

    def test_empty_file_rejected(self):
        f1 = SimpleUploadedFile("ok.csv", b"a\n1\n")
        f2 = SimpleUploadedFile("empty.csv", b"")
        resp = self.client.post(
            "/merge/",
            {"files": [f1, f2], "file_format": "csv", "separator": ","},
            follow=True)
        msgs = [str(m) for m in resp.context["messages"]]
        self.assertTrue(any("empty.csv" in m for m in msgs))
        self.assertEqual(DataSession.objects.count(), 0)

    def test_positional_merge_through_view(self):
        # Two files, same column count, different header names.
        f1 = SimpleUploadedFile("q1.csv", b"a,b\n1,alice\n2,bob\n")
        f2 = SimpleUploadedFile("q2.csv", b"foo,bar\n3,carol\n")
        resp = self.client.post("/merge/", {
            "files": [f1, f2], "file_format": "csv", "separator": ",",
            "mode": "positional", "new_columns": "id\nname"})
        self.assertEqual(resp.status_code, 302)
        ws = self.client.get(resp.url)
        self.assertEqual(ws.context["headers"], ["id", "name"])
        self.assertEqual(ws.context["total_rows"], 3)
        self.assertEqual(ws.context["preview"][0], {"id": "1", "name": "alice"})
        self.assertEqual(ws.context["preview"][2], {"id": "3", "name": "carol"})

    def test_positional_mismatch_rejected_through_view(self):
        f1 = SimpleUploadedFile("a.csv", b"a,b\n1,2\n")
        f2 = SimpleUploadedFile("b.csv", b"p,q,r\n3,4,5\n")
        resp = self.client.post("/merge/", {
            "files": [f1, f2], "file_format": "csv", "separator": ",",
            "mode": "positional", "new_columns": "c1, c2"}, follow=True)
        msgs = [str(m) for m in resp.context["messages"]]
        self.assertTrue(any("b.csv" in m for m in msgs))
        self.assertEqual(DataSession.objects.count(), 0)

    def test_no_common_columns_rejected(self):
        f1 = SimpleUploadedFile("a.csv", b"p,q\n1,2\n")
        f2 = SimpleUploadedFile("b.csv", b"r,s\n3,4\n")
        resp = self.client.post(
            "/merge/",
            {"files": [f1, f2], "file_format": "csv",
             "separator": ",", "mode": "intersection"},
            follow=True)
        msgs = [str(m) for m in resp.context["messages"]]
        self.assertIn("Files have no columns in common", msgs)


class ColumnValueCountsServiceTests(TestCase):
    """Unit tests for services.column_value_counts (pure function)."""

    def setUp(self):
        self.headers = ["city", "n"]
        self.data = [
            {"city": "paris", "n": "1"},
            {"city": "london", "n": "2"},
            {"city": "paris", "n": "3"},
            {"city": "paris", "n": "4"},
            {"city": "london", "n": "5"},
            {"city": "rome", "n": "6"},
        ]

    def test_counts_sorted_by_frequency_then_value(self):
        headers, rows = services.column_value_counts(self.data, self.headers, "city")
        self.assertEqual(headers, ["city", "count"])
        self.assertEqual(rows, [
            {"city": "paris", "count": "3"},
            {"city": "london", "count": "2"},
            {"city": "rome", "count": "1"},
        ])

    def test_min_count_keeps_only_common_values(self):
        _, rows = services.column_value_counts(self.data, self.headers, "city", min_count=2)
        self.assertEqual([r["city"] for r in rows], ["paris", "london"])
        self.assertNotIn("rome", [r["city"] for r in rows])

    def test_high_min_count_yields_empty(self):
        _, rows = services.column_value_counts(self.data, self.headers, "city", min_count=99)
        self.assertEqual(rows, [])

    def test_unknown_column_raises(self):
        with self.assertRaises(ValueError):
            services.column_value_counts(self.data, self.headers, "nope")

    def test_count_column_renamed_when_source_is_count(self):
        data = [{"count": "a"}, {"count": "a"}, {"count": "b"}]
        headers, rows = services.column_value_counts(data, ["count"], "count")
        self.assertEqual(headers, ["count", "count_"])
        self.assertEqual(rows[0], {"count": "a", "count_": "2"})

    def test_empty_values_are_counted(self):
        data = [{"x": ""}, {"x": ""}, {"x": "z"}]
        _, rows = services.column_value_counts(data, ["x"], "x", min_count=2)
        self.assertEqual(rows, [{"x": "", "count": "2"}])


class MapColumnValueServiceTests(TestCase):
    """Unit tests for services.map_column_value (pure function)."""

    def setUp(self):
        self.headers = ["name", "abbrv"]
        self.data = [
            {"name": "united nations", "abbrv": ""},
            {"name": "world health organization", "abbrv": ""},
            {"name": "united nations", "abbrv": "old"},
            {"name": "nato", "abbrv": "nato"},
        ]

    def test_exact_match_writes_target(self):
        new_data, _, affected, _ = services.map_column_value(
            self.data, self.headers, "name", "abbrv",
            "exact", "united nations", "un")
        self.assertEqual(affected, 2)
        self.assertEqual(new_data[0]["abbrv"], "un")
        self.assertEqual(new_data[2]["abbrv"], "un")   # overwrites "old"
        self.assertEqual(new_data[3]["abbrv"], "nato")  # untouched

    def test_does_not_mutate_input(self):
        services.map_column_value(
            self.data, self.headers, "name", "abbrv",
            "exact", "united nations", "un")
        self.assertEqual(self.data[0]["abbrv"], "")

    def test_iexact_is_case_insensitive(self):
        _, _, affected, _ = services.map_column_value(
            self.data, self.headers, "name", "abbrv",
            "iexact", "UNITED NATIONS", "un")
        self.assertEqual(affected, 2)

    def test_contains_mode(self):
        _, _, affected, _ = services.map_column_value(
            self.data, self.headers, "name", "abbrv",
            "contains", "health", "who")
        self.assertEqual(affected, 1)

    def test_regex_mode(self):
        _, _, affected, _ = services.map_column_value(
            self.data, self.headers, "name", "abbrv",
            "regex", r"^united", "un")
        self.assertEqual(affected, 2)

    def test_only_empty_skips_filled_target(self):
        new_data, _, affected, _ = services.map_column_value(
            self.data, self.headers, "name", "abbrv",
            "exact", "united nations", "un", only_empty=True)
        self.assertEqual(affected, 1)          # only the row with empty abbrv
        self.assertEqual(new_data[0]["abbrv"], "un")
        self.assertEqual(new_data[2]["abbrv"], "old")  # kept, already filled

    def test_bad_regex_raises(self):
        with self.assertRaises(ValueError):
            services.map_column_value(
                self.data, self.headers, "name", "abbrv", "regex", "[", "x")

    def test_unknown_column_raises(self):
        with self.assertRaises(ValueError):
            services.map_column_value(
                self.data, self.headers, "nope", "abbrv", "exact", "a", "b")


class MapValueViewTests(TestCase):
    """Integration test for the op_map_value endpoint."""

    def _make_session(self):
        content = b"name,abbrv\nunited nations,\nnato,nato\nunited nations,\n"
        f = SimpleUploadedFile("orgs.csv", content)
        resp = self.client.post("/", {
            "file": f, "file_format": "csv", "separator": ","})
        return resp.url.strip("/")

    def test_map_applies_and_logs(self):
        uid = self._make_session()
        resp = self.client.post(f"/{uid}/op/map-value/", {
            "source_col": "name", "target_col": "abbrv",
            "match_mode": "exact", "match_value": "united nations",
            "set_value": "un"})
        self.assertEqual(resp.status_code, 302)
        ws = self.client.get(resp.url)
        rows = ws.context["preview"]
        self.assertEqual(rows[0]["abbrv"], "un")
        self.assertEqual(rows[1]["abbrv"], "nato")
        self.assertEqual(rows[2]["abbrv"], "un")
        self.assertTrue(OperationHistory.objects.filter(
            session__uid=uid, op_type="map_value").exists())

    def test_missing_columns_rejected(self):
        uid = self._make_session()
        resp = self.client.post(f"/{uid}/op/map-value/", {
            "source_col": "", "target_col": "",
            "match_mode": "exact", "match_value": "x", "set_value": "y"},
            follow=True)
        msgs = [str(m) for m in resp.context["messages"]]
        self.assertTrue(any("required" in m for m in msgs))


class ExportValueCountsViewTests(TestCase):
    """Integration tests for the /export/values/ download endpoint."""

    def _make_session(self):
        content = b"city,amount\nparis,10\nlondon,20\nparis,30\nparis,40\nlondon,45\nrome,50\n"
        f = SimpleUploadedFile("trips.csv", content)
        resp = self.client.post("/", {
            "file": f, "file_format": "csv", "separator": ","})
        return resp.url.strip("/")

    def test_default_exports_common_values_as_csv(self):
        uid = self._make_session()
        resp = self.client.get(f"/{uid}/export/values/?col=city&min_count=2&fmt=csv")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("trips_city_values.csv", resp["Content-Disposition"])
        lines = resp.content.decode().splitlines()
        self.assertEqual(lines[0], "city,count")
        self.assertEqual(lines[1], "paris,3")
        # london (2) qualifies; rome (1) is filtered out by min_count=2
        self.assertIn("london,2", lines)
        self.assertFalse(any("rome" in l for l in lines))

    def test_min_count_one_includes_all_values(self):
        uid = self._make_session()
        resp = self.client.get(f"/{uid}/export/values/?col=city&min_count=1")
        body = resp.content.decode()
        self.assertIn("rome,1", body)

    def test_json_format(self):
        uid = self._make_session()
        resp = self.client.get(f"/{uid}/export/values/?col=city&min_count=1&fmt=json")
        import json as _json
        payload = _json.loads(resp.content.decode())
        self.assertEqual(payload[0], {"city": "paris", "count": "3"})

    def test_invalid_column_redirects_with_message(self):
        uid = self._make_session()
        resp = self.client.get(f"/{uid}/export/values/?col=nope", follow=True)
        msgs = [str(m) for m in resp.context["messages"]]
        self.assertTrue(any("valid column" in m for m in msgs))

    def test_no_qualifying_values_redirects_with_message(self):
        uid = self._make_session()
        resp = self.client.get(f"/{uid}/export/values/?col=city&min_count=99", follow=True)
        msgs = [str(m) for m in resp.context["messages"]]
        self.assertTrue(any("occur at least" in m for m in msgs))


class FilterRowsServiceTests(TestCase):
    """Unit tests for services.filter_rows (pure function)."""

    def setUp(self):
        self.headers = ["country", "amount"]
        self.data = [
            {"country": "US", "amount": "30"},
            {"country": "us", "amount": "10"},
            {"country": "UK", "amount": "20"},
            {"country": "", "amount": "5"},
        ]

    def test_exact_match(self):
        rows = services.filter_rows(self.data, self.headers, "country", "exact", "US")
        self.assertEqual(rows, [{"country": "US", "amount": "30"}])

    def test_iexact_match(self):
        rows = services.filter_rows(self.data, self.headers, "country", "iexact", "us")
        self.assertEqual([r["country"] for r in rows], ["US", "us"])

    def test_numeric_gt(self):
        rows = services.filter_rows(self.data, self.headers, "amount", "gt", "15")
        self.assertEqual({r["country"] for r in rows}, {"US", "UK"})

    def test_empty_and_not_empty(self):
        empty = services.filter_rows(self.data, self.headers, "country", "empty", "")
        self.assertEqual(len(empty), 1)
        not_empty = services.filter_rows(self.data, self.headers, "country", "not_empty", "")
        self.assertEqual(len(not_empty), 3)

    def test_sort_numeric_ascending(self):
        rows = services.filter_rows(
            self.data, self.headers, "amount", "not_empty", "",
            sort_col="amount", sort_dir="asc")
        self.assertEqual([r["amount"] for r in rows], ["5", "10", "20", "30"])

    def test_sort_descending(self):
        rows = services.filter_rows(
            self.data, self.headers, "amount", "not_empty", "",
            sort_col="amount", sort_dir="desc")
        self.assertEqual([r["amount"] for r in rows], ["30", "20", "10", "5"])

    def test_multi_column_sort_primary_then_secondary(self):
        data = [
            {"country": "US", "amount": "30"},
            {"country": "UK", "amount": "20"},
            {"country": "US", "amount": "10"},
            {"country": "UK", "amount": "40"},
        ]
        rows = services.filter_rows(
            data, self.headers, "amount", "not_empty", "",
            sort_specs=[("country", "asc"), ("amount", "desc")])
        # Primary: country asc (UK before US). Secondary: amount desc within country.
        self.assertEqual(
            [(r["country"], r["amount"]) for r in rows],
            [("UK", "40"), ("UK", "20"), ("US", "30"), ("US", "10")])

    def test_multi_sort_ignores_unknown_columns(self):
        rows = services.filter_rows(
            self.data, self.headers, "amount", "not_empty", "",
            sort_specs=[("nope", "asc"), ("amount", "asc")])
        self.assertEqual([r["amount"] for r in rows], ["5", "10", "20", "30"])

    def test_bad_regex_raises(self):
        with self.assertRaises(ValueError):
            services.filter_rows(self.data, self.headers, "country", "regex", "[")

    def test_unknown_column_raises(self):
        with self.assertRaises(ValueError):
            services.filter_rows(self.data, self.headers, "nope", "exact", "x")

    def test_does_not_mutate_or_lose_columns(self):
        rows = services.filter_rows(self.data, self.headers, "country", "exact", "US")
        self.assertEqual(set(rows[0].keys()), {"country", "amount"})
        self.assertEqual(len(self.data), 4)  # source untouched


class ExportFilteredViewTests(TestCase):
    """Integration tests for the /export/filtered/ endpoint."""

    def _make_session(self):
        content = (b"country,amount\nUS,30\nUK,20\nUS,10\nFR,5\n")
        f = SimpleUploadedFile("sales.csv", content)
        resp = self.client.post("/", {
            "file": f, "file_format": "csv", "separator": ","})
        return resp.url.strip("/")

    def test_filter_exact_exports_matching_rows(self):
        uid = self._make_session()
        resp = self.client.get(
            f"/{uid}/export/filtered/", {"col": "country", "mode": "exact",
                                         "value": "US", "fmt": "csv"})
        self.assertEqual(resp.status_code, 200)
        lines = resp.content.decode().splitlines()
        self.assertEqual(lines[0], "country,amount")
        self.assertEqual(len(lines), 3)  # header + 2 US rows
        self.assertTrue(all("US" in l for l in lines[1:]))

    def test_filter_with_sort(self):
        uid = self._make_session()
        resp = self.client.get(
            f"/{uid}/export/filtered/", {"col": "country", "mode": "exact",
                                         "value": "US", "sort_col": "amount",
                                         "sort_dir": "asc", "fmt": "csv"})
        lines = resp.content.decode().splitlines()
        self.assertEqual(lines[1], "US,10")
        self.assertEqual(lines[2], "US,30")

    def test_multi_column_sort_through_view(self):
        content = b"country,amount\nUS,30\nUK,20\nUS,10\nUK,40\n"
        f = SimpleUploadedFile("m.csv", content)
        uid = self.client.post("/", {
            "file": f, "file_format": "csv", "separator": ","}).url.strip("/")
        # Paired lists preserve order: (country asc, amount desc).
        resp = self.client.get(
            f"/{uid}/export/filtered/",
            {"col": "amount", "mode": "not_empty", "value": "",
             "sort_col": ["country", "amount"], "sort_dir": ["asc", "desc"]})
        lines = resp.content.decode().splitlines()
        self.assertEqual(lines[1:], ["UK,40", "UK,20", "US,30", "US,10"])

    def test_custom_filename(self):
        uid = self._make_session()
        resp = self.client.get(
            f"/{uid}/export/filtered/", {"col": "country", "mode": "exact",
                                         "value": "US", "filename": "us_only"})
        self.assertIn('filename="us_only.csv"', resp["Content-Disposition"])

    def test_default_filename(self):
        uid = self._make_session()
        resp = self.client.get(
            f"/{uid}/export/filtered/", {"col": "country", "mode": "exact", "value": "US"})
        self.assertIn('filename="sales_filtered.csv"', resp["Content-Disposition"])

    def test_no_matches_redirects_with_message(self):
        uid = self._make_session()
        resp = self.client.get(
            f"/{uid}/export/filtered/",
            {"col": "country", "mode": "exact", "value": "ZZ"}, follow=True)
        msgs = [str(m) for m in resp.context["messages"]]
        self.assertTrue(any("No rows matched" in m for m in msgs))

    def test_invalid_column_redirects(self):
        uid = self._make_session()
        resp = self.client.get(
            f"/{uid}/export/filtered/", {"col": "nope", "value": "x"}, follow=True)
        msgs = [str(m) for m in resp.context["messages"]]
        self.assertTrue(any("valid column" in m for m in msgs))


class ExportFilenameViewTests(TestCase):
    """Integration tests for custom export filenames via the export endpoint."""

    def _make_session(self):
        f = SimpleUploadedFile("data.csv", b"a,b\n1,2\n")
        resp = self.client.post("/", {
            "file": f, "file_format": "csv", "separator": ","})
        return resp.url.strip("/")

    def test_default_filename_when_omitted(self):
        uid = self._make_session()
        resp = self.client.get(f"/{uid}/export/?fmt=csv")
        self.assertIn('filename="data_cleaned.csv"', resp["Content-Disposition"])

    def test_custom_filename_applied(self):
        uid = self._make_session()
        resp = self.client.get(f"/{uid}/export/?fmt=csv&filename=my_report")
        self.assertIn('filename="my_report.csv"', resp["Content-Disposition"])

    def test_custom_filename_extension_matches_format(self):
        uid = self._make_session()
        # User types a .csv name but exports JSON → extension follows the format.
        resp = self.client.get(f"/{uid}/export/?fmt=json&filename=my_report.csv")
        self.assertIn('filename="my_report.json"', resp["Content-Disposition"])

    def test_unsafe_filename_is_sanitised(self):
        uid = self._make_session()
        resp = self.client.get(
            f"/{uid}/export/", {"fmt": "csv", "filename": "../../etc/pa*ss wd"})
        # basename kept, illegal chars stripped, spaces preserved.
        self.assertIn('filename="pass wd.csv"', resp["Content-Disposition"])
