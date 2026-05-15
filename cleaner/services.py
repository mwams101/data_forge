"""
cleaner/services.py
All data transformation logic lives here, decoupled from Django views.
Each public function receives a list-of-dicts (the dataset) and
a list of column headers, mutates a copy, and returns
(new_data, new_headers, rows_affected, description).
"""
import re
import json
import csv
import io


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

NA_VALUES = {'', 'N/A', 'NA', 'null', 'NULL', 'None', 'none', 'nan', 'NaN', 'undefined'}


def is_na(value):
    return value is None or str(value).strip() in NA_VALUES


def copy_data(data):
    return [row.copy() for row in data]


def _sci_re():
    return re.compile(r'^[+-]?\d+(\.\d+)?[eE][+-]?\d+$')


# ─────────────────────────────────────────────────────────────────────────────
# 1. Parse uploaded file
# ─────────────────────────────────────────────────────────────────────────────

def parse_file(file_content: str, file_format: str, separator: str = ','):
    """
    Returns (headers: list[str], data: list[dict]).
    """
    if file_format == 'json':
        raw = json.loads(file_content)
        if isinstance(raw, list):
            rows = raw
        elif isinstance(raw, dict):
            # Try common wrapper keys
            for key in ('data', 'rows', 'records', 'items'):
                if key in raw and isinstance(raw[key], list):
                    rows = raw[key]
                    break
            else:
                rows = list(raw.values())[0] if raw else []
        else:
            raise ValueError('JSON must be an array or object wrapping an array')

        if not rows:
            return [], []
        headers = list(rows[0].keys())
        data = [{h: str(r.get(h, '')) for h in headers} for r in rows]
        return headers, data

    else:  # csv / tsv
        reader = csv.DictReader(io.StringIO(file_content), delimiter=separator)
        headers = reader.fieldnames or []
        headers = [h.strip() for h in headers]
        data = []
        for row in reader:
            data.append({h: str(row.get(h, '') or '').strip() for h in headers})
        return list(headers), data


# ─────────────────────────────────────────────────────────────────────────────
# 2. Select / reorder columns
# ─────────────────────────────────────────────────────────────────────────────

def select_columns(data, headers, selected_cols):
    """
    Returns only the requested columns (in given order).
    """
    valid = [c for c in selected_cols if c in headers]
    new_data = [{c: row.get(c, '') for c in valid} for row in data]
    return new_data, valid, len(data), f"Selected columns: {', '.join(valid)}"


# ─────────────────────────────────────────────────────────────────────────────
# 3. Rename columns
# ─────────────────────────────────────────────────────────────────────────────

def rename_columns(data, headers, rename_map: dict):
    """
    rename_map = {'old_name': 'new_name', ...}
    """
    new_headers = [rename_map.get(h, h) for h in headers]
    new_data = []
    for row in data:
        new_row = {}
        for old, new in zip(headers, new_headers):
            new_row[new] = row.get(old, '')
        new_data.append(new_row)
    changes = [f'"{k}" → "{v}"' for k, v in rename_map.items() if k in headers]
    return new_data, new_headers, len(data), f"Renamed: {', '.join(changes)}"


# ─────────────────────────────────────────────────────────────────────────────
# 4. Scientific notation
# ─────────────────────────────────────────────────────────────────────────────

def handle_scientific_notation(data, headers, col, mode):
    """
    mode: 'expand' | 'to_sci' | 'remove'
    col: column name or '__all__'
    """
    sci_re = _sci_re()
    cols = headers if col == '__all__' else [col]
    new_data = copy_data(data)
    affected = 0

    for row in new_data:
        for c in cols:
            if c not in row:
                continue
            v = row[c].strip()
            if mode == 'expand' and sci_re.match(v):
                try:
                    expanded = f'{float(v):.20f}'.rstrip('0').rstrip('.')
                    row[c] = expanded
                    affected += 1
                except ValueError:
                    pass
            elif mode == 'to_sci':
                try:
                    num = float(v)
                    if not sci_re.match(v):
                        row[c] = f'{num:e}'
                        affected += 1
                except ValueError:
                    pass
            elif mode == 'remove' and sci_re.match(v):
                row['__removed__'] = True
                affected += 1

    if mode == 'remove':
        new_data = [r for r in new_data if not r.pop('__removed__', False)]

    return new_data, headers[:], affected, f"Scientific notation ({mode}) in '{col}': {affected} values"


# ─────────────────────────────────────────────────────────────────────────────
# 5. Convert dates
# ─────────────────────────────────────────────────────────────────────────────

