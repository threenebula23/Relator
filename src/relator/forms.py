"""Движок Форм Relator: встроенные и проектные формы ``*.form.md``, детекция и генерация документов.

Без внешних зависимостей (PyYAML не используется): frontmatter формы разбирается
собственным безопасным парсером YAML-подмножества (block/flow map/list, скаляры,
блочные строки ``|``/``>``). Тело после frontmatter — шаблон Relator Markdown.
"""
from __future__ import annotations

import copy
import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

from .composer import (
    ALLOWED_KINDS,
    MAX_ITEMS,
    MAX_RULES,
    RESERVED_KEYS,
    ComposedContext,
    _finite_number,
    _one_line,
    compose_items,
    detect_kind,
    normalize_alias,
)
from .errors import TemplateError
from .spec import compile_spec, dump_frontmatter

# ---------------------------------------------------------------------------
# Типы
# ---------------------------------------------------------------------------


@dataclass
class FormInputSlot:
    alias: str
    label: str
    required: bool = False
    accepted_kinds: tuple[str, ...] = ()
    description: str = ""


@dataclass
class FormDefinition:
    id: str
    name: str
    doc_kind: str
    description: str
    inputs: list[FormInputSlot]
    detect_rules: dict[str, Any]
    transforms: list[dict[str, Any]]
    template_markdown: str
    source: str = "builtin"


@dataclass
class GeneratedDocument:
    form_id: str
    doc_kind: str
    title: str
    purpose: str
    source_markdown: str
    rendered_markdown: str
    relator_context: dict[str, Any]
    composed_context: ComposedContext
    warnings: list[str] = field(default_factory=list)
    form_name: str = ""
    detected_forms: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "form_id": self.form_id,
            "form_name": self.form_name,
            "doc_kind": self.doc_kind,
            "title": self.title,
            "purpose": self.purpose,
            "source_markdown": self.source_markdown,
            "rendered_markdown": self.rendered_markdown,
            "relator_context": self.relator_context,
            "warnings": list(self.warnings),
            "detected_forms": list(self.detected_forms),
            "composed_context": {
                "warnings": list(self.composed_context.warnings),
                "detected_forms": list(self.composed_context.detected_forms),
                "items_meta": self.composed_context.items_meta,
            },
        }


# ---------------------------------------------------------------------------
# Минимальный безопасный парсер YAML-подмножества (без PyYAML)
# ---------------------------------------------------------------------------

_FRONTMATTER_RE = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
_INT_RE = re.compile(r"^[+-]?\d+$")
_FLOAT_RE = re.compile(r"^[+-]?(?:\d+\.\d*|\.\d+|\d+[eE][+-]?\d+|\d+\.\d*[eE][+-]?\d+)$")


def _split_top_level(text: str, sep: str = ",") -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    quote: str | None = None
    escape = False
    for ch in text:
        if quote:
            buf.append(ch)
            if escape:
                escape = False
            elif ch == "\\" and quote == '"':
                escape = True
            elif ch == quote:
                quote = None
            continue
        if ch in ('"', "'"):
            quote = ch
            buf.append(ch)
            continue
        if ch in "[{(":
            depth += 1
        elif ch in "]})":
            depth = max(0, depth - 1)
        if ch == sep and depth == 0:
            parts.append("".join(buf))
            buf = []
            continue
        buf.append(ch)
    parts.append("".join(buf))
    return parts


def _split_key_value(text: str) -> tuple[str, str] | None:
    depth = 0
    quote: str | None = None
    escape = False
    for idx, ch in enumerate(text):
        if quote:
            if escape:
                escape = False
            elif ch == "\\" and quote == '"':
                escape = True
            elif ch == quote:
                quote = None
            continue
        if ch in ('"', "'"):
            quote = ch
            continue
        if ch in "[{(":
            depth += 1
            continue
        if ch in "]})":
            depth = max(0, depth - 1)
            continue
        if ch == ":" and depth == 0:
            return text[:idx], text[idx + 1:]
    return None


def _strip_inline_comment(text: str) -> str:
    quote: str | None = None
    escape = False
    for idx, ch in enumerate(text):
        if quote:
            if escape:
                escape = False
            elif ch == "\\" and quote == '"':
                escape = True
            elif ch == quote:
                quote = None
            continue
        if ch in ('"', "'"):
            quote = ch
            continue
        if ch == "#" and (idx == 0 or text[idx - 1].isspace()):
            return text[:idx].rstrip()
    return text


def _unquote_key(raw: str) -> str:
    text = raw.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ('"', "'"):
        if text[0] == '"':
            try:
                return str(json.loads(text))
            except ValueError:
                return text[1:-1].replace('\\"', '"').replace("\\\\", "\\")
        return text[1:-1].replace("''", "'")
    return text


def _flow_depth(text: str) -> int:
    depth = 0
    quote: str | None = None
    escape = False
    for ch in text:
        if quote:
            if escape:
                escape = False
            elif ch == "\\" and quote == '"':
                escape = True
            elif ch == quote:
                quote = None
            continue
        if ch in ('"', "'"):
            quote = ch
            continue
        if ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
    return depth


def _parse_flow(text: str) -> Any:
    stripped = text.strip()
    if stripped.startswith("{"):
        if not stripped.endswith("}"):
            raise TemplateError("Незакрытый flow-объект во frontmatter формы.")
        inner = stripped[1:-1].strip()
        result: dict[str, Any] = {}
        if not inner:
            return result
        for part in _split_top_level(inner, ","):
            chunk = part.strip()
            if not chunk:
                continue
            kv = _split_key_value(chunk)
            if kv is None:
                raise TemplateError(f"Некорректная запись flow-объекта: {chunk!r}")
            key_raw, val_raw = kv
            result[_unquote_key(key_raw)] = _parse_scalar(val_raw)
        return result
    if stripped.startswith("["):
        if not stripped.endswith("]"):
            raise TemplateError("Незакрытый flow-список во frontmatter формы.")
        inner = stripped[1:-1].strip()
        if not inner:
            return []
        return [_parse_scalar(part.strip()) for part in _split_top_level(inner, ",") if part.strip() != ""]
    raise TemplateError(f"Некорректное flow-значение: {stripped[:40]!r}")


def _parse_scalar(raw: str) -> Any:
    text = _strip_inline_comment(raw.strip())
    if not text:
        return ""
    if text[0] in "[{":
        # Сначала пробуем строгий JSON (частый случай — JSON-подобные значения).
        try:
            return json.loads(text)
        except ValueError:
            return _parse_flow(text)
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        try:
            return json.loads(text)
        except ValueError:
            return text[1:-1].replace('\\"', '"').replace("\\n", "\n").replace("\\\\", "\\")
    if len(text) >= 2 and text[0] == "'" and text[-1] == "'":
        return text[1:-1].replace("''", "'")
    low = text.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    if low in ("null", "none", "~"):
        return None
    if _INT_RE.match(text):
        try:
            return int(text)
        except ValueError:
            pass
    if _FLOAT_RE.match(text):
        try:
            return float(text)
        except ValueError:
            pass
    return text


