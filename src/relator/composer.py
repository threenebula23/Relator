"""Декларативный композитор JSON-items и переваривание (digest) источников.

Модуль без внешних зависимостей: только встроенные средства Python.
Никаких ``eval``/``exec`` — только whitelist из 10 операций ``mix`` и жёсткие лимиты.
"""
from __future__ import annotations

import copy
import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .errors import TemplateError
from .resolver import resolve_context_path

MAX_ITEMS = 20
MAX_RULES = 40
MAX_RESULT_LINES = 2000
MAX_JSON_ITEM_BYTES = 1024 * 1024

ALLOWED_KINDS = ("ml_training", "benchmark", "test_report", "api_schema", "architecture", "custom")
RESERVED_KEYS = frozenset({"_items_meta", "_digested", "_relator_sources"})

_ALIAS_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_INVALID_ALIAS_RE = re.compile(r"[^A-Za-z0-9_]+")
_NUMERIC_STRING_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")
_LOWER_IS_BETTER_WORDS = ("loss", "error", "latency", "wer", "cer", "mae", "mse", "rmse", "perplexity", "failed")
_MISSING = object()


class MissingSourceError(TemplateError):
    """Источник (поле/путь) не найден; для optional-правил превращается в пустой результат."""


# ---------------------------------------------------------------------------
# Лимиты, alias, числовые/строковые помощники
# ---------------------------------------------------------------------------


def normalize_alias(raw: Any) -> str:
    """Нормализовать alias item в безопасный идентификатор ``[A-Za-z_][A-Za-z0-9_]*``.

    Зарезервированные имена (``_items_meta``, ``_digested``, ``_relator_sources`` и любые
    имена с ведущим ``_``) запрещены и поднимают ``TemplateError``.
    """
    if raw is None or not isinstance(raw, str):
        if raw is None:
            raise TemplateError("alias is required")
        raw = str(raw)
    text = raw.strip()
    if not text:
        raise TemplateError("alias cannot be empty")
    if text in RESERVED_KEYS or text.startswith("_"):
        raise TemplateError(f"alias '{raw}' is reserved")
    cleaned = _INVALID_ALIAS_RE.sub("_", text)
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    if not cleaned:
        raise TemplateError(f"alias '{raw}' has no valid identifier characters")
    if cleaned[0].isdigit():
        cleaned = f"item_{cleaned}"
    if cleaned in RESERVED_KEYS or cleaned.startswith("_"):
        raise TemplateError(f"alias '{raw}' is reserved")
    return cleaned


def _finite_number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text or not _NUMERIC_STRING_RE.match(text):
            return None
        try:
            number = float(text)
        except ValueError:
            return None
    else:
        return None
    if not math.isfinite(number):
        return None
    return number


def _round_num(value: float, digits: int = 6) -> float:
    rounded = round(float(value), digits)
    if rounded == 0:
        return 0.0
    return rounded


def _cell_value(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    except (TypeError, ValueError):
        return str(value)


def _one_line(value: Any, limit: int = 300) -> str:
    text = " ".join(str(value if value is not None else "").split())
    if len(text) > limit:
        return text[: limit - 1].rstrip() + "…"
    return text


def _json_line_count(result: Any) -> int:
    try:
        text = json.dumps(result, ensure_ascii=False, indent=2, default=str)
    except (TypeError, ValueError):
        text = repr(result)
    return text.count("\n") + 1


def json_item_size(data: Any) -> int:
    """Размер JSON-item в байтах UTF-8 (компактная сериализация)."""
    try:
        text = json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str)
    except (TypeError, ValueError):
        text = str(data)
    return len(text.encode("utf-8"))


def _check_json_item_size(data: Any, alias: str, index: int) -> None:
    size = json_item_size(data)
    if size > MAX_JSON_ITEM_BYTES:
        raise TemplateError(f"items[{index}] ('{alias}') is too large: {size} bytes > {MAX_JSON_ITEM_BYTES} (1 MiB)")


def _check_result_lines(result: Any, as_name: str) -> None:
    lines = _json_line_count(result)
    if lines > MAX_RESULT_LINES:
        raise TemplateError(f"mix result '{as_name}' is too large: {lines} lines > {MAX_RESULT_LINES}")


# ---------------------------------------------------------------------------
# Разрешение путей/источников
# ---------------------------------------------------------------------------


def _lookup(context: Mapping[str, Any], path: str) -> Any:
    parts = [p for p in str(path).split(".") if p != ""]
    if not parts:
        raise MissingSourceError("empty source path")
    try:
        value, _modes = resolve_context_path(parts, context, set())
    except TemplateError as exc:
        raise MissingSourceError(str(exc)) from exc
    return value


def _resolve_source(spec: Any, context: Mapping[str, Any]) -> Any:
    """``source``/``left``/``right``: dotted path, список альтернативных путей или литерал."""
    if isinstance(spec, str):
        return _lookup(context, spec)
    if isinstance(spec, list) and spec and all(isinstance(item, str) for item in spec):
        last_error: Exception | None = None
        for candidate in spec:
            try:
                return _lookup(context, candidate)
            except MissingSourceError as exc:
                last_error = exc
        raise MissingSourceError(str(last_error) if last_error else "source not found")
    if spec is None:
        raise MissingSourceError("source is not specified")
    return copy.deepcopy(spec)


def _as_mapping(value: Any, op: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise TemplateError(f"{op}: expected an object, got {type(value).__name__}")
    return value


def _as_sequence(value: Any, op: str) -> list[Any]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise TemplateError(f"{op}: expected a list, got {type(value).__name__}")
    return list(value)


def _as_rows(value: Any, op: str) -> list[dict[str, Any]]:
    rows = _as_sequence(value, op)
    out: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, Mapping):
            raise TemplateError(f"{op}: list items must be objects, got {type(row).__name__}")
        out.append(dict(row))
    return out


def _row_lookup(row: Any, parts: Sequence[str]) -> Any:
    current = row
    for part in parts:
        if isinstance(current, Mapping):
            if part not in current:
                return _MISSING
            current = current[part]
        elif isinstance(current, (list, tuple)) and part.isdigit():
            index = int(part)
            if index >= len(current):
                return _MISSING
            current = current[index]
        else:
            return _MISSING
    return current


def _row_get(row: Any, field: str, default: Any = _MISSING) -> Any:
    value = _row_lookup(row, [p for p in str(field).split(".") if p != ""])
    if value is _MISSING:
        return default
    return value


def _values_equal(left: Any, right: Any) -> bool:
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left == right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return float(left) == float(right)
    if isinstance(left, Mapping) and isinstance(right, Mapping):
        try:
            return json.dumps(left, sort_keys=True, default=str) == json.dumps(right, sort_keys=True, default=str)
        except (TypeError, ValueError):
            return left == right
    if isinstance(left, (list, tuple)) and isinstance(right, (list, tuple)):
        return len(left) == len(right) and all(_values_equal(a, b) for a, b in zip(left, right))
    if type(left) is not type(right):
        if isinstance(left, (int, float)) and isinstance(right, str):
            ln = _finite_number(left)
            rn = _finite_number(right)
            return ln is not None and rn is not None and ln == rn
        if isinstance(right, (int, float)) and isinstance(left, str):
            ln = _finite_number(left)
            rn = _finite_number(right)
            return ln is not None and rn is not None and ln == rn
        return False
    return bool(left == right)


# ---------------------------------------------------------------------------
# Операции mix
# ---------------------------------------------------------------------------