def _parse_date_token(value, fmt):
    """
    Parse a date string using a format template.

    Supported tokens
    ────────────────
    YYYY   4-digit year
    MM     2-digit month (zero-padded)
    M      1- or 2-digit month
    DD     2-digit day (zero-padded)
    D      1- or 2-digit day
    HH     2-digit hour 24 h (zero-padded)
    H      1- or 2-digit hour 24 h
    hh     2-digit hour 12 h (zero-padded)
    h12    1- or 2-digit hour 12 h
    mm     2-digit minute (zero-padded)
    ss     2-digit second (zero-padded)
    .f     optional fractional seconds (e.g. ".0", ".123") — stripped on output
    A      AM/PM marker (case-insensitive)

    Examples
    ────────
    "2024-06-20 10:14:24.0"    →  fmt "YYYY-MM-DD HH:mm:ss.f"
    "10/22/2024 7:52:21 PM"    →  fmt "MM/DD/YYYY h12:mm:ss A"
    "21/09/2023"               →  fmt "DD/MM/YYYY"
    """
    # Order matters: longer tokens before shorter ones to avoid partial replacement.
    TOKEN_MAP = [
        ('YYYY', r'(?P<Y>\d{4})'),
        ('MM',   r'(?P<M>\d{2})'),
        ('M',    r'(?P<M>\d{1,2})'),
        ('DD',   r'(?P<D>\d{2})'),
        ('D',    r'(?P<D>\d{1,2})'),
        ('HH',   r'(?P<h>\d{2})'),
        ('H',    r'(?P<h>\d{1,2})'),
        ('hh',   r'(?P<h12>\d{2})'),
        ('h12',  r'(?P<h12>\d{1,2})'),
        ('mm',   r'(?P<mi>\d{2})'),
        ('ss',   r'(?P<s>\d{2})'),
        ('.f',   r'(?:\.\d+)?'),          # optional fractional seconds, non-capturing
        ('A',    r'(?P<ampm>[AaPp][Mm])'),
    ]

    # Build pattern: replace tokens with placeholders first, escape the remaining
    # literal separators, then restore the regex fragments.
    placeholders = {}
    pattern = fmt
    for i, (token, regex) in enumerate(TOKEN_MAP):
        ph = f'\x00{i}\x00'
        if token in pattern:
            placeholders[ph] = regex
            pattern = pattern.replace(token, ph)
    pattern = re.escape(pattern)
    for ph, regex in placeholders.items():
        pattern = pattern.replace(re.escape(ph), regex)

    m = re.fullmatch(pattern, value.strip())
    if not m:
        return None

    g = m.groupdict()

    # Resolve 12-hour clock → 24-hour
    hour = g.get('h') or g.get('h12') or '0'
    ampm = (g.get('ampm') or '').upper()
    if ampm:
        h = int(hour)
        if ampm == 'AM':
            h = 0 if h == 12 else h
        else:  # PM
            h = 12 if h == 12 else h + 12
        hour = str(h)

    return {
        'Y':  g.get('Y',  '1970'),
        'M':  (g.get('M')  or '1').zfill(2),
        'D':  (g.get('D')  or '1').zfill(2),
        'h':  hour.zfill(2),
        'mi': (g.get('mi') or '0').zfill(2),
        's':  (g.get('s')  or '0').zfill(2),
    }


def _format_date(parts, fmt):
    # Replace longer tokens first to avoid partial substitution
    return (fmt
            .replace('YYYY', parts['Y'])
            .replace('MM',   parts['M'])
            .replace('DD',   parts['D'])
            .replace('HH',   parts['h'])
            .replace('mm',   parts['mi'])
            .replace('ss',   parts['s']))


def convert_dates(data, headers, col, from_fmt, to_fmt):
    new_data = copy_data(data)
    affected = 0
    for row in new_data:
        if col not in row or is_na(row[col]):
            continue
        parts = _parse_date_token(row[col], from_fmt)
        if parts:
            row[col] = _format_date(parts, to_fmt)
            affected += 1
    return new_data, headers[:], affected, f"Dates in '{col}': {from_fmt} → {to_fmt} ({affected} rows)"


# ─────────────────────────────────────────────────────────────────────────────
# 6. Remove special characters (regex)
# ─────────────────────────────────────────────────────────────────────────────