class _YamlMiniParser:
    def __init__(self, lines: Sequence[str]) -> None:
        self.lines = [line.expandtabs(2).rstrip("\r") for line in lines]

    @staticmethod
    def _indent(line: str) -> int:
        return len(line) - len(line.lstrip(" "))

    def _skip(self, index: int) -> int:
        while index < len(self.lines):
            stripped = self.lines[index].strip()
            if not stripped or stripped.startswith("#"):
                index += 1
            else:
                break
        return index

    def parse(self) -> Any:
        index = self._skip(0)
        if index >= len(self.lines):
            return {}
        value, _ = self._parse_block(index, self._indent(self.lines[index]))
        return value

    def _collect_flow(self, index: int, first: str) -> tuple[str, int]:
        raw = first
        nxt = index + 1
        while _flow_depth(raw) > 0 and nxt < len(self.lines):
            raw += " " + self.lines[nxt].strip()
            nxt += 1
        return raw, nxt

    def _parse_block(self, index: int, indent: int) -> tuple[Any, int]:
        index = self._skip(index)
        if index >= len(self.lines):
            return None, index
        stripped = self.lines[index].strip()
        if stripped == "-" or stripped.startswith("- "):
            return self._parse_seq(index, indent)
        return self._parse_map(index, indent)

    def _parse_seq(self, index: int, indent: int) -> tuple[list[Any], int]:
        out: list[Any] = []
        while True:
            index = self._skip(index)
            if index >= len(self.lines):
                break
            line = self.lines[index]
            if self._indent(line) != indent:
                break
            stripped = line.strip()
            if not (stripped == "-" or stripped.startswith("- ")):
                break
            rest = stripped[1:].lstrip(" ") if len(stripped) > 1 else ""
            if not rest:
                nxt = self._skip(index + 1)
                if nxt < len(self.lines) and self._indent(self.lines[nxt]) > indent:
                    value, index = self._parse_block(nxt, self._indent(self.lines[nxt]))
                    out.append(value)
                else:
                    out.append(None)
                    index += 1
                continue
            if rest[0] in "[{":
                raw, nxt = self._collect_flow(index, rest)
                out.append(_parse_scalar(raw))
                index = nxt
                continue
            kv = _split_key_value(rest)
            if kv is not None and not rest.startswith(("'", '"')):
                # Элемент списка — словарь: "- alias: results" + последующие поля с отступом.
                item_indent = line.index(rest)
                block_lines: list[str] = [" " * item_indent + rest]
                nxt = index + 1
                while nxt < len(self.lines):
                    candidate = self.lines[nxt]
                    if not candidate.strip():
                        block_lines.append(candidate)
                        nxt += 1
                        continue
                    if candidate.strip().startswith("#"):
                        nxt += 1
                        continue
                    if self._indent(candidate) <= indent:
                        break
                    block_lines.append(candidate)
                    nxt += 1
                sub = _YamlMiniParser(block_lines)
                value, _ = sub._parse_block(0, item_indent)
                out.append(value)
                index = nxt
                continue
            out.append(_parse_scalar(rest))
            index += 1
        return out, index

    def _parse_block_scalar(self, index: int, parent_indent: int, marker: str) -> tuple[str, int]:
        collected: list[str] = []
        content_indent: int | None = None
        while index < len(self.lines):
            line = self.lines[index]
            if not line.strip():
                collected.append("")
                index += 1
                continue
            line_indent = self._indent(line)
            if line_indent <= parent_indent:
                break
            if content_indent is None:
                content_indent = line_indent
            collected.append(line[content_indent:] if len(line) >= content_indent else line.lstrip())
            index += 1
        while collected and collected[-1] == "":
            collected.pop()
        if marker.startswith(">"):
            text = " ".join(part for part in collected if part != "")
        else:
            text = "\n".join(collected)
        if not marker.endswith("-"):
            text += "\n"
        return text, index

    def _parse_map(self, index: int, indent: int) -> tuple[dict[str, Any], int]:
        out: dict[str, Any] = {}
        while True:
            index = self._skip(index)
            if index >= len(self.lines):
                break
            line = self.lines[index]
            line_indent = self._indent(line)
            if line_indent < indent:
                break
            if line_indent > indent:
                index += 1
                continue
            stripped = line.strip()
            if stripped == "-" or stripped.startswith("- "):
                break
            kv = _split_key_value(stripped)
            if kv is None:
                index += 1
                continue
            key_raw, rest = kv
            key = _unquote_key(key_raw)
            rest_clean = _strip_inline_comment(rest.strip())
            if rest_clean in ("|", "|-", "|+", ">", ">-", ">+"):
                value, index = self._parse_block_scalar(index + 1, indent, rest_clean)
                out[key] = value
                continue
            if rest_clean:
                if rest_clean[0] in "[{":
                    raw, nxt = self._collect_flow(index, rest_clean)
                    out[key] = _parse_scalar(raw)
                    index = nxt
                    continue
                out[key] = _parse_scalar(rest_clean)
                index += 1
                continue
            nxt = self._skip(index + 1)
            if nxt < len(self.lines) and self._indent(self.lines[nxt]) > indent:
                value, index = self._parse_block(nxt, self._indent(self.lines[nxt]))
                out[key] = value
                continue
            if nxt < len(self.lines) and self._indent(self.lines[nxt]) == indent:
                nxt_stripped = self.lines[nxt].strip()
                if nxt_stripped == "-" or nxt_stripped.startswith("- "):
                    value, index = self._parse_seq(nxt, indent)
                    out[key] = value
                    continue
            out[key] = ""
            index += 1
        return out, index


# ---------------------------------------------------------------------------
# Парсинг *.form.md
# ---------------------------------------------------------------------------

_CLASS_NS = None


def _coerce_slot(raw: Any) -> FormInputSlot | None:
    if isinstance(raw, FormInputSlot):
        return raw
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        required = text.startswith("*")
        alias = text[1:].strip() if required else text
        return FormInputSlot(alias=alias, label=alias, required=required)
    if not isinstance(raw, Mapping):
        return None
    alias_raw = raw.get("alias", raw.get("name", raw.get("id", raw.get("key"))))
    if alias_raw is None or not str(alias_raw).strip():
        return None
    alias = str(alias_raw).strip()
    label = str(raw.get("label") or alias)
    required_raw = raw.get("required", False)
    if isinstance(required_raw, str):
        required = required_raw.strip().lower() in ("true", "1", "yes", "on")
    else:
        required = bool(required_raw)
    kinds_raw = raw.get("accepted_kinds", raw.get("kinds", ()))
    if isinstance(kinds_raw, str):
        kinds: tuple[str, ...] = (kinds_raw,) if kinds_raw.strip() else ()
    elif isinstance(kinds_raw, (list, tuple)):
        kinds = tuple(str(k) for k in kinds_raw if str(k).strip())
    else:
        kinds = ()
    description = str(raw.get("description") or "")
    return FormInputSlot(alias=alias, label=label, required=required, accepted_kinds=kinds, description=description)