def _flatten_mapping(mapping: Mapping[str, Any], prefix: str = "", *, flatten: bool = True) -> list[tuple[str, Any]]:
    out: list[tuple[str, Any]] = []
    for key, value in mapping.items():
        name = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, Mapping) and flatten and value:
            out.extend(_flatten_mapping(value, name, flatten=True))
        else:
            out.append((name, value))
    return out


def _dict_to_table_rows(mapping: Mapping[str, Any], key_col: str, val_col: str, flatten: bool = True) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for name, value in _flatten_mapping(mapping, flatten=flatten):
        rows.append({key_col: name, val_col: _cell_value(value)})
    return rows


def _op_dict_to_table(rule: Mapping[str, Any], context: Mapping[str, Any], as_name: str) -> Any:
    source = _as_mapping(_resolve_source(rule.get("source"), context), "dict_to_table")
    key_col = str(rule.get("key_col") or "Параметр")
    val_col = str(rule.get("val_col") or "Значение")
    flatten = rule.get("flatten", True)
    if isinstance(flatten, str):
        flatten = flatten.strip().lower() not in ("false", "0", "no", "off")
    return _dict_to_table_rows(source, key_col, val_col, bool(flatten))


def _coerce_metrics(value: Any) -> Mapping[str, Any]:
    if isinstance(value, Mapping):
        if "metrics" in value and isinstance(value.get("metrics"), Mapping):
            return value["metrics"]
        return value
    if isinstance(value, (list, tuple)):
        result: dict[str, Any] = {}
        for entry in value:
            if isinstance(entry, Mapping):
                name = entry.get("name") or entry.get("metric") or entry.get("label") or entry.get("key")
                if name is not None:
                    result[str(name)] = entry.get("value", entry.get("val"))
        if result:
            return result
    raise TemplateError("expected a metrics object (or an item with a 'metrics' object)")


def _metric_is_lower_better(name: str, explicit_list: set[str], explicit_map: Mapping[str, Any]) -> bool:
    low = name.lower()
    if name in explicit_map:
        return bool(explicit_map[name])
    if low in explicit_map:
        return bool(explicit_map[low])
    if low in explicit_list or name in explicit_list:
        return True
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name).lower()
    tokens = [t for t in re.split(r"[^a-z0-9]+", spaced) if t]
    for token in tokens:
        for word in _LOWER_IS_BETTER_WORDS:
            if token == word or token.startswith(word):
                return True
    return False


def _op_diff_metrics(rule: Mapping[str, Any], context: Mapping[str, Any], as_name: str) -> Any:
    left = _coerce_metrics(_resolve_source(rule.get("left"), context))
    right = _coerce_metrics(_resolve_source(rule.get("right"), context))
    left_label = str(rule.get("left_label") or "Baseline")
    right_label = str(rule.get("right_label") or "Current")
    raw_lower = rule.get("lower_is_better")
    explicit_list: set[str] = set()
    explicit_map: dict[str, Any] = {}
    if isinstance(raw_lower, Mapping):
        explicit_map = {str(k): v for k, v in raw_lower.items()}
    elif isinstance(raw_lower, str):
        explicit_list = {raw_lower}
    elif isinstance(raw_lower, (list, tuple, set)):
        explicit_list = {str(x) for x in raw_lower}

    names: list[str] = []
    for key in list(left.keys()) + list(right.keys()):
        name = str(key)
        if name not in names:
            names.append(name)
    rows: list[dict[str, Any]] = []
    for name in names:
        in_left = name in left
        in_right = name in right
        lraw = left.get(name) if in_left else None
        rraw = right.get(name) if in_right else None
        if in_left and lraw is not None and _finite_number(lraw) is None:
            continue
        if in_right and rraw is not None and _finite_number(rraw) is None:
            continue
        lnum = _finite_number(lraw) if in_left else None
        rnum = _finite_number(rraw) if in_right else None
        if lnum is None and rnum is None:
            continue
        row: dict[str, Any] = {"Метрика": name}
        row[left_label] = lnum if lnum is not None else "—"
        row[right_label] = rnum if rnum is not None else "—"
        if lnum is not None and rnum is not None:
            delta = _round_num(rnum - lnum)
            row["Δ"] = delta
            if lnum != 0:
                row["Δ%"] = _round_num((rnum - lnum) / abs(lnum) * 100.0, 2)
            else:
                row["Δ%"] = "—"
            if delta == 0:
                row["Итог"] = "без изменений"
            else:
                lower_better = _metric_is_lower_better(name, explicit_list, explicit_map)
                improved = delta < 0 if lower_better else delta > 0
                row["Итог"] = "лучше" if improved else "хуже"
        else:
            row["Δ"] = "—"
            row["Δ%"] = "—"
            row["Итог"] = "—"
        rows.append(row)
    return rows


def _fmt_signed(value: float) -> str:
    if value == 0:
        return "0"
    return format(value, "+.6g")


def _op_diff_dicts(rule: Mapping[str, Any], context: Mapping[str, Any], as_name: str) -> Any:
    left = _as_mapping(_resolve_source(rule.get("left"), context), "diff_dicts")
    right = _as_mapping(_resolve_source(rule.get("right"), context), "diff_dicts")
    left_flat = dict(_flatten_mapping(left, flatten=True))
    right_flat = dict(_flatten_mapping(right, flatten=True))
    left_label = str(rule.get("left_label") or "Baseline")
    right_label = str(rule.get("right_label") or "Current")
    only_changed = rule.get("only_changed", True)
    if isinstance(only_changed, str):
        only_changed = only_changed.strip().lower() not in ("false", "0", "no", "off")
    keys: list[str] = []
    for key in list(left_flat.keys()) + list(right_flat.keys()):
        if key not in keys:
            keys.append(key)
    rows: list[dict[str, Any]] = []
    for key in keys:
        in_left = key in left_flat
        in_right = key in right_flat
        lv = left_flat.get(key)
        rv = right_flat.get(key)
        changed = (not in_left) or (not in_right) or not _values_equal(lv, rv)
        if only_changed and not changed:
            continue
        row: dict[str, Any] = {
            "Параметр": key,
            left_label: _cell_value(lv) if in_left else "—",
            right_label: _cell_value(rv) if in_right else "—",
        }
        if not in_left:
            row["Изменение"] = "добавлено"
        elif not in_right:
            row["Изменение"] = "удалено"
        elif not changed:
            row["Изменение"] = "без изменений"
        else:
            ln = _finite_number(lv)
            rn = _finite_number(rv)
            if ln is not None and rn is not None:
                row["Изменение"] = _fmt_signed(_round_num(rn - ln))
            else:
                row["Изменение"] = "изменено"
        rows.append(row)
    return rows


def _mapping_column(source_value: Mapping[str, Any], parts: list[str]) -> Any:
    """Достать колонку из объекта: ``metrics.accuracy`` (список) или ``epochs.loss`` (поле из списка строк)."""
    def fetch(current: Any, remaining: list[str]) -> Any:
        if not remaining:
            return current
        if isinstance(current, Mapping):
            part = remaining[0]
            if part not in current:
                raise KeyError(part)
            return fetch(current[part], remaining[1:])
        if isinstance(current, (list, tuple)):
            out: list[Any] = []
            for element in current:
                if not isinstance(element, Mapping):
                    raise KeyError(remaining[0])
                value = _row_lookup(element, remaining)
                out.append(None if value is _MISSING else value)
            return out
        raise KeyError(remaining[0])

    try:
        return fetch(source_value, parts)
    except KeyError as exc:
        raise _MISSING from exc  # type: ignore[misc]