def remove_special_characters(data, headers, col, remove_pattern):
    """
    remove_pattern: regex string of characters to REMOVE.
    Example: r'[^a-zA-Z0-9\s@._-]'
    """
    try:
        re_obj = re.compile(remove_pattern)
    except re.error as e:
        raise ValueError(f'Invalid regex: {e}')

    cols = headers if col == '__all__' else [col]
    new_data = copy_data(data)
    affected = 0
    for row in new_data:
        for c in cols:
            if c in row and row[c]:
                cleaned = re_obj.sub('', row[c])
                if cleaned != row[c]:
                    row[c] = cleaned
                    affected += 1
    return new_data, headers[:], affected, f"Stripped /{remove_pattern}/ from '{col}': {affected} cells"


# ─────────────────────────────────────────────────────────────────────────────
# 7. Combine columns
# ─────────────────────────────────────────────────────────────────────────────

def combine_columns(data, headers, source_cols, separator, new_name, keep_originals=True):
    valid = [c for c in source_cols if c in headers]
    if len(valid) < 2:
        raise ValueError('Need at least 2 valid column names to combine')

    new_data = copy_data(data)
    for row in new_data:
        row[new_name] = separator.join(str(row.get(c, '')) for c in valid)

    new_headers = headers[:]
    new_headers.append(new_name)

    if not keep_originals:
        for c in valid:
            new_headers.remove(c)
        new_data = [{k: v for k, v in row.items() if k in new_headers} for row in new_data]

    desc = f"Combined [{', '.join(valid)}] → '{new_name}' (sep='{separator}')"
    return new_data, new_headers, len(data), desc


# ─────────────────────────────────────────────────────────────────────────────
# 8. Change case
# ─────────────────────────────────────────────────────────────────────────────

def _apply_case(value, case_type):
    if case_type == 'upper':
        return value.upper()
    if case_type == 'lower':
        return value.lower()
    if case_type == 'title':
        return value.title()
    if case_type == 'sentence':
        return value.capitalize()
    if case_type == 'camel':
        words = value.split()
        return words[0].lower() + ''.join(w.title() for w in words[1:]) if words else value
    if case_type == 'snake':
        return re.sub(r'\s+', '_', value.lower())
    return value


def change_case(data, headers, col, case_type):
    cols = headers if col == '__all__' else [col]
    new_data = copy_data(data)
    affected = 0
    for row in new_data:
        for c in cols:
            if c in row and row[c] and not is_na(row[c]):
                new_val = _apply_case(row[c], case_type)
                if new_val != row[c]:
                    row[c] = new_val
                    affected += 1
    return new_data, headers[:], affected, f"Case ({case_type}) applied to '{col}': {affected} cells"


# ─────────────────────────────────────────────────────────────────────────────
# 9. Replace NAs
# ─────────────────────────────────────────────────────────────────────────────

def replace_nas(data, headers, col, fill_value):
    cols = headers if col == '__all__' else [col]
    new_data = copy_data(data)
    affected = 0
    for row in new_data:
        for c in cols:
            if c in row and is_na(row.get(c)):
                row[c] = fill_value
                affected += 1
    label = f'"{fill_value}"' if fill_value else 'empty string'
    return new_data, headers[:], affected, f"Replaced NAs with {label} in '{col}': {affected} cells"


# ─────────────────────────────────────────────────────────────────────────────
# 10. Replace / add / remove values by condition
# ─────────────────────────────────────────────────────────────────────────────

def replace_by_condition(data, headers, col, mode, find_value, replace_value):
    """
    mode: 'exact' | 'contains' | 'regex' | 'gt' | 'lt' | 'empty'
    """
    cols = headers if col == '__all__' else [col]
    new_data = copy_data(data)
    affected = 0
    re_obj = None
    if mode == 'regex':
        try:
            re_obj = re.compile(find_value)
        except re.error as e:
            raise ValueError(f'Invalid regex: {e}')

    for row in new_data:
        for c in cols:
            v = row.get(c, '')
            matched = False
            if mode == 'exact':
                matched = v == find_value
            elif mode == 'contains':
                matched = find_value in v
            elif mode == 'regex' and re_obj:
                matched = bool(re_obj.search(v))
            elif mode == 'gt':
                try:
                    matched = float(v) > float(find_value)
                except (ValueError, TypeError):
                    pass
            elif mode == 'lt':
                try:
                    matched = float(v) < float(find_value)
                except (ValueError, TypeError):
                    pass
            elif mode == 'empty':
                matched = is_na(v)

            if matched:
                if mode == 'regex' and re_obj:
                    row[c] = re_obj.sub(replace_value, v)
                else:
                    row[c] = replace_value
                affected += 1

    return new_data, headers[:], affected, \
        f"Replace in '{col}' [{mode}] '{find_value}' → '{replace_value}': {affected} cells"


# ─────────────────────────────────────────────────────────────────────────────
# 11. Shift / move values between columns
# ─────────────────────────────────────────────────────────────────────────────