def _coerce_inputs(raw_inputs: Any) -> list[FormInputSlot]:
    slots: list[FormInputSlot] = []
    if raw_inputs is None or raw_inputs == "":
        return slots
    if isinstance(raw_inputs, str):
        try:
            raw_inputs = json.loads(raw_inputs)
        except ValueError as exc:
            raise TemplateError(f"inputs_schema формы: некорректный JSON: {exc}") from exc
    if isinstance(raw_inputs, Mapping):
        entries: list[Any] = []
        for alias, spec in raw_inputs.items():
            if isinstance(spec, Mapping):
                entry = dict(spec)
                entry.setdefault("alias", str(alias))
                entries.append(entry)
            elif isinstance(spec, str):
                entries.append({"alias": str(alias), "label": spec})
            else:
                entries.append({"alias": str(alias)})
    elif isinstance(raw_inputs, (list, tuple)):
        entries = list(raw_inputs)
    else:
        raise TemplateError("inputs_schema/inputs формы должен быть списком или объектом.")
    for entry in entries:
        slot = _coerce_slot(entry)
        if slot is not None:
            slots.append(slot)
    return slots


def _coerce_transforms(raw: Any) -> list[dict[str, Any]]:
    if raw is None or raw == "":
        return []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError as exc:
            raise TemplateError(f"transforms формы: некорректный JSON: {exc}") from exc
    if not isinstance(raw, (list, tuple)):
        raise TemplateError("transforms формы должен быть списком mix-правил.")
    out: list[dict[str, Any]] = []
    for rule in raw:
        if isinstance(rule, Mapping):
            out.append(dict(rule))
    return out