def _column_values(source_value: Any, path: str, context: Mapping[str, Any], *, role: str = "y") -> list[Any]:
    parts = [p for p in str(path).split(".") if p != ""]
    if not parts:
        raise TemplateError(f"series_chart: empty {role} path")
    if isinstance(source_value, Mapping):
        value = _mapping_column(source_value, parts)
        if value is not _MISSING:
            if isinstance(value, (list, tuple)):
                return list(value)
            raise TemplateError(f"series_chart: '{path}' is not a list column")
        try:
            root_value, _modes = resolve_context_path(parts, context, set())
        except TemplateError:
            root_value = _MISSING
        if isinstance(root_value, (list, tuple)):
            return list(root_value)
        raise TemplateError(f"series_chart: column '{path}' not found")
    if isinstance(source_value, (list, tuple)):
        rows = list(source_value)
        per_row: list[Any] = []
        found_any = False
        all_mappings = True
        for row in rows:
            if not isinstance(row, Mapping):
                all_mappings = False
                break
            value = _row_lookup(row, parts)
            if value is _MISSING:
                per_row.append(None)
            else:
                found_any = True
                per_row.append(value)
        if all_mappings and (found_any or not rows):
            if rows and not found_any:
                raise TemplateError(f"series_chart: column '{path}' not found in rows")
            return per_row
        try:
            root_value, _modes = resolve_context_path(parts, context, set())
        except TemplateError:
            root_value = _MISSING
        if isinstance(root_value, (list, tuple)) and len(root_value) == len(rows):
            return list(root_value)
        raise TemplateError(f"series_chart: column '{path}' not found")
    raise TemplateError(f"series_chart: unsupported source type {type(source_value).__name__}")


def _series_chart_from_rule(rule: Mapping[str, Any], context: Mapping[str, Any], as_name: str) -> dict[str, Any]:
    title = str(rule.get("title") or as_name)
    chart_type = str(rule.get("chart_type") or "line").strip().lower()
    if chart_type not in ("line", "bar"):
        chart_type = "line"
    chart: dict[str, Any] = {"kind": "xychart", "title": title}
    if rule.get("y_label") is not None:
        chart["y_label"] = str(rule.get("y_label"))
    for opt in ("y_min", "y_max"):
        if rule.get(opt) is not None:
            chart[opt] = rule.get(opt)

    labels: list[Any] | None = None
    raw_labels = rule.get("labels")
    if isinstance(raw_labels, (list, tuple)):
        labels = list(raw_labels)

    series_list: list[dict[str, Any]] = []
    explicit_series = rule.get("series")
    if isinstance(explicit_series, (list, tuple)) and explicit_series:
        for idx, entry in enumerate(explicit_series):
            if not isinstance(entry, Mapping):
                raise TemplateError("series_chart: series items must be objects")
            if "values" in entry:
                vals = entry.get("values")
                values = list(vals) if isinstance(vals, (list, tuple)) else [vals]
            else:
                src_spec = entry.get("source", rule.get("source"))
                if src_spec is None:
                    raise TemplateError("series_chart: series item requires values or source")
                src_value = _resolve_source(src_spec, context)
                y_path = entry.get("y") or entry.get("field") or rule.get("y")
                if isinstance(y_path, (list, tuple)):
                    if len(y_path) != 1:
                        raise TemplateError("series_chart: series item expects a single y")
                    y_path = y_path[0]
                if not y_path:
                    raise TemplateError("series_chart: series item requires y")
                values = _column_values(src_value, str(y_path), context)
                if labels is None:
                    x_path = entry.get("x") or rule.get("x")
                    if x_path:
                        labels = [str(v) if v is not None else "" for v in _column_values(src_value, str(x_path), context, role="x")]
            name = str(entry.get("name") or f"series_{idx + 1}")
            entry_type = str(entry.get("type") or chart_type).strip().lower()
            if entry_type not in ("line", "bar"):
                entry_type = chart_type
            series_list.append({"name": name, "type": entry_type, "values": values})
    else:
        source_value = _resolve_source(rule.get("source"), context)
        y_spec = rule.get("y")
        if y_spec is None:
            raise TemplateError("series_chart requires 'y' (field or list of fields)")
        y_fields = [str(y_spec)] if isinstance(y_spec, str) else [str(y) for y in y_spec]
        if not y_fields:
            raise TemplateError("series_chart requires at least one field in 'y'")
        names = rule.get("names")
        x_spec = rule.get("x")
        if labels is None and x_spec:
            x_fields = [str(x_spec)] if isinstance(x_spec, str) else [str(x) for x in x_spec]
            for xf in x_fields:
                raw_x = _column_values(source_value, xf, context, role="x")
                labels = ["" if v is None else v for v in raw_x]
                break
        for idx, yf in enumerate(y_fields):
            values = _column_values(source_value, yf, context)
            if isinstance(names, (list, tuple)) and idx < len(names):
                name = str(names[idx])
            elif isinstance(rule.get("name"), str) and len(y_fields) == 1:
                name = str(rule.get("name"))
            else:
                name = yf.split(".")[-1]
            series_list.append({"name": name, "type": chart_type, "values": values})
    if labels is not None:
        chart["x"] = labels
    chart["series"] = series_list
    return chart


def _op_series_chart(rule: Mapping[str, Any], context: Mapping[str, Any], as_name: str) -> Any:
    return _series_chart_from_rule(rule, context, as_name)