def shift_values(data, headers, from_col, to_col, condition, condition_value, remove_from_source=True):
    """
    Moves (or copies) values from from_col to to_col when condition matches.
    condition: 'len_gt' | 'len_lt' | 'regex' | 'contains'
    """
    new_data = copy_data(data)
    new_headers = headers[:]

    if to_col not in new_headers:
        new_headers.append(to_col)
        for row in new_data:
            row.setdefault(to_col, '')

    re_obj = None
    if condition == 'regex':
        try:
            re_obj = re.compile(condition_value)
        except re.error as e:
            raise ValueError(f'Invalid regex: {e}')

    affected = 0
    for row in new_data:
        v = row.get(from_col, '')
        matched = False
        if condition == 'len_gt':
            try:
                matched = len(v) > int(condition_value)
            except (ValueError, TypeError):
                pass
        elif condition == 'len_lt':
            try:
                matched = len(v) < int(condition_value)
            except (ValueError, TypeError):
                pass
        elif condition == 'regex' and re_obj:
            matched = bool(re_obj.search(v))
        elif condition == 'contains':
            matched = condition_value in v

        if matched:
            row[to_col] = v
            if remove_from_source:
                row[from_col] = ''
            affected += 1

    desc = f"Shifted '{from_col}' → '{to_col}' where {condition}='{condition_value}': {affected} rows"
    return new_data, new_headers, affected, desc


# ─────────────────────────────────────────────────────────────────────────────
# 12. Default values for empty cells
# ─────────────────────────────────────────────────────────────────────────────

def fill_defaults(data, headers, col, default_value, only_empty=True):
    new_data = copy_data(data)
    affected = 0
    for row in new_data:
        if col not in row:
            continue
        if only_empty and not is_na(row[col]):
            continue
        row[col] = default_value
        affected += 1
    return new_data, headers[:], affected, \
        f"Default '{default_value}' set in '{col}': {affected} cells"


# ─────────────────────────────────────────────────────────────────────────────
# 13. Add new column
# ─────────────────────────────────────────────────────────────────────────────

def add_column(data, headers, col_name, default_value='', position='end'):
    if col_name in headers:
        raise ValueError(f'Column "{col_name}" already exists')
    new_headers = headers[:]
    if position == 'start':
        new_headers.insert(0, col_name)
    else:
        new_headers.append(col_name)
    new_data = copy_data(data)
    for row in new_data:
        row[col_name] = default_value
    return new_data, new_headers, len(data), \
        f"Added column '{col_name}' (default='{default_value}', position={position})"


# ─────────────────────────────────────────────────────────────────────────────
# 14. Trim whitespace
# ─────────────────────────────────────────────────────────────────────────────

def trim_whitespace(data, headers, col):
    cols = headers if col == '__all__' else [col]
    new_data = copy_data(data)
    affected = 0
    for row in new_data:
        for c in cols:
            if c in row and isinstance(row[c], str):
                stripped = row[c].strip()
                if stripped != row[c]:
                    row[c] = stripped
                    affected += 1
    return new_data, headers[:], affected, f"Trimmed whitespace in '{col}': {affected} cells"


# ─────────────────────────────────────────────────────────────────────────────
# 15. Remove duplicate rows
# ─────────────────────────────────────────────────────────────────────────────

def remove_duplicates(data, headers, keep='first'):
    seen = {}
    result = []
    for i, row in enumerate(data):
        key = tuple(str(row.get(h, '')).lower() for h in headers)
        if key not in seen:
            seen[key] = i
            result.append(row)
        elif keep == 'last':
            # Replace the earlier occurrence
            idx = seen[key]
            result[idx] = row
    removed = len(data) - len(result)
    return result, headers[:], removed, f"Removed {removed} duplicate rows (kept {keep})"


# ─────────────────────────────────────────────────────────────────────────────
# 16. Export
# ─────────────────────────────────────────────────────────────────────────────

def export_data(data, headers, fmt='csv', separator=','):
    """
    Returns (content: str, content_type: str, extension: str)
    """
    if fmt == 'json':
        rows = [{h: row.get(h, '') for h in headers} for row in data]
        return json.dumps(rows, indent=2, ensure_ascii=False), 'application/json', 'json'

    sep = separator if fmt != 'tsv' else '\t'
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=headers, delimiter=sep,
                            extrasaction='ignore', lineterminator='\n')
    writer.writeheader()
    writer.writerows(data)
    ext = 'tsv' if fmt == 'tsv' else 'csv'
    return output.getvalue(), 'text/plain', ext