def _coerce_rules(raw: Any) -> dict[str, Any]:
    if raw is None or raw == "":
        return {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError as exc:
            raise TemplateError(f"detect_rules формы: некорректный JSON: {exc}") from exc
    if isinstance(raw, Mapping):
        return dict(raw)
    raise TemplateError("detect_rules формы должен быть объектом.")


def parse_form_markdown(text: str, *, default_id: str = "form") -> FormDefinition:
    """Разобрать ``*.form.md``: YAML-подобный frontmatter + тело шаблона Markdown."""
    if not isinstance(text, str) or not text.strip():
        raise TemplateError("Пустой файл формы.")
    match = _FRONTMATTER_RE.match(text)
    if not match:
        raise TemplateError("Форма должна начинаться с frontmatter --- ... --- (id/slug, name, doc_kind, inputs_schema, transforms).")
    raw_meta = match.group(1)
    body = text[match.end():]
    if not body.strip():
        raise TemplateError("Форма: пустой шаблон — тело Markdown после frontmatter отсутствует.")
    meta = _YamlMiniParser(raw_meta.splitlines()).parse()
    if not isinstance(meta, Mapping):
        raise TemplateError("Frontmatter формы должен быть набором пар ключ: значение.")
    fid_raw = meta.get("id", meta.get("slug", meta.get("form_id", default_id)))
    fid = str(fid_raw).strip() if fid_raw is not None else ""
    if not fid:
        fid = str(default_id or "form")
    name = str(meta.get("name") or fid).strip() or fid
    doc_kind = str(meta.get("doc_kind") or meta.get("kind") or "doc").strip() or "doc"
    description_raw = meta.get("description")
    description = "" if description_raw is None else str(description_raw).strip()
    rules = _coerce_rules(meta.get("detect_rules", meta.get("detect", {})))
    raw_inputs = meta.get("inputs_schema", meta.get("inputs", meta.get("inputs_spec", [])))
    inputs = _coerce_inputs(raw_inputs)
    transforms = _coerce_transforms(meta.get("transforms", []))
    template = body.lstrip("\n")
    return FormDefinition(
        id=fid,
        name=name,
        doc_kind=doc_kind,
        description=description,
        inputs=inputs,
        detect_rules=rules,
        transforms=transforms,
        template_markdown=template,
        source="workspace",
    )


def parse_form_text(text: str, *, default_id: str = "form") -> FormDefinition:
    return parse_form_markdown(text, default_id=default_id)


def _default_id_from_filename(path: Path) -> str:
    name = path.name
    if name.lower().endswith(".form.md"):
        return name[: -len(".form.md")]
    if name.lower().endswith(".md"):
        return name[:-3]
    return path.stem


def parse_form_file(path: str | Path) -> FormDefinition:
    file_path = Path(path)
    text = file_path.read_text(encoding="utf-8")
    return parse_form_markdown(text, default_id=_default_id_from_filename(file_path))


load_form_file = parse_form_file
read_form_file = parse_form_file
load_form_text = parse_form_text


def load_workspace_forms(spec_dir: str | Path) -> list[FormDefinition]:
    """Загрузить проектные формы из ``<spec_dir>/forms/*.form.md``."""
    forms_dir = Path(spec_dir) / "forms"
    if not forms_dir.is_dir():
        return []
    out: list[FormDefinition] = []
    for path in sorted(forms_dir.glob("*.form.md")):
        try:
            out.append(parse_form_file(path))
        except Exception:
            continue
    return out


def _coerce_form_definition(raw: Any) -> FormDefinition:
    if isinstance(raw, FormDefinition):
        return raw
    if not isinstance(raw, Mapping):
        raise TemplateError(f"Форма должна быть FormDefinition или объектом, получено {type(raw).__name__}.")
    fid_raw = raw.get("id", raw.get("slug", raw.get("form_id")))
    if fid_raw is None or not str(fid_raw).strip():
        raise TemplateError("У формы не указан id.")
    fid = str(fid_raw).strip()
    name = str(raw.get("name") or fid).strip() or fid
    doc_kind = str(raw.get("doc_kind") or raw.get("kind") or "doc").strip() or "doc"
    description = "" if raw.get("description") is None else str(raw.get("description"))
    inputs = _coerce_inputs(raw.get("inputs_schema", raw.get("inputs", [])))
    rules = _coerce_rules(raw.get("detect_rules", {}))
    transforms = _coerce_transforms(raw.get("transforms", []))
    template_raw = raw.get("template_markdown", raw.get("template", ""))
    template = "" if template_raw is None else str(template_raw)
    source = str(raw.get("source") or "custom")
    return FormDefinition(fid, name, doc_kind, description, inputs, rules, transforms, template, source)


# ---------------------------------------------------------------------------
# Встроенные формы
# ---------------------------------------------------------------------------

_ML_TRAINING_TEMPLATE = """# [[title]]

> [[purpose]]

## 1. Паспорт модели

[[TABLE.model_table]]

## 2. Гиперпараметры

[[TABLE.hyperparams_table]]

## 3. Метрики обучения

[[TABLE.metrics_table]]

## 4. Динамика обучения по эпохам

[[UML.epochs_chart]]

## 5. Сравнение с baseline (Δ)

[[TABLE.baseline_model_table]]

[[TABLE.metrics_diff]]

### Изменения гиперпараметров относительно baseline

[[TABLE.baseline_hyperparams_diff]]

## 6. Оценка на отложенной выборке (eval)

[[TABLE.eval_metrics_table]]

## 7. Матрица ошибок

[[TABLE.confusion_table]]

## 8. Топ ошибок

[[TABLE.top_errors_table]]

## 9. Чеклист готовности к релизу

- [x] Паспорт модели заполнен
- [x] Гиперпараметры и метрики обучения зафиксированы
- [ ] Сравнение с baseline проверено (таблица Δ без ухудшений)
- [ ] Матрица ошибок и топ ошибок разобраны
- [ ] Оценка на отложенной выборке (eval) пройдена
"""

_ML_TRAINING_TRANSFORMS: list[dict[str, Any]] = [
    {"op": "dict_to_table", "as": "model_table", "source": "training.model", "key_col": "Поле", "val_col": "Значение", "optional": True},
    {"op": "dict_to_table", "as": "hyperparams_table", "source": "training.hyperparams", "key_col": "Гиперпараметр", "val_col": "Значение", "optional": True},
    {"op": "dict_to_table", "as": "metrics_table", "source": "training.metrics", "key_col": "Метрика", "val_col": "Значение", "optional": True},
    {"op": "series_chart", "as": "epochs_chart", "source": "training.epochs", "x": "epoch", "y": ["loss", "accuracy"], "title": "Динамика обучения по эпохам", "y_label": "Значение", "chart_type": "line", "optional": True},
    {"op": "dict_to_table", "as": "baseline_model_table", "source": "baseline.model", "key_col": "Поле", "val_col": "Значение", "optional": True},
    {"op": "diff_metrics", "as": "metrics_diff", "left": "baseline.metrics", "right": "training.metrics", "left_label": "Baseline", "right_label": "Current", "optional": True},
    {"op": "diff_dicts", "as": "baseline_hyperparams_diff", "left": "baseline.hyperparams", "right": "training.hyperparams", "left_label": "Baseline", "right_label": "Current", "optional": True},
    {"op": "dict_to_table", "as": "eval_metrics_table", "source": "eval.metrics", "key_col": "Метрика", "val_col": "Значение", "optional": True},
    {"op": "confusion_table", "as": "confusion_table", "source": "training.confusion_matrix", "optional": True},
    {"op": "query_list", "as": "top_errors_table", "source": "training.top_errors", "pick": ["input", "expected", "predicted", "score"], "optional": True},
]

_MODEL_COMPARISON_TEMPLATE = """# [[title]]

> [[purpose]]

## 1. Паспорта моделей

### Baseline

[[TABLE.baseline_model_table]]

### Candidate

[[TABLE.candidate_model_table]]

## 2. Сравнение метрик (Δ)

[[TABLE.metrics_diff]]

## 3. Сводный график метрик

[[UML.comparison_chart]]

## 4. Изменения гиперпараметров

[[TABLE.hyperparams_diff]]

## 5. Вердикт

[[TABLE.verdict_table]]

Интерпретация: «лучше» — Candidate улучшил метрику относительно Baseline с учётом направления метрики; «хуже» — ухудшил; «без изменений» — значения совпали.

## 6. Дополнительные данные

[[TABLE.extra_table]]
"""

_MODEL_COMPARISON_TRANSFORMS: list[dict[str, Any]] = [
    {"op": "dict_to_table", "as": "baseline_model_table", "source": "baseline.model", "key_col": "Поле", "val_col": "Значение", "optional": True},
    {"op": "dict_to_table", "as": "candidate_model_table", "source": "candidate.model", "key_col": "Поле", "val_col": "Значение", "optional": True},
    {"op": "diff_metrics", "as": "metrics_diff", "left": "baseline.metrics", "right": "candidate.metrics", "left_label": "Baseline", "right_label": "Candidate", "optional": True},
    {"op": "series_chart", "as": "comparison_chart", "source": "metrics_diff", "x": "Метрика", "y": ["Baseline", "Candidate"], "title": "Сводное сравнение метрик: Baseline vs Candidate", "chart_type": "bar", "optional": True},
    {"op": "diff_dicts", "as": "hyperparams_diff", "left": "baseline.hyperparams", "right": "candidate.hyperparams", "left_label": "Baseline", "right_label": "Candidate", "optional": True},
    {"op": "aggregate", "as": "verdict_table", "source": "metrics_diff", "group_by": "Итог", "metrics": [{"fn": "count", "as": "Количество"}], "optional": True},
    {"op": "dict_to_table", "as": "extra_table", "source": "extra", "key_col": "Поле", "val_col": "Значение", "optional": True},
]

_QA_BENCHMARK_TEMPLATE = """# [[title]]

> [[purpose]]

## 1. KPI

[[TABLE.metrics_table]]

## 2. Распределение статусов

[[UML._digested.results.derived.status_pie]]

[[TABLE.status_counts]]

## 3. Все кейсы

[[TABLE.cases_table]]

## 4. Упавшие кейсы

[[TABLE.failed_cases]]

## 5. Сравнение с предыдущим прогоном (Δ)

[[TABLE.previous_metrics_table]]

[[TABLE.metrics_diff]]
"""

_QA_BENCHMARK_TRANSFORMS: list[dict[str, Any]] = [
    {"op": "dict_to_table", "as": "metrics_table", "source": "results.metrics", "key_col": "Метрика", "val_col": "Значение", "optional": True},
    {"op": "aggregate", "as": "status_counts", "source": ["results.cases", "results", "results.tests"], "group_by": "status", "metrics": [{"fn": "count", "as": "Количество"}], "optional": True},
    {"op": "query_list", "as": "cases_table", "source": ["results.cases", "results", "results.tests"], "optional": True},
    {"op": "query_list", "as": "failed_cases", "source": ["results.cases", "results", "results.tests"], "where": [{"field": "status", "op": "eq", "value": "failed"}], "optional": True},
    {"op": "dict_to_table", "as": "previous_metrics_table", "source": "previous.metrics", "key_col": "Метрика", "val_col": "Значение", "optional": True},
    {"op": "diff_metrics", "as": "metrics_diff", "left": "previous.metrics", "right": "results.metrics", "left_label": "Previous", "right_label": "Current", "optional": True},
]

_API_DATA_SPEC_TEMPLATE = """# [[title]]

> [[purpose]]

## 1. Паспорт API

[[TABLE.info_table]]

## 2. Эндпоинты

[[TABLE._digested.schema.derived.endpoints_table]]

## 3. Диаграмма эндпоинтов

[[UML._digested.schema.derived.endpoints_diagram]]

## 4. Модель данных (ER)

[[UML._digested.schema.derived.er_diagram]]

## 5. Схемы

[[TABLE._digested.schema.derived.schemas_table]]

## 6. Примеры

[[TABLE.examples_table]]

## 7. Архитектура

[[TABLE.architecture_table]]

## 8. Сценарии использования

%%len=_digested.schema.derived.endpoint_scenarios%%
### Сценарий: [[_digested.schema.derived.endpoint_scenarios.i.summary]]
- **Дано:** клиент API
- **Когда:** вызывается [[_digested.schema.derived.endpoint_scenarios.i.call]]
- **Тогда:** API возвращает ответ согласно контракту
%%
"""

_API_DATA_SPEC_TRANSFORMS: list[dict[str, Any]] = [
    {"op": "dict_to_table", "as": "info_table", "source": "schema.info", "key_col": "Поле", "val_col": "Значение", "optional": True},
    {"op": "dict_to_table", "as": "examples_table", "source": "examples", "key_col": "Поле", "val_col": "Значение", "flatten": True, "optional": True},
    {"op": "dict_to_table", "as": "architecture_table", "source": "architecture", "key_col": "Поле", "val_col": "Значение", "flatten": True, "optional": True},
]

_UNIVERSAL_TEMPLATE = """# [[title]]

> [[purpose]]

Документ формируется динамически по реальным ключам подключённых JSON-items.
"""


def _builtin_forms() -> list[FormDefinition]:
    return [
        FormDefinition(
            id="ml-training-report",
            name="Отчёт об обучении ML-модели",
            doc_kind="report",
            description="Паспорт модели, гиперпараметры, метрики, график эпох, матрица ошибок и Δ-сравнение с baseline.",
            inputs=[
                FormInputSlot("training", "Результаты обучения (training)", True, ("ml_training",), "Модель, гиперпараметры, метрики, эпохи, матрица ошибок."),
                FormInputSlot("baseline", "Базовая модель (baseline)", False, ("ml_training",), "Эталон для Δ-сравнения метрик и гиперпараметров."),
                FormInputSlot("eval", "Оценка на отложенной выборке (eval)", False, ("ml_training", "benchmark", "test_report"), "Дополнительные метрики eval."),
            ],
            detect_rules={"kinds": ["ml_training"], "any_keys": ["metrics", "epochs", "hyperparams"], "prefer_aliases": ["training"], "base_score": 0.35},
            transforms=[dict(rule) for rule in _ML_TRAINING_TRANSFORMS],
            template_markdown=_ML_TRAINING_TEMPLATE,
            source="builtin",
        ),
        FormDefinition(
            id="model-comparison",
            name="Сравнение двух моделей",
            doc_kind="report",
            description="Δ-сравнение метрик и гиперпараметров baseline и candidate, сводный график и вердикт.",
            inputs=[
                FormInputSlot("baseline", "Базовая модель (baseline)", True, ("ml_training",), "Опорные метрики и гиперпараметры."),
                FormInputSlot("candidate", "Кандидат (candidate)", True, ("ml_training",), "Новая модель для сравнения."),
                FormInputSlot("extra", "Дополнительные данные (extra)", False, (), "Произвольный объект с поясняющими полями."),
            ],
            detect_rules={"kinds": ["ml_training"], "min_items": 2, "prefer_aliases": ["baseline", "candidate"], "base_score": 0.25},
            transforms=[dict(rule) for rule in _MODEL_COMPARISON_TRANSFORMS],
            template_markdown=_MODEL_COMPARISON_TEMPLATE,
            source="builtin",
        ),
        FormDefinition(
            id="qa-benchmark-report",
            name="Отчёт QA-бенчмарка",
            doc_kind="report",
            description="KPI, распределение статусов кейсов (pie), упавшие кейсы и Δ-сравнение с предыдущим прогоном.",
            inputs=[
                FormInputSlot("results", "Результаты прогона (results)", True, ("benchmark", "test_report"), "Кейсы со статусами и/или метрики."),
                FormInputSlot("previous", "Предыдущий прогон (previous)", False, ("benchmark", "test_report", "ml_training"), "База для Δ-сравнения регрессий."),
            ],
            detect_rules={"kinds": ["benchmark", "test_report"], "prefer_aliases": ["results"], "base_score": 0.35},
            transforms=[dict(rule) for rule in _QA_BENCHMARK_TRANSFORMS],
            template_markdown=_QA_BENCHMARK_TEMPLATE,
            source="builtin",
        ),
        FormDefinition(
            id="api-data-spec",
            name="Спецификация API по данным",
            doc_kind="spec",
            description="Контракт API: паспорт, таблица эндпоинтов/схем, Mermaid-диаграммы и сценарии Дано/Когда/Тогда.",
            inputs=[
                FormInputSlot("schema", "Схема API (schema)", True, ("api_schema",), "OpenAPI-подобный объект или список endpoints."),
                FormInputSlot("examples", "Примеры (examples)", False, (), "Примеры запросов/ответов."),
                FormInputSlot("architecture", "Архитектура (architecture)", False, ("architecture", "custom"), "Дополнительное описание архитектуры."),
            ],
            detect_rules={"kinds": ["api_schema"], "prefer_aliases": ["schema"], "base_score": 0.35},
            transforms=[dict(rule) for rule in _API_DATA_SPEC_TRANSFORMS],
            template_markdown=_API_DATA_SPEC_TEMPLATE,
            source="builtin",
        ),
        FormDefinition(
            id="universal-json-doc",
            name="Универсальный JSON-документ",
            doc_kind="doc",
            description="1..N любых JSON-items: скаляры, таблицы, списки, деревья, UML/графики, JSON-блоки и авто-Δ метрик.",
            inputs=[
                FormInputSlot("items", "JSON-данные (1..N items)", True, (), "Любые JSON-items; шаблон строится динамически."),
            ],
            detect_rules={"any_items": True, "min_items": 1, "max_items": MAX_ITEMS, "base_score": 0.1},
            transforms=[],
            template_markdown=_UNIVERSAL_TEMPLATE,
            source="builtin",
        ),
    ]


def list_forms(custom_forms: Sequence[Any] | None = None) -> list[FormDefinition]:
    """Встроенные формы + пользовательские/проектные (кастомная с тем же id заменяет встроенную)."""
    ordered: dict[str, FormDefinition] = {}
    for form in _builtin_forms():
        ordered[form.id] = form
    for raw in custom_forms or []:
        form = _coerce_form_definition(raw)
        ordered[form.id] = form
    return list(ordered.values())


def get_form(form_id: str, custom_forms: Sequence[Any] | None = None) -> FormDefinition:
    wanted = str(form_id).strip()
    for form in list_forms(custom_forms):
        if form.id == wanted:
            return form
    available = ", ".join(f.id for f in list_forms(custom_forms))
    raise TemplateError(f"Форма '{wanted}' не найдена. Доступные формы: {available}.")


# ---------------------------------------------------------------------------
# Детекция форм
# ---------------------------------------------------------------------------


def _descriptor(item: Any, index: int = 0) -> dict[str, Any]:
    if isinstance(item, Mapping) and "data" in item:
        alias_raw = item.get("alias", item.get("name", f"item{index + 1}"))
        try:
            alias = normalize_alias(alias_raw)
        except TemplateError:
            alias = str(alias_raw or f"item{index + 1}").strip()
        data = item.get("data")
        hint = item.get("kind")
        hint_text = str(hint).strip().lower() if hint is not None and str(hint).strip() else None
        if hint_text in ("", "auto"):
            hint_text = None
        kind = detect_kind(data, hint_text) if hint_text is None else (hint_text if hint_text in ALLOWED_KINDS else "custom")
        return {"alias": alias, "data": data, "kind": kind, "title": str(item.get("title") or alias)}
    data = item
    kind = detect_kind(data)
    return {"alias": f"item{index + 1}", "data": data, "kind": kind, "title": f"item{index + 1}"}


def _rule_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value if str(v).strip()]
    return [str(value)]