def _confusion_rows(value: Any, labels_hint: Any = None) -> list[dict[str, Any]]:
    labels: list[str] | None = None
    if isinstance(labels_hint, (list, tuple)):
        labels = [str(x) for x in labels_hint]
    if isinstance(labels_hint, Mapping):
        if isinstance(labels_hint.get("labels"), (list, tuple)):
            labels = [str(x) for x in labels_hint["labels"]]
        else:
            labels = [str(k) for k in labels_hint.keys()]
    matrix_value: Any = value
    if isinstance(value, Mapping):
        if "labels" in value and value.get("labels") is not None:
            raw_labels = value.get("labels")
            if isinstance(raw_labels, (list, tuple)):
                labels = [str(x) for x in raw_labels]
            elif isinstance(raw_labels, Mapping):
                labels = [str(k) for k in raw_labels.keys()]
        if "matrix" in value:
            matrix_value = value.get("matrix")
        elif "values" in value:
            matrix_value = value.get("values")
        elif "confusion_matrix" in value:
            matrix_value = value.get("confusion_matrix")
    if matrix_value is None:
        raise TemplateError("confusion_table: matrix data not found")

    grid: list[list[float]] = []
    if isinstance(matrix_value, Mapping):
        rows_map: list[tuple[str, Any]] = [(str(k), v) for k, v in matrix_value.items()]
        if labels is None:
            labels = [k for k, _v in rows_map]
        grid = []
        for _row_label, row_val in rows_map:
            line: list[float] = []
            if isinstance(row_val, Mapping):
                for pred in labels:
                    num = _finite_number(row_val.get(pred, row_val.get(pred, 0)))
                    line.append(num if num is not None else 0.0)
            elif isinstance(row_val, (list, tuple)):
                for j in range(len(labels)):
                    num = _finite_number(row_val[j]) if j < len(row_val) else 0.0
                    line.append(num if num is not None else 0.0)
            else:
                raise TemplateError("confusion_table: unsupported matrix row")
            grid.append(line)
        if len(labels) == 0:
            raise TemplateError("confusion_table: empty labels")
    elif isinstance(matrix_value, (list, tuple)):
        entries = list(matrix_value)
        is_records = bool(entries) and all(isinstance(e, Mapping) for e in entries) and any(
            any(k in e for k in ("actual", "true", "expected", "predicted", "pred", "prediction", "from", "to"))
            for e in entries
        )
        if is_records:
            seen: list[str] = []
            counts: dict[tuple[str, str], float] = {}
            for entry in entries:
                actual = entry.get("actual", entry.get("true", entry.get("expected", entry.get("label", entry.get("from")))))
                predicted = entry.get("predicted", entry.get("pred", entry.get("prediction", entry.get("to"))))
                if actual is None or predicted is None:
                    continue
                count_raw = entry.get("count", entry.get("value", entry.get("n", 1)))
                count = _finite_number(count_raw)
                if count is None:
                    count = 0.0
                a, p = str(actual), str(predicted)
                for lbl in (a, p):
                    if lbl not in seen:
                        seen.append(lbl)
                counts[(a, p)] = counts.get((a, p), 0.0) + count
            labels = labels or seen
            grid = [[counts.get((a, p), 0.0) for p in labels] for a in labels]
        elif entries and all(isinstance(e, (list, tuple)) for e in entries):
            grid = []
            for row_vals in entries:
                line = []
                for cell in row_vals:
                    num = _finite_number(cell)
                    line.append(num if num is not None else 0.0)
                grid.append(line)
            if labels is None:
                labels = [str(i) for i in range(max((len(r) for r in grid), default=0))]
            size = len(labels)
            for line in grid:
                if len(line) < size:
                    line.extend([0.0] * (size - len(line)))
        elif labels is not None and entries and all(isinstance(e, Mapping) for e in entries):
            size = len(labels)
            grid = []
            for entry in entries:
                line = []
                for pred in labels:
                    num = _finite_number(entry.get(pred, 0))
                    line.append(num if num is not None else 0.0)
                grid.append(line)
            if len(grid) < size:
                grid.extend([[0.0] * size for _ in range(size - len(grid))])
        elif labels is not None and all(not isinstance(e, Mapping) for e in entries):
            size = len(labels)
            if len(entries) == size * size:
                flat = []
                for cell in entries:
                    num = _finite_number(cell)
                    flat.append(num if num is not None else 0.0)
                grid = [flat[i * size:(i + 1) * size] for i in range(size)]
            else:
                raise TemplateError("confusion_table: values length does not match labels^2")
        else:
            raise TemplateError("confusion_table: unsupported matrix format")
    else:
        raise TemplateError("confusion_table: matrix must be a list or object")

    if not labels:
        raise TemplateError("confusion_table: could not determine labels")
    size = len(labels)
    if len(grid) < size:
        grid.extend([[0.0] * size for _ in range(size - len(grid))])
    first_col = "Истина \\ Прогноз"
    rows: list[dict[str, Any]] = []
    for i, actual in enumerate(labels):
        row: dict[str, Any] = {first_col: actual}
        for j, predicted in enumerate(labels):
            value = grid[i][j] if i < len(grid) and j < len(grid[i]) else 0.0
            row[predicted] = int(value) if float(value).is_integer() else round(value, 6)
        rows.append(row)
    return rows


def _op_confusion_table(rule: Mapping[str, Any], context: Mapping[str, Any], as_name: str) -> Any:
    source = _resolve_source(rule.get("source"), context)
    labels_hint = rule.get("labels")
    labels_source = rule.get("labels_source")
    if labels_source is not None and labels_hint is None:
        labels_hint = _resolve_source(labels_source, context)
    return _confusion_rows(source, labels_hint)


def _op_merge_lists(rule: Mapping[str, Any], context: Mapping[str, Any], as_name: str) -> Any:
    sources = rule.get("sources")
    if not isinstance(sources, (list, tuple)) or not sources:
        raise TemplateError("merge_lists requires non-empty 'sources' list")
    tag_field = str(rule.get("tag_field") or "_source")
    optional = bool(rule.get("optional"))
    rows: list[dict[str, Any]] = []
    for src_spec in sources:
        try:
            value = _resolve_source(src_spec, context)
        except MissingSourceError:
            if optional:
                continue
            raise
        items = _as_sequence(value, "merge_lists")
        tag = str(src_spec) if isinstance(src_spec, str) else str(src_spec)
        for entry in items:
            if isinstance(entry, Mapping):
                row = copy.deepcopy(dict(entry))
                row[tag_field] = tag
            else:
                row = {tag_field: tag, "value": copy.deepcopy(entry)}
            rows.append(row)
    return rows


def _join_key(value: Any) -> Any:
    if isinstance(value, Mapping):
        try:
            return ("json", json.dumps(value, sort_keys=True, ensure_ascii=False, default=str))
        except (TypeError, ValueError):
            return ("repr", repr(value))
    if isinstance(value, (list, tuple)):
        try:
            return ("json", json.dumps(list(value), sort_keys=True, ensure_ascii=False, default=str))
        except (TypeError, ValueError):
            return ("repr", repr(value))
    return ("val", value)


def _key_list(raw: Any, name: str) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        return [raw]
    if isinstance(raw, (list, tuple)) and all(isinstance(x, str) for x in raw):
        return list(raw)
    raise TemplateError(f"join_lists: '{name}' must be a string or list of strings")


def _op_join_lists(rule: Mapping[str, Any], context: Mapping[str, Any], as_name: str) -> Any:
    left_rows = _as_rows(_resolve_source(rule.get("left"), context), "join_lists")
    right_rows = _as_rows(_resolve_source(rule.get("right"), context), "join_lists")
    on = rule.get("on")
    left_keys = _key_list(rule.get("left_on") if rule.get("left_on") is not None else on, "left_on")
    right_keys = _key_list(rule.get("right_on") if rule.get("right_on") is not None else (rule.get("left_on") if rule.get("left_on") is not None else on), "right_on")
    if not left_keys:
        raise TemplateError("join_lists requires 'on' or 'left_on'")
    if not right_keys:
        right_keys = list(left_keys)
    if len(left_keys) != len(right_keys):
        raise TemplateError("join_lists: left_on and right_on must have the same number of keys")
    how = str(rule.get("how") or "left").strip().lower()
    if how not in ("left", "inner"):
        raise TemplateError(f"join_lists: unsupported how '{how}' (use left|inner)")
    prefix = str(rule.get("right_prefix") or "")

    index: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for rrow in right_rows:
        values = []
        for key in right_keys:
            val = _row_get(rrow, key)
            values.append(_join_key(None if val is _MISSING else val))
        index.setdefault(tuple(values), []).append(rrow)

    out: list[dict[str, Any]] = []
    for lrow in left_rows:
        lvals = []
        for key in left_keys:
            val = _row_get(lrow, key)
            lvals.append(_join_key(None if val is _MISSING else val))
        matches = index.get(tuple(lvals))
        if not matches:
            if how == "left":
                out.append(copy.deepcopy(lrow))
            continue
        for rrow in matches:
            merged = copy.deepcopy(lrow)
            for ck, cv in rrow.items():
                if ck in right_keys:
                    if prefix:
                        merged[prefix + ck] = copy.deepcopy(cv)
                    elif ck not in merged:
                        merged[ck] = copy.deepcopy(cv)
                    continue
                out_key = prefix + ck if prefix else ck
                merged[out_key] = copy.deepcopy(cv)
            out.append(merged)
    return out