def _data_has_key(data: Any, key: str) -> bool:
    if not isinstance(data, Mapping):
        return False
    current: Any = data
    for part in str(key).split("."):
        if isinstance(current, Mapping) and part in current:
            current = current[part]
        else:
            return False
    return True


def _evaluate_form(form: FormDefinition, infos: list[dict[str, Any]]) -> dict[str, Any] | None:
    rules = form.detect_rules or {}
    kinds = _rule_list(rules.get("kinds", rules.get("kind")))
    if kinds and not any(info["kind"] in kinds for info in infos):
        return None
    require_keys = _rule_list(rules.get("require_keys", rules.get("required_keys")))
    for key in require_keys:
        if not any(_data_has_key(info["data"], key) for info in infos):
            return None
    any_keys = _rule_list(rules.get("any_keys", rules.get("require_any_keys")))
    if any_keys and not any(_data_has_key(info["data"], key) for info in infos for key in any_keys):
        return None
    min_items = rules.get("min_items")
    if min_items is not None and len(infos) < int(min_items):
        return None
    max_items = rules.get("max_items")
    if max_items is not None and len(infos) > int(max_items):
        return None
    required_aliases = _rule_list(rules.get("aliases", rules.get("require_aliases")))
    present_aliases = {info["alias"].lower() for info in infos}
    for alias in required_aliases:
        if alias.lower() not in present_aliases:
            return None
    keywords = _rule_list(rules.get("keywords"))
    if keywords:
        haystack = " ".join(f"{info['alias']} {info['title']} {info['kind']}" for info in infos).lower()
        if not any(keyword.lower() in haystack for keyword in keywords):
            return None

    any_items = bool(rules.get("any_items"))
    if not form.inputs and not rules:
        return None
    used: set[int] = set()
    matched_slots = 0
    required_matched = 0
    optional_matched = 0
    alias_matches = 0
    matched_names: list[str] = []
    for slot in form.inputs:
        if any_items and slot.alias == "items" and not slot.accepted_kinds:
            continue
        best: tuple[int, bool] | None = None
        for idx, info in enumerate(infos):
            if idx in used:
                continue
            if info["alias"].lower() == slot.alias.lower():
                best = (idx, True)
                break
        if best is None and slot.accepted_kinds:
            for idx, info in enumerate(infos):
                if idx in used:
                    continue
                if info["kind"] in slot.accepted_kinds:
                    best = (idx, False)
                    break
        if best is None:
            if slot.required:
                return None
            continue
        idx, by_alias = best
        used.add(idx)
        matched_slots += 1
        matched_names.append(slot.alias)
        if slot.required:
            required_matched += 1
        else:
            optional_matched += 1
        if by_alias:
            alias_matches += 1

    if any_items:
        coverage = 1.0
        alias_bonus = 0.0
    else:
        required_slots = [slot for slot in form.inputs if slot.required]
        optional_slots = [slot for slot in form.inputs if not slot.required]
        req_cov = required_matched / len(required_slots) if required_slots else 1.0
        opt_cov = optional_matched / len(optional_slots) if optional_slots else 0.0
        coverage = 0.75 * req_cov + 0.25 * opt_cov
        alias_bonus = alias_matches / max(1, matched_slots)
    prefer = _rule_list(rules.get("prefer_aliases"))
    prefer_bonus = 0.0
    if prefer:
        prefer_bonus = sum(1 for alias in prefer if alias.lower() in present_aliases) / len(prefer)
    base = rules.get("base_score", 0.25)
    boost = rules.get("boost", 0.0)
    try:
        score = float(base) + 0.45 * coverage + 0.15 * alias_bonus + 0.1 * prefer_bonus + float(boost)
    except (TypeError, ValueError):
        score = 0.25 + 0.45 * coverage + 0.15 * alias_bonus + 0.1 * prefer_bonus
    score = round(max(0.0, min(1.0, score)), 4)
    detected_kinds = sorted({info["kind"] for info in infos})
    parts = []
    if matched_names:
        parts.append("входы: " + ", ".join(matched_names))
    if rules.get("any_items"):
        parts.append(f"принимает любые JSON-items ({len(infos)})")
    parts.append("kind: " + ", ".join(detected_kinds))
    return {
        "id": form.id,
        "name": form.name,
        "score": score,
        "reason": "; ".join(parts),
        "source": form.source,
    }