def _deep_merge(base: Mapping[str, Any], override: Mapping[str, Any], strategy: str) -> dict[str, Any]:
    result: dict[str, Any] = copy.deepcopy(dict(base))
    for key, value in override.items():
        if key in result and isinstance(result[key], Mapping) and isinstance(value, Mapping):
            result[key] = _deep_merge(result[key], value, strategy)
        elif key in result:
            if strategy == "override":
                result[key] = copy.deepcopy(value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def _op_merge_objects(rule: Mapping[str, Any], context: Mapping[str, Any], as_name: str) -> Any:
    sources = rule.get("sources")
    if not isinstance(sources, (list, tuple)) or not sources:
        raise TemplateError("merge_objects requires non-empty 'sources' list")
    strategy = str(rule.get("strategy") or "override").strip().lower()
    if strategy not in ("override", "keep"):
        raise TemplateError(f"merge_objects: unsupported strategy '{strategy}' (use override|keep)")
    result: dict[str, Any] = {}
    optional = bool(rule.get("optional"))
    for src_spec in sources:
        try:
            value = _resolve_source(src_spec, context)
        except MissingSourceError:
            if optional:
                continue
            raise
        mapping = _as_mapping(value, "merge_objects")
        result = _deep_merge(result, mapping, strategy)
    return result


def _op_query_list(rule: Mapping[str, Any], context: Mapping[str, Any], as_name: str) -> Any:
    rows = _as_sequence(_resolve_source(rule.get("source"), context), "query_list")
    where = rule.get("where")
    if where is None:
        conditions: list[Any] = []
    elif isinstance(where, Mapping):
        conditions = [where]
    elif isinstance(where, (list, tuple)):
        conditions = list(where)
    else:
        raise TemplateError("query_list: 'where' must be an object or list of objects")
    allowed_ops = {"eq", "neq", "gt", "gte", "lt", "lte", "contains"}
    parsed_conditions: list[tuple[str, str, Any]] = []
    for cond in conditions:
        if not isinstance(cond, Mapping):
            raise TemplateError("query_list: where conditions must be objects")
        field = cond.get("field")
        if not isinstance(field, str) or not field:
            raise TemplateError("query_list: where condition requires string 'field'")
        op = str(cond.get("op") or "eq").strip().lower()
        if op not in allowed_ops:
            raise TemplateError(f"query_list: unsupported operator '{op}'")
        parsed_conditions.append((field, op, cond.get("value")))

    def match(row: Any) -> bool:
        for field, op, target in parsed_conditions:
            actual = _row_get(row, field)
            if actual is _MISSING:
                return False
            if op == "eq":
                if not _values_equal(actual, target):
                    return False
            elif op == "neq":
                if _values_equal(actual, target):
                    return False
            elif op in ("gt", "gte", "lt", "lte"):
                an = _finite_number(actual)
                tn = _finite_number(target)
                if an is not None and tn is not None:
                    a_val: Any = an
                    t_val: Any = tn
                elif isinstance(actual, str) and isinstance(target, str):
                    a_val, t_val = actual, target
                else:
                    return False
                if op == "gt" and not a_val > t_val:
                    return False
                if op == "gte" and not a_val >= t_val:
                    return False
                if op == "lt" and not a_val < t_val:
                    return False
                if op == "lte" and not a_val <= t_val:
                    return False
            elif op == "contains":
                if isinstance(actual, str):
                    if str(target) not in actual:
                        return False
                elif isinstance(actual, Mapping):
                    if target not in actual and target not in actual.values():
                        return False
                elif isinstance(actual, (list, tuple, set)):
                    if isinstance(target, (list, tuple, set)):
                        if not all(item in actual for item in target):
                            return False
                    elif target not in actual:
                        return False
                else:
                    return False
        return True

    selected = [row for row in rows if match(row)]

    sort_by = rule.get("sort_by")
    if sort_by:
        sort_fields = [sort_by] if isinstance(sort_by, str) else [str(x) for x in sort_by]

        def sort_key(row: Any) -> tuple[Any, ...]:
            keys = []
            for field in sort_fields:
                value = _row_get(row, field, None)
                if value is None:
                    keys.append((3, ""))
                elif isinstance(value, bool):
                    keys.append((2, float(value)))
                elif isinstance(value, (int, float)):
                    keys.append((0, float(value)))
                elif isinstance(value, str):
                    keys.append((1, value))
                else:
                    keys.append((4, str(value)))
            return tuple(keys)

        selected.sort(key=sort_key, reverse=bool(rule.get("desc")))

    limit = rule.get("limit")
    if limit is not None:
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
            raise TemplateError("query_list: 'limit' must be a non-negative integer")
        selected = selected[:limit]

    pick = rule.get("pick")
    if pick is not None:
        pick_fields = [pick] if isinstance(pick, str) else _key_list(pick, "pick")
        picked: list[dict[str, Any]] = []
        for row in selected:
            if not isinstance(row, Mapping):
                raise TemplateError("query_list: 'pick' requires object rows")
            new_row: dict[str, Any] = {}
            for field in pick_fields:
                parts = [p for p in str(field).split(".") if p != ""]
                value = _row_lookup(row, parts)
                key_name = parts[-1] if parts else str(field)
                new_row[key_name] = None if value is _MISSING else copy.deepcopy(value)
            picked.append(new_row)
        return picked
    return [copy.deepcopy(row) for row in selected]


def _op_aggregate(rule: Mapping[str, Any], context: Mapping[str, Any], as_name: str) -> Any:
    rows = _as_sequence(_resolve_source(rule.get("source"), context), "aggregate")
    group_by = rule.get("group_by")
    if group_by is None:
        group_fields: list[str] = []
    elif isinstance(group_by, str):
        group_fields = [group_by]
    else:
        group_fields = [str(g) for g in group_by]
    metrics = rule.get("metrics")
    if metrics is None:
        metrics = [{"fn": "count", "as": "count"}]
    if not isinstance(metrics, (list, tuple)) or not metrics:
        raise TemplateError("aggregate: 'metrics' must be a non-empty list")
    parsed_metrics: list[tuple[str, str | None, str]] = []
    for metric in metrics:
        if not isinstance(metric, Mapping):
            raise TemplateError("aggregate: metric must be an object")
        fn = str(metric.get("fn") or "").strip().lower()
        if fn not in ("count", "sum", "avg", "min", "max"):
            raise TemplateError(f"aggregate: unsupported fn '{fn}'")
        field = metric.get("field")
        if field is not None and not isinstance(field, str):
            field = str(field)
        if fn != "count" and not field:
            raise TemplateError(f"aggregate: fn '{fn}' requires 'field'")
        alias = metric.get("as") or (f"{fn}_{field}" if field else fn)
        parsed_metrics.append((fn, field, str(alias)))

    groups: dict[tuple[Any, ...], list[Any]] = {}
    if group_fields:
        for row in rows:
            key = tuple(_row_get(row, field, None) for field in group_fields)
            hash_key = tuple(_join_key(v) for v in key)
            groups.setdefault(hash_key, [])
            # сохраняем исходные значения ключа для вывода
            if "_keys" not in groups:
                groups["_keys"] = {}  # type: ignore[assignment]
            groups["_keys"][hash_key] = key  # type: ignore[index]
            groups[hash_key].append(row)  # type: ignore[arg-type]
    else:
        groups[()] = rows

    out_rows: list[dict[str, Any]] = []
    for hash_key, group_rows in groups.items():
        if hash_key == "_keys":
            continue
        row_out: dict[str, Any] = {}
        if group_fields:
            key_values = groups["_keys"][hash_key]  # type: ignore[index]
            for field, value in zip(group_fields, key_values):
                row_out[field] = value
        for fn, field, alias in parsed_metrics:
            if fn == "count":
                if field:
                    count = 0
                    for row in group_rows:  # type: ignore[union-attr]
                        value = _row_get(row, field)
                        if value is not _MISSING and value is not None:
                            count += 1
                    row_out[alias] = count
                else:
                    row_out[alias] = len(group_rows)  # type: ignore[arg-type]
                continue
            values: list[float] = []
            for row in group_rows:  # type: ignore[union-attr]
                raw_value = _row_get(row, field or "")
                number = _finite_number(raw_value)
                if number is not None:
                    values.append(number)
            if not values:
                row_out[alias] = 0 if fn == "sum" else None
            elif fn == "sum":
                total = sum(values)
                row_out[alias] = int(total) if float(total).is_integer() else _round_num(total, 6)
            elif fn == "avg":
                row_out[alias] = _round_num(sum(values) / len(values), 6)
            elif fn == "min":
                row_out[alias] = min(values)
            elif fn == "max":
                row_out[alias] = max(values)
        out_rows.append(row_out)
    return out_rows


_OPS: dict[str, Any] = {
    "dict_to_table": _op_dict_to_table,
    "diff_metrics": _op_diff_metrics,
    "diff_dicts": _op_diff_dicts,
    "series_chart": _op_series_chart,
    "confusion_table": _op_confusion_table,
    "merge_lists": _op_merge_lists,
    "join_lists": _op_join_lists,
    "merge_objects": _op_merge_objects,
    "query_list": _op_query_list,
    "aggregate": _op_aggregate,
}
MIX_OPS = tuple(sorted(_OPS))


def _optional_fallback(op: str, rule: Mapping[str, Any], as_name: str) -> Any:
    if op == "series_chart":
        return {"kind": "xychart", "title": str(rule.get("title") or as_name), "series": []}
    if op == "merge_objects":
        return {}
    return []


def _apply_rule(rule: Mapping[str, Any], context: Mapping[str, Any], as_name: str) -> Any:
    op = str(rule.get("op") or "").strip()
    handler = _OPS.get(op)
    if handler is None:
        raise TemplateError(f"Unknown mix op '{op}'. Supported: {', '.join(MIX_OPS)}.")
    optional = rule.get("optional", False)
    if isinstance(optional, str):
        optional = optional.strip().lower() in ("true", "1", "yes", "on")
    try:
        return handler(rule, context, as_name)
    except TemplateError:
        if optional:
            return _optional_fallback(op, rule, as_name)
        raise


# ---------------------------------------------------------------------------
# Digest: определение kind, summary, derived, detected_forms
# ---------------------------------------------------------------------------

_DIAGRAM_KINDS = {"xychart", "pie", "flowchart", "sequence", "class", "state", "er", "activity", "dfd", "usecase", "component", "deployment", "c4"}


def discover_kind(data: Any) -> str:
    """Структурное авто-определение kind по данным (без подсказки)."""
    return detect_kind(data, None)


def detect_kind(data: Any, hint_kind: str | None = None) -> str:
    """Авто-определение kind JSON-item (или явная подсказка ``hint_kind``)."""
    if hint_kind is not None:
        low = str(hint_kind).strip().lower()
        if low and low != "auto":
            return low if low in ALLOWED_KINDS else "custom"
    if isinstance(data, Mapping):
        keys = {str(k) for k in data.keys()}
        if keys & {"openapi", "swagger"}:
            return "api_schema"
        if "paths" in keys and isinstance(data.get("paths"), Mapping):
            return "api_schema"
        if "components" in keys and isinstance(data.get("components"), Mapping) and isinstance(data["components"].get("schemas"), Mapping):
            return "api_schema"
        if "endpoints" in keys and isinstance(data.get("endpoints"), (list, tuple, Mapping)):
            return "api_schema"
        raw_kind_value = str(data.get("kind") or "").strip().lower()
        if raw_kind_value == "architecture":
            return "architecture"
        if keys & {"components", "services", "deployments", "layers", "modules", "architecture"}:
            if "kind" not in keys or raw_kind_value not in _DIAGRAM_KINDS:
                return "architecture"
        if "kind" in keys and raw_kind_value in _DIAGRAM_KINDS:
            return "custom"
        if {"nodes", "edges"} <= keys and "kind" not in keys:
            return "architecture"
        if "cases" in keys and isinstance(data.get("cases"), (list, tuple)):
            return "benchmark"
        if "benchmark" in keys or "benchmarks" in keys or "scores" in keys:
            return "benchmark"
        if "results" in keys and isinstance(data.get("results"), (list, tuple)):
            return "benchmark"
        if keys & {"tests", "test_results", "test_report"}:
            return "test_report"
        if {"passed", "failed"} <= keys:
            return "test_report"
        if keys & {"metrics", "hyperparams", "epochs", "model", "training"}:
            return "ml_training"
        return "custom"
    if isinstance(data, (list, tuple)):
        rows = [row for row in data if isinstance(row, Mapping)]
        if rows and len(rows) == len(data) and any(
            any(k in row for k in ("status", "passed", "result")) for row in rows
        ):
            return "benchmark"
        return "custom"
    return "custom"


def _find_case_rows(data: Any) -> list[Mapping[str, Any]]:
    if isinstance(data, (list, tuple)):
        return [row for row in data if isinstance(row, Mapping)]
    if isinstance(data, Mapping):
        for key in ("cases", "tests", "test_results", "results"):
            value = data.get(key)
            if isinstance(value, (list, tuple)):
                rows = [row for row in value if isinstance(row, Mapping)]
                if rows:
                    return rows
            elif isinstance(value, Mapping):
                nested = _find_case_rows(value)
                if nested:
                    return nested
        if data.get("status") is not None:
            return [data]
    return []


def _status_counts(data: Any) -> list[tuple[str, int]]:
    counts: dict[str, int] = {}
    for row in _find_case_rows(data):
        status = row.get("status", row.get("state", row.get("result")))
        if status is None or isinstance(status, (Mapping, list, tuple)):
            continue
        key = str(status)
        counts[key] = counts.get(key, 0) + 1
    if not counts and isinstance(data, Mapping):
        for key in ("passed", "failed", "skipped", "errors"):
            value = data.get(key)
            num = _finite_number(value)
            if num is not None and num >= 0:
                counts[key] = int(num)
    return list(counts.items())


def _extract_schemas_map(data: Mapping[str, Any]) -> Mapping[str, Any]:
    for key in ("schemas", "definitions", "$defs"):
        value = data.get(key)
        if isinstance(value, Mapping):
            return value
    components = data.get("components")
    if isinstance(components, Mapping):
        for key in ("schemas", "definitions"):
            value = components.get(key)
            if isinstance(value, Mapping):
                return value
    return {}


def _extract_endpoints(data: Any) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    if not isinstance(data, Mapping):
        return rows
    if isinstance(data.get("endpoints"), (list, tuple)):
        for entry in data.get("endpoints", []):
            if not isinstance(entry, Mapping):
                continue
            method = str(entry.get("method") or entry.get("verb") or "GET").upper()
            path = str(entry.get("path") or entry.get("url") or entry.get("route") or "/")
            summary = entry.get("summary") or entry.get("description") or entry.get("name") or f"{method} {path}"
            rows.append({"method": method, "path": path, "summary": _one_line(summary, 200) or f"{method} {path}"})
        return rows
    paths = data.get("paths")
    if not isinstance(paths, Mapping) and isinstance(data.get("endpoints"), Mapping):
        paths = data.get("endpoints")
    if isinstance(paths, Mapping):
        for path, path_item in paths.items():
            if not isinstance(path_item, Mapping):
                continue
            for method in ("get", "post", "put", "patch", "delete", "head", "options", "trace"):
                operation = path_item.get(method)
                if method in path_item and isinstance(operation, Mapping):
                    summary = operation.get("summary") or operation.get("description") or operation.get("operationId") or f"{method.upper()} {path}"
                    rows.append({"method": method.upper(), "path": str(path), "summary": _one_line(summary, 200) or f"{method.upper()} {path}"})
    if not rows and data.get("method") and data.get("path"):
        method = str(data.get("method")).upper()
        path = str(data.get("path"))
        rows.append({"method": method, "path": path, "summary": _one_line(data.get("summary") or f"{method} {path}", 200)})
    return rows


def _extract_schema_rows(data: Mapping[str, Any]) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    schemas = _extract_schemas_map(data)
    for name, schema in schemas.items():
        if not isinstance(schema, Mapping):
            continue
        props = schema.get("properties") if isinstance(schema.get("properties"), Mapping) else {}
        parts: list[str] = []
        for prop, prop_def in props.items():
            if isinstance(prop_def, Mapping):
                ptype = prop_def.get("type")
                if not ptype and isinstance(prop_def.get("$ref"), str):
                    ptype = str(prop_def.get("$ref")).split("/")[-1]
                if not ptype:
                    for comb in ("anyOf", "oneOf", "allOf"):
                        if isinstance(prop_def.get(comb), list) and prop_def[comb]:
                            first = prop_def[comb][0]
                            if isinstance(first, Mapping):
                                ptype = first.get("type") or str(first.get("$ref", "")).split("/")[-1]
                                if ptype:
                                    break
                parts.append(f"{prop}: {ptype or 'any'}")
            else:
                parts.append(str(prop))
        if not parts and schema.get("type"):
            parts.append(str(schema.get("type")))
        rows.append({"schema": str(name), "fields": _one_line(", ".join(parts), 240)})
    return rows


def _endpoints_diagram(info_title: str, endpoints: list[dict[str, str]]) -> dict[str, Any]:
    nodes: list[dict[str, Any]] = [{"id": "client", "label": "Клиент", "shape": "start"}]
    edges: list[dict[str, Any]] = []
    for index, ep in enumerate(endpoints[:30], 1):
        node_id = f"ep{index}"
        nodes.append({"id": node_id, "label": f"{ep['method']} {ep['path']}", "shape": "action"})
        edges.append({"from": "client", "to": node_id})
    return {"kind": "flowchart", "direction": "LR", "nodes": nodes, "edges": edges, "title": info_title}


def _schemas_er_diagram(schemas: Mapping[str, Any]) -> dict[str, Any]:
    entities: list[dict[str, Any]] = []
    relations: list[dict[str, Any]] = []
    names = [str(name) for name in schemas.keys() if isinstance(schemas.get(name), Mapping)]
    name_set = set(names)
    for name in names:
        schema = schemas[name]
        props = schema.get("properties") if isinstance(schema, Mapping) and isinstance(schema.get("properties"), Mapping) else {}
        fields: list[dict[str, Any]] = []
        for prop, prop_def in props.items():
            ptype = "string"
            if isinstance(prop_def, Mapping):
                raw_type = prop_def.get("type")
                if isinstance(raw_type, list) and raw_type:
                    raw_type = raw_type[0]
                if raw_type:
                    ptype = str(raw_type)
                elif isinstance(prop_def.get("$ref"), str):
                    target = str(prop_def.get("$ref")).split("/")[-1]
                    ptype = target
                    if target in name_set:
                        relations.append({"from": name, "to": target, "label": str(prop)})
            fields.append({"name": str(prop), "type": ptype})
        entities.append({"name": name, "fields": fields})
    return {"kind": "er", "entities": entities, "relations": relations}


def _epochs_chart(rows_value: Any) -> dict[str, Any] | None:
    if isinstance(rows_value, (str, bytes)) or not isinstance(rows_value, Sequence) or not rows_value:
        return None
    rows = [row for row in rows_value if isinstance(row, Mapping)]
    if not rows:
        return None
    all_keys: list[str] = []
    for row in rows:
        for key in row.keys():
            name = str(key)
            if name not in all_keys:
                all_keys.append(name)
    x_key: str | None = "epoch" if "epoch" in all_keys else None
    numeric_fields: list[str] = []
    for key in all_keys:
        if key == x_key:
            continue
        has_number = any(_finite_number(row.get(key)) is not None for row in rows)
        if has_number:
            numeric_fields.append(key)
    if not numeric_fields:
        return None
    chart: dict[str, Any] = {"kind": "xychart", "title": "Динамика обучения по эпохам"}
    if x_key and all(x_key in row for row in rows):
        chart["x"] = [row.get(x_key) for row in rows]
    chart["series"] = [
        {"name": field, "type": "line", "values": [row.get(field) for row in rows]}
        for field in numeric_fields[:8]
    ]
    return chart


def _build_summary(data: Any, kind: str) -> dict[str, Any]:
    kpis: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    parts: list[str] = [kind]
    model_name = ""
    version = ""
    task = ""

    metrics_map: Mapping[str, Any] | None = None
    if isinstance(data, Mapping):
        raw_metrics = data.get("metrics")
        if isinstance(raw_metrics, Mapping):
            metrics_map = raw_metrics
        for key in ("metrics", "hyperparams", "epochs", "cases", "tests", "endpoints", "components", "nodes", "services", "paths", "schemas", "items"):
            value = data.get(key)
            if isinstance(value, Mapping):
                counts[key] = len(value)
            elif isinstance(value, (list, tuple)):
                counts[key] = len(value)
        model = data.get("model")
        if isinstance(model, Mapping):
            model_name = str(model.get("name") or "")
            version = str(model.get("version") or "")
            task = str(model.get("task") or "")
        info = data.get("info")
        if isinstance(info, Mapping):
            if not model_name:
                model_name = str(info.get("title") or "")
            if not version:
                version = str(info.get("version") or "")
        if kind == "api_schema":
            endpoints = _extract_endpoints(data)
            counts["endpoints"] = len(endpoints)
            schemas = _extract_schemas_map(data)
            counts["schemas"] = len(schemas)
    elif isinstance(data, (list, tuple)):
        counts["items"] = len(data)
        if kind == "benchmark":
            counts["cases"] = len(data)

    if metrics_map:
        for key, value in metrics_map.items():
            num = _finite_number(value)
            if num is not None:
                kpis.append({"label": str(key), "value": value})
    if not kpis and kind in ("benchmark", "test_report"):
        for label, count in _status_counts(data):
            kpis.append({"label": label, "value": count})
    kpis = kpis[:12]

    if model_name:
        parts.append(f"модель «{_one_line(model_name, 80)}»")
        if version:
            parts.append(f"v{_one_line(version, 40)}")
        if task:
            parts.append(f"({_one_line(task, 80)})")
    if metrics_map:
        parts.append(f"метрик: {len(metrics_map)}")
    for key, label in (("hyperparams", "гиперпараметров"), ("epochs", "эпох"), ("cases", "кейсов"), ("tests", "тестов"), ("endpoints", "эндпоинтов"), ("schemas", "схем"), ("components", "компонентов"), ("services", "сервисов")):
        if counts.get(key):
            parts.append(f"{label}: {counts[key]}")
    if kind in ("benchmark", "test_report") and not counts.get("cases") and not counts.get("tests"):
        statuses = _status_counts(data)
        if statuses:
            parts.append(", ".join(f"{label}: {value}" for label, value in statuses))
    text = _one_line("; ".join(parts), 400) if len(parts) > 1 else _one_line(parts[0], 400)
    return {"text": text, "kind": kind, "kpis": kpis, "counts": counts}


def _build_derived(data: Any, kind: str) -> dict[str, Any]:
    derived: dict[str, Any] = {}
    if isinstance(data, Mapping):
        metrics_raw = data.get("metrics")
        if isinstance(metrics_raw, Mapping) and metrics_raw:
            derived["metrics_table"] = _dict_to_table_rows(metrics_raw, "Метрика", "Значение", flatten=True)
        hyper_raw = data.get("hyperparams")
        if isinstance(hyper_raw, Mapping) and hyper_raw:
            derived["hyperparams_table"] = _dict_to_table_rows(hyper_raw, "Гиперпараметр", "Значение", flatten=True)
        epochs_raw = data.get("epochs")
        if epochs_raw is not None:
            chart = _epochs_chart(epochs_raw)
            if chart is not None:
                derived["epochs_chart"] = chart
        confusion_raw = data.get("confusion_matrix")
        if confusion_raw is None:
            confusion_raw = data.get("confusion")
        if confusion_raw is not None:
            try:
                derived["confusion_table"] = _confusion_rows(confusion_raw)
            except TemplateError:
                pass
    statuses = _status_counts(data)
    if statuses or kind in ("benchmark", "test_report"):
        derived["status_pie"] = {
            "kind": "pie",
            "title": "Распределение статусов",
            "items": [{"label": label, "value": value} for label, value in statuses],
        }
    structural_kind = discover_kind(data)
    if kind == "api_schema" or structural_kind == "api_schema":
        mapping_data = data if isinstance(data, Mapping) else {}
        endpoints = _extract_endpoints(data)
        schemas_map = _extract_schemas_map(mapping_data)
        info = mapping_data.get("info")
        info_title = str(info.get("title")) if isinstance(info, Mapping) and info.get("title") else "API"
        derived["endpoints_table"] = endpoints
        derived["endpoint_scenarios"] = [
            {"summary": row["summary"], "call": f"`{row['method']} {row['path']}`"}
            for row in endpoints
        ]
        derived["schemas_table"] = _extract_schema_rows(mapping_data)
        derived["endpoints_diagram"] = _endpoints_diagram(info_title, endpoints)
        derived["er_diagram"] = _schemas_er_diagram(schemas_map)
    return derived


def digest_json_item(
    data: Any,
    *,
    hint_kind: str | None = None,
    custom_forms: Sequence[Any] | None = None,
) -> dict[str, Any]:
    """Переварить JSON-item: kind, summary (text+KPI), derived и detected_forms."""
    kind = detect_kind(data, hint_kind)
    summary = _build_summary(data, kind)
    derived = _build_derived(data, kind)
    detected: list[dict[str, Any]] = []
    try:
        from .forms import detect_forms as _detect_forms

        detected = _detect_forms([{"alias": "item", "data": data, "kind": kind}], custom_forms=custom_forms)
    except Exception:
        detected = []
    return {"kind": kind, "summary": summary, "derived": derived, "detected_forms": detected}


# ---------------------------------------------------------------------------
# compose_items
# ---------------------------------------------------------------------------


@dataclass
class ComposedContext:
    context: dict[str, Any] = field(default_factory=dict)
    digested: dict[str, Any] = field(default_factory=dict)
    items_meta: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    detected_forms: list[dict[str, Any]] = field(default_factory=list)


def compose_items(
    items: Sequence[Mapping[str, Any]],
    *,
    mix: Sequence[Mapping[str, Any]] | None = None,
    form_mix: Sequence[Mapping[str, Any]] | None = None,
    custom_forms: Sequence[Any] | None = None,
) -> ComposedContext:
    """Смешать JSON-items: сырые данные под alias, ``_items_meta``, ``_digested.<alias>`` и mix-правила."""
    item_list = list(items or [])
    if len(item_list) > MAX_ITEMS:
        raise TemplateError(f"Too many items: {len(item_list)} > {MAX_ITEMS}")
    rules: list[Any] = list(form_mix or []) + list(mix or [])
    if len(rules) > MAX_RULES:
        raise TemplateError(f"Too many mix rules: {len(rules)} > {MAX_RULES}")

    context: dict[str, Any] = {}
    digested: dict[str, Any] = {}
    items_meta: dict[str, Any] = {}
    warnings: list[str] = []
    normalized_items: list[dict[str, Any]] = []

    for index, item in enumerate(item_list):
        if not isinstance(item, Mapping):
            raise TemplateError(f"items[{index}] must be an object, got {type(item).__name__}")
        alias_raw = item.get("alias")
        try:
            alias = normalize_alias(alias_raw)
        except TemplateError as exc:
            raise TemplateError(f"items[{index}]: {exc}") from exc
        if alias in items_meta:
            raise TemplateError(f"Duplicate item alias '{alias}'")
        if "data" not in item:
            raise TemplateError(f"items[{index}] ('{alias}') requires 'data'")
        data = item.get("data")
        _check_json_item_size(data, alias, index)
        try:
            data = copy.deepcopy(data)
        except Exception:
            pass
        hint = item.get("kind")
        hint_text = str(hint).strip() if hint is not None and str(hint).strip() else None
        digest = digest_json_item(data, hint_kind=hint_text, custom_forms=custom_forms)
        kind = hint_text.lower() if hint_text and hint_text.lower() in ALLOWED_KINDS else digest["kind"]
        if hint_text and hint_text.lower() not in ("auto",) and hint_text.lower() not in ALLOWED_KINDS:
            kind = hint_text
        title = item.get("title")
        title_text = str(title) if title is not None and str(title).strip() else alias
        meta = {
            "alias": alias,
            "kind": kind,
            "title": title_text,
            "item_id": item.get("item_id"),
            "source": item.get("source"),
        }
        items_meta[alias] = meta
        context[alias] = data
        digested[alias] = digest
        normalized_items.append({"alias": alias, "data": data, "kind": kind, "title": title_text, "item_id": item.get("item_id"), "source": item.get("source")})

    context["_items_meta"] = items_meta
    context["_digested"] = digested

    try:
        from .forms import detect_forms as _detect_forms

        detected_forms = _detect_forms(normalized_items, custom_forms=custom_forms)
    except Exception:
        merged: dict[str, dict[str, Any]] = {}
        for digest in digested.values():
            for entry in digest.get("detected_forms") or []:
                fid = entry.get("id")
                if fid and fid not in merged:
                    merged[fid] = dict(entry)
        detected_forms = sorted(merged.values(), key=lambda e: (-float(e.get("score") or 0), str(e.get("id"))))

    for rule_index, rule in enumerate(rules, 1):
        op_name = ""
        as_raw = ""
        try:
            if not isinstance(rule, Mapping):
                raise TemplateError("mix rule must be an object")
            op_name = str(rule.get("op") or "").strip()
            if not op_name:
                raise TemplateError("mix rule requires 'op'")
            as_raw_value = rule.get("as")
            if not isinstance(as_raw_value, str) or not as_raw_value.strip():
                raise TemplateError("mix rule requires non-empty string 'as'")
            as_raw = as_raw_value.strip()
            if not _ALIAS_RE.match(as_raw):
                raise TemplateError(f"invalid result key 'as'='{as_raw}'")
            if as_raw in RESERVED_KEYS:
                raise TemplateError(f"result key 'as'='{as_raw}' is reserved")
            if op_name not in _OPS:
                raise TemplateError(f"Unknown mix op '{op_name}'. Supported: {', '.join(MIX_OPS)}.")
            result = _apply_rule(rule, context, as_raw)
            _check_result_lines(result, as_raw)
            context[as_raw] = result
        except Exception as exc:  # ошибка одного правила не роняет остальные
            warnings.append(f"mix[{rule_index}] op={op_name or '?'} as={as_raw or '?'}: {exc}")

    return ComposedContext(
        context=context,
        digested=digested,
        items_meta=items_meta,
        warnings=warnings,
        detected_forms=detected_forms,
    )