def detect_forms(items: Sequence[Any], custom_forms: Sequence[Any] | None = None) -> list[dict[str, Any]]:
    """Определить подходящие формы для набора items; результат отсортирован по убыванию score."""
    raw_items = list(items or [])
    infos = [_descriptor(item, index) for index, item in enumerate(raw_items)]
    results: list[dict[str, Any]] = []
    for form in list_forms(custom_forms):
        try:
            candidate = _evaluate_form(form, infos)
        except Exception:
            candidate = None
        if candidate is not None:
            results.append(candidate)
    results.sort(key=lambda entry: (-float(entry.get("score") or 0), str(entry.get("id"))))
    return results


# ---------------------------------------------------------------------------
# Универсальный динамический шаблон
# ---------------------------------------------------------------------------

_UNIVERSAL_DIAGRAM_KINDS = {
    "xychart", "pie", "flowchart", "sequence", "class", "state", "er", "activity", "dfd", "usecase", "component", "deployment", "c4",
}


def _universal_auto_chart(
    transforms: list[dict[str, Any]],
    used_keys: set[str],
    source: str,
    alias: str,
    suffix: str,
    title: str,
    rows: list[Any],
    max_transforms: int,
) -> str | None:
    if len(transforms) >= max_transforms:
        return None
    row_maps = [row for row in rows if isinstance(row, Mapping)]
    if not row_maps:
        return None
    keys: list[str] = []
    for row in row_maps:
        for key in row.keys():
            name = str(key)
            if name not in keys:
                keys.append(name)
    numeric_fields: list[str] = []
    for key in keys:
        if any(_finite_number(row.get(key)) is not None for row in row_maps):
            numeric_fields.append(key)
    if not numeric_fields:
        return None
    preferred_x = ("epoch", "step", "iteration", "x", "label", "name", "date", "month", "quarter", "year", "day")
    x_field: str | None = None
    for candidate in preferred_x:
        if candidate in keys:
            x_field = candidate
            break
    if x_field is None:
        for key in keys:
            if key in numeric_fields:
                continue
            if any(row.get(key) is not None and not isinstance(row.get(key), (Mapping, list, tuple)) for row in row_maps):
                x_field = key
                break
    y_fields = [field for field in numeric_fields if field != x_field][:6]
    if not y_fields:
        return None
    chart_key = f"u_chart_{alias}_{suffix}"
    if chart_key in used_keys or chart_key in RESERVED_KEYS:
        n = 2
        while f"{chart_key}_{n}" in used_keys:
            n += 1
        chart_key = f"{chart_key}_{n}"
    rule: dict[str, Any] = {
        "op": "series_chart",
        "as": chart_key,
        "source": source,
        "title": title,
        "y": y_fields,
        "chart_type": "line",
        "optional": True,
    }
    if x_field:
        rule["x"] = x_field
    transforms.append(rule)
    used_keys.add(chart_key)
    return chart_key


def _universal_metrics(data: Any, alias: str) -> tuple[str, set[str]] | None:
    if not isinstance(data, Mapping):
        return None
    metrics = data.get("metrics")
    if isinstance(metrics, Mapping):
        numeric = {str(k) for k, v in metrics.items() if _finite_number(v) is not None}
        if numeric:
            return f"{alias}.metrics", numeric
    if data and all(not isinstance(v, (Mapping, list, tuple)) for v in data.values()):
        numeric = {str(k) for k, v in data.items() if _finite_number(v) is not None}
        if numeric:
            return alias, numeric
    return None


def _build_universal_document(items: Sequence[Mapping[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    """Построить динамический шаблон и mix-правила universal-json-doc по реальным ключам items."""
    raw_items = list(items or [])
    max_transforms = max(1, MAX_RULES - min(10, len(raw_items) * 2 + 4))
    transforms: list[dict[str, Any]] = []
    used_keys: set[str] = set(RESERVED_KEYS)
    normalized: list[dict[str, Any]] = []
    for index, item in enumerate(raw_items):
        if not isinstance(item, Mapping):
            raise TemplateError(f"items[{index}] must be an object")
        alias = normalize_alias(item.get("alias"))
        normalized.append(
            {
                "alias": alias,
                "data": item.get("data"),
                "title": _one_line(item.get("title") or alias, 120) or alias,
                "kind": detect_kind(item.get("data"), str(item.get("kind")) if item.get("kind") not in (None, "", "auto") else None),
            }
        )
        used_keys.add(alias)

    def new_key(prefix: str, alias: str, suffix: Any = "") -> str:
        base = f"u_{prefix}_{alias}" + (f"_{suffix}" if str(suffix) != "" else "")
        base = re.sub(r"[^A-Za-z0-9_]+", "_", base)
        if not base or base[0].isdigit():
            base = "u_" + base
        key = base
        n = 2
        while key in used_keys or key in RESERVED_KEYS:
            key = f"{base}_{n}"
            n += 1
        return key

    def add_rule(rule: dict[str, Any]) -> bool:
        if len(transforms) >= max_transforms:
            return False
        if rule["as"] in used_keys or rule["as"] in RESERVED_KEYS:
            base = rule["as"]
            n = 2
            while base in used_keys or base in RESERVED_KEYS:
                base = f"{rule['as']}_{n}"
                n += 1
            rule["as"] = base
        transforms.append(rule)
        used_keys.add(rule["as"])
        return True

    auto_sections: list[str] = []
    item_sections: list[str] = []

    # Авто Δ-метрики для 2+ items с общими числовыми метриками.
    metric_infos: list[tuple[dict[str, Any], str, set[str]]] = []
    for info in normalized:
        metrics_info = _universal_metrics(info["data"], info["alias"])
        if metrics_info is not None:
            metric_infos.append((info, metrics_info[0], metrics_info[1]))
    if len(metric_infos) >= 2:
        base_info, base_path, base_keys = metric_infos[0]
        for other_info, other_path, other_keys in metric_infos[1:]:
            common = base_keys & other_keys
            if not common or len(transforms) >= max_transforms:
                continue
            diff_key = new_key("diff", f"{base_info['alias']}_{other_info['alias']}")
            add_rule(
                {
                    "op": "diff_metrics",
                    "as": diff_key,
                    "left": base_path,
                    "right": other_path,
                    "left_label": base_info["title"],
                    "right_label": other_info["title"],
                }
            )
            auto_sections.append(
                f"## Сравнение метрик (Δ): {base_info['title']} → {other_info['title']}\n\n[[TABLE.{diff_key}]]\n"
            )

    for idx, info in enumerate(normalized):
        alias = info["alias"]
        data = info["data"]
        title = info["title"]
        lines: list[str] = [f"## {title}", "", f"- **Тип:** `{info['kind']}`", f"- **Сводка:** [[_digested.{alias}.summary.text]]", ""]

        if isinstance(data, Mapping):
            if not data:
                lines.append("_Пустой объект._")
            else:
                if str(data.get("kind") or "").lower() in _UNIVERSAL_DIAGRAM_KINDS:
                    lines.extend([f"### Диаграмма", "", f"[[UML.{alias}]]", ""])
                fields_key = new_key("fields", alias)
                add_rule(
                    {
                        "op": "dict_to_table",
                        "as": fields_key,
                        "source": alias,
                        "key_col": "Поле",
                        "val_col": "Значение",
                        "flatten": True,
                    }
                )
                lines.extend(["### Поля и скаляры", "", f"[[TABLE.{fields_key}]]", ""])
                nested_index = 0
                for raw_key, value in data.items():
                    key_str = str(raw_key)
                    if "." in key_str:
                        continue
                    nested_index += 1
                    if isinstance(value, Mapping):
                        nested_kind = str(value.get("kind") or "").lower()
                        if nested_kind in _UNIVERSAL_DIAGRAM_KINDS:
                            if len(transforms) < max_transforms:
                                rk = new_key("diagram", alias, nested_index)
                                add_rule({"op": "merge_objects", "as": rk, "sources": [f"{alias}.{key_str}"], "strategy": "override"})
                                lines.extend([f"### {_one_line(key_str, 100)}", "", f"[[UML.{rk}]]", ""])
                            continue
                        if key_str in ("confusion_matrix", "confusion") and ("matrix" in value or "values" in value):
                            if len(transforms) < max_transforms:
                                ck = new_key("confusion", alias, nested_index)
                                add_rule({"op": "confusion_table", "as": ck, "source": f"{alias}.{key_str}", "optional": True})
                                lines.extend([f"### {_one_line(key_str, 100)}", "", f"[[TABLE.{ck}]]", ""])
                            rk = new_key("obj", alias, nested_index)
                            add_rule({"op": "merge_objects", "as": rk, "sources": [f"{alias}.{key_str}"], "strategy": "override"})
                            lines.extend([f"[[JSON.{rk}]]", ""])
                            continue
                        if len(transforms) < max_transforms:
                            rk = new_key("obj", alias, nested_index)
                            add_rule({"op": "merge_objects", "as": rk, "sources": [f"{alias}.{key_str}"], "strategy": "override"})
                            lines.append(f"### {_one_line(key_str, 100)}")
                            lines.append("")
                            is_tree_like = any(isinstance(v, Mapping) for v in value.values()) or key_str.lower() in (
                                "tree", "files", "structure", "layout", "dirs", "directories",
                            )
                            if is_tree_like and value:
                                lines.extend([f"[[TREE.{rk}.COMPACT]]", ""])
                            lines.extend([f"[[JSON.{rk}]]", ""])
                    elif isinstance(value, (list, tuple)):
                        if not value:
                            continue
                        if all(isinstance(entry, Mapping) for entry in value):
                            if len(transforms) >= max_transforms:
                                continue
                            rk = new_key("rows", alias, nested_index)
                            add_rule({"op": "query_list", "as": rk, "source": f"{alias}.{key_str}"})
                            lines.extend([f"### {_one_line(key_str, 100)}", "", f"[[TABLE.{rk}]]", ""])
                            chart_key = _universal_auto_chart(
                                transforms, used_keys, f"{alias}.{key_str}", alias, str(nested_index), _one_line(key_str, 100), list(value), max_transforms
                            )
                            if chart_key:
                                lines.extend([f"[[UML.{chart_key}]]", ""])
                        elif all(not isinstance(entry, (Mapping, list, tuple)) for entry in value):
                            if len(transforms) >= max_transforms:
                                continue
                            rk = new_key("list", alias, nested_index)
                            add_rule({"op": "query_list", "as": rk, "source": f"{alias}.{key_str}"})
                            lines.extend([f"### {_one_line(key_str, 100)}", "", f"[[ENUM.{rk}]]", ""])
                        else:
                            if len(transforms) >= max_transforms:
                                continue
                            rk = new_key("raw", alias, nested_index)
                            add_rule({"op": "query_list", "as": rk, "source": f"{alias}.{key_str}"})
                            lines.extend([f"### {_one_line(key_str, 100)}", "", f"[[JSON.{rk}]]", ""])
        elif isinstance(data, (list, tuple)):
            if not data:
                lines.extend(["_Пустой список._", ""])
            elif all(isinstance(entry, Mapping) for entry in data):
                rows_key = new_key("rows", alias)
                add_rule({"op": "query_list", "as": rows_key, "source": alias})
                lines.extend(["### Таблица", "", f"[[TABLE.{rows_key}]]", ""])
                chart_key = _universal_auto_chart(transforms, used_keys, alias, alias, "rows", title, list(data), max_transforms)
                if chart_key:
                    lines.extend(["### График", "", f"[[UML.{chart_key}]]", ""])
            elif all(not isinstance(entry, (Mapping, list, tuple)) for entry in data):
                list_key = new_key("list", alias)
                add_rule({"op": "query_list", "as": list_key, "source": alias})
                lines.extend(["### Список", "", f"[[ENUM.{list_key}]]", ""])
            else:
                lines.extend(["### Данные", "", f"[[JSON.{alias}]]", ""])
        else:
            lines.extend([f"- **Значение:** {data if data is not None else '—'}", ""])

        lines.extend(["### Исходный JSON", "", f"[[JSON.{alias}]]", ""])
        item_sections.append("\n".join(lines).rstrip() + "\n")

    body = "# [[title]]\n\n> [[purpose]]\n\n"
    if auto_sections:
        body += "\n".join(auto_sections) + "\n"
    body += "\n".join(item_sections)
    return body, transforms


# ---------------------------------------------------------------------------
# Генерация документа
# ---------------------------------------------------------------------------


def _normalize_generate_items(items: Any) -> list[dict[str, Any]]:
    if items is None:
        return []
    if isinstance(items, Mapping):
        if "alias" in items and "data" in items:
            return [dict(items)]
        return [{"alias": str(alias), "data": data} for alias, data in items.items()]
    out: list[dict[str, Any]] = []
    for entry in list(items):
        if isinstance(entry, Mapping):
            out.append(dict(entry))
        else:
            raise TemplateError(f"item должен быть объектом {{alias, data, ...}}, получено {type(entry).__name__}.")
    return out


def generate_document_from_form(
    form_id: str,
    items: Any,
    *,
    mix: Sequence[Mapping[str, Any]] | None = None,
    title: str | None = None,
    purpose: str | None = None,
    custom_forms: Sequence[Any] | None = None,
    compile_now: bool = True,
) -> GeneratedDocument:
    """Сгенерировать Relator-документ по форме: compose_items(form_mix + mix) → source_markdown → compile_spec."""
    form = get_form(form_id, custom_forms)
    normalized_items = _normalize_generate_items(items)
    if form.id == "universal-json-doc" and not normalized_items:
        raise TemplateError("Форма 'universal-json-doc' требует хотя бы один JSON-item.")
    present_aliases: set[str] = set()
    for index, item in enumerate(normalized_items):
        if "alias" not in item:
            raise TemplateError(f"items[{index}] requires 'alias'")
        present_aliases.add(normalize_alias(item.get("alias")))
        if "data" not in item:
            raise TemplateError(f"items[{index}] requires 'data'")
    for slot in form.inputs:
        if not slot.required:
            continue
        if form.id == "universal-json-doc" and slot.alias == "items":
            continue
        try:
            needed = normalize_alias(slot.alias)
        except TemplateError:
            needed = slot.alias
        if needed not in present_aliases:
            raise TemplateError(f"Форма '{form.id}' требует обязательный вход '{slot.alias}' ({slot.label}).")

    raw_title = title if title is not None and str(title).strip() else form.name
    raw_purpose = purpose if purpose is not None and str(purpose).strip() else form.description
    doc_title = " ".join(str(raw_title).split()) or form.name or form.id
    doc_purpose = " ".join(str(raw_purpose or "").split())

    if form.id == "universal-json-doc" and form.source == "builtin":
        template_body, dynamic_transforms = _build_universal_document(normalized_items)
        form_transforms = list(form.transforms) + dynamic_transforms
    else:
        template_body = form.template_markdown
        form_transforms = [dict(rule) for rule in form.transforms]
    if not template_body or not template_body.strip():
        raise TemplateError(f"Форма '{form.id}' имеет пустой шаблон.")
    if mix:
        form_transforms = list(form.transforms) + (dynamic_transforms if form.id == "universal-json-doc" and form.source == "builtin" else [])
        total_rules = len(form_transforms) + len(list(mix))
        if total_rules > MAX_RULES:
            raise TemplateError(f"Слишком много mix-правил: {total_rules} > {MAX_RULES} (форма + пользовательский mix).")

    composed = compose_items(
        normalized_items,
        mix=mix,
        form_mix=form_transforms,
        custom_forms=custom_forms,
    )

    items_desc: list[dict[str, Any]] = []
    for meta in composed.items_meta.values():
        items_desc.append(
            {
                "alias": meta.get("alias"),
                "kind": meta.get("kind"),
                "title": meta.get("title"),
                "item_id": meta.get("item_id"),
                "source": meta.get("source"),
            }
        )
    sources_entry = {
        "form_id": form.id,
        "items": items_desc,
        "mix": [dict(rule) if isinstance(rule, Mapping) else rule for rule in (mix or [])],
        "form_mix": [dict(rule) if isinstance(rule, Mapping) else rule for rule in form_transforms],
    }
    if form.id == "qa-benchmark-report":
        digested_ctx = composed.context.get("_digested")
        if isinstance(digested_ctx, dict):
            results_digest = digested_ctx.get("results")
            if isinstance(results_digest, dict):
                derived_ctx = results_digest.setdefault("derived", {})
                if isinstance(derived_ctx, dict):
                    derived_ctx.setdefault("status_pie", {"kind": "pie", "title": "Распределение статусов", "items": []})
    composed.context["_relator_sources"] = sources_entry
    relator_context: dict[str, Any] = dict(composed.context)
    relator_context["_relator_sources"] = sources_entry
    if "title" not in relator_context:
        relator_context["title"] = doc_title
    if "purpose" not in relator_context:
        relator_context["purpose"] = doc_purpose

    body = template_body.replace("[[title]]", doc_title).replace("[[purpose]]", doc_purpose)
    frontmatter = {
        "spec_format": "relator-spec/v1",
        "title": doc_title,
        "purpose": doc_purpose,
        "doc_kind": form.doc_kind,
        "form": form.id,
    }
    source_markdown = dump_frontmatter(frontmatter) + body.lstrip("\n")
    warnings: list[str] = list(composed.warnings)
    rendered = source_markdown
    if compile_now:
        try:
            compiled = compile_spec(source_markdown, context=relator_context)
            rendered = compiled.rendered_markdown
            for warning in compiled.warnings:
                if warning not in warnings:
                    warnings.append(warning)
        except Exception as exc:
            warnings.append(f"compile_spec failed: {exc}")
            rendered = source_markdown

    return GeneratedDocument(
        form_id=form.id,
        form_name=form.name,
        doc_kind=form.doc_kind,
        title=doc_title,
        purpose=doc_purpose,
        source_markdown=source_markdown,
        rendered_markdown=rendered,
        relator_context=relator_context,
        composed_context=composed,
        warnings=warnings,
        detected_forms=list(composed.detected_forms),
    )


__all__ = [
    "FormInputSlot",
    "FormDefinition",
    "GeneratedDocument",
    "list_forms",
    "get_form",
    "detect_forms",
    "load_workspace_forms",
    "parse_form_markdown",
    "parse_form_text",
    "parse_form_file",
    "generate_document_from_form",
]
