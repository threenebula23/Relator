from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .engine import PLACEHOLDER_RE, render_template
from .errors import TemplateError
from .parser import find_first_struct_block
from .resolver import resolve_context_path
from .slots import SLOT_RE, replace_slots
from .template import SLOT_KEY_PREFIX
from .template_manifest import _context_keys_from_placeholder, build_template_manifest
from .uml import detect_diagram_kind

_FRONTMATTER_RE = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
_FENCE_RE = re.compile(r"^[ \t]*(`{3,}|~{3,})([^\r\n]*)", re.MULTILINE)
_CODE_TOKEN_RE = re.compile(r"\x00RELATOR_CODE_\d+\x00")
_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_RELATOR_DIRECTIVE_RE = re.compile(r"^\s*(?:%%len=|%%render%%\s*$)", re.MULTILINE)


def _parse_yaml_scalar(raw: str) -> Any:
    val = raw.strip()
    if not val:
        return ""
    if (val.startswith('"') and val.endswith('"') and len(val) >= 2) or (
        val.startswith("'") and val.endswith("'") and len(val) >= 2
    ):
        quote = val[0]
        inner = val[1:-1]
        if quote == '"':
            return re.sub(
                r"\\(.)",
                lambda m: {"n": "\n", '"': '"', "\\": "\\"}.get(m.group(1), "\\" + m.group(1)),
                inner,
            )
        return inner.replace("''", "'")
    low = val.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    if low in ("null", "none", "~"):
        return None
    if re.fullmatch(r"-?\d+", val):
        try:
            return int(val)
        except ValueError:
            pass
    if re.fullmatch(r"-?\d+\.\d+", val):
        try:
            return float(val)
        except ValueError:
            pass
    if val.startswith("[") and val.endswith("]"):
        inner = val[1:-1].strip()
        if not inner:
            return []
        return [_parse_yaml_scalar(part) for part in _split_inline_list(inner)]
    return val


def _split_inline_list(inner: str) -> list[str]:
    parts: list[str] = []
    cur: list[str] = []
    in_quote: str | None = None
    for ch in inner:
        if in_quote:
            cur.append(ch)
            if ch == in_quote:
                in_quote = None
            continue
        if ch in ('"', "'"):
            in_quote = ch
            cur.append(ch)
            continue
        if ch == ",":
            parts.append("".join(cur).strip())
            cur = []
            continue
        cur.append(ch)
    if cur:
        parts.append("".join(cur).strip())
    return parts


def parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    if not text:
        return {}, ""
    m = _FRONTMATTER_RE.match(text)
    if not m:
        return {}, text
    raw_yaml = m.group(1)
    body = text[m.end():]
    data: dict[str, Any] = {}
    lines = raw_yaml.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue
        if line.startswith((" ", "\t")):
            i += 1
            continue
        if ":" not in line:
            i += 1
            continue
        key, rest = line.split(":", 1)
        key = key.strip()
        if not key:
            i += 1
            continue
        rest_stripped = rest.strip()
        if rest_stripped:
            data[key] = _parse_yaml_scalar(rest_stripped)
            i += 1
            continue
        # Block list or 1-level map
        j = i + 1
        list_items: list[Any] = []
        map_items: dict[str, Any] = {}
        mode: str | None = None
        while j < len(lines):
            nxt = lines[j]
            nxt_stripped = nxt.strip()
            if not nxt_stripped or nxt_stripped.startswith("#"):
                j += 1
                continue
            if not nxt.startswith((" ", "\t")):
                break
            if nxt_stripped.startswith("- "):
                if mode is None:
                    mode = "list"
                list_items.append(_parse_yaml_scalar(nxt_stripped[2:]))
            elif ":" in nxt_stripped and mode != "list":
                mode = "map"
                mk, mv = nxt_stripped.split(":", 1)
                map_items[mk.strip()] = _parse_yaml_scalar(mv)
            else:
                break
            j += 1
        if mode == "list":
            data[key] = list_items
        elif mode == "map":
            data[key] = map_items
        else:
            data[key] = ""
        i = j
    return data, body


def _format_yaml_scalar(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    text = str(value)
    if (
        not text
        or "\n" in text
        or text.startswith(("-", "[", "{", '"', "'", "#", "@", "%", "&", "*", "!", "|", ">"))
        or text.endswith(":")
        or ": " in text
        or text.lower() in ("true", "false", "null", "none", "~")
        or text != text.strip()
        or re.fullmatch(r"-?\d+(?:\.\d+)?", text)
    ):
        escaped = text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
        return f'"{escaped}"'
    return text


def dump_frontmatter(meta: Mapping[str, Any]) -> str:
    if not meta:
        return ""
    lines = ["---"]
    for key, value in meta.items():
        if value is None:
            continue
        if isinstance(value, list):
            if not value:
                lines.append(f"{key}: []")
            elif all(not isinstance(x, (dict, list)) for x in value):
                formatted = ", ".join(_format_yaml_scalar(x) for x in value)
                lines.append(f"{key}: [{formatted}]")
            else:
                lines.append(f"{key}:")
                for item in value:
                    lines.append(f"  - {_format_yaml_scalar(item)}")
        elif isinstance(value, Mapping):
            lines.append(f"{key}:")
            for mk, mv in value.items():
                lines.append(f"  {mk}: {_format_yaml_scalar(mv)}")
        else:
            lines.append(f"{key}: {_format_yaml_scalar(value)}")
    lines.append("---")
    return "\n".join(lines) + "\n"


@dataclass
class ParsedSpec:
    frontmatter: dict[str, Any] = field(default_factory=dict)
    title: str = ""
    purpose: str = ""
    question: str = ""
    audience: str = ""
    scope: str = ""
    out_of_scope: str = ""
    paradigm: str = ""
    lifecycle: str = ""
    scenarios: list[dict[str, Any]] = field(default_factory=list)
    questions: list[dict[str, Any]] = field(default_factory=list)
    invariants: list[str] = field(default_factory=list)
    diagrams: list[dict[str, Any]] = field(default_factory=list)
    images: list[dict[str, Any]] = field(default_factory=list)
    placeholders: list[str] = field(default_factory=list)
    diagnostics: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "frontmatter": self.frontmatter,
            "title": self.title,
            "purpose": self.purpose,
            "question": self.question,
            "audience": self.audience,
            "scope": self.scope,
            "out_of_scope": self.out_of_scope,
            "paradigm": self.paradigm,
            "lifecycle": self.lifecycle,
            "scenarios": self.scenarios,
            "questions": self.questions,
            "invariants": self.invariants,
            "diagrams": self.diagrams,
            "images": self.images,
            "placeholders": self.placeholders,
            "diagnostics": self.diagnostics,
        }


@dataclass
class CompiledSpec:
    source: str
    frontmatter: dict[str, Any]
    body_source: str
    rendered_markdown: str
    is_relator: bool
    warnings: list[str]
    parsed: ParsedSpec

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "frontmatter": self.frontmatter,
            "body_source": self.body_source,
            "rendered_markdown": self.rendered_markdown,
            "is_relator": self.is_relator,
            "warnings": list(self.warnings),
            "parsed": self.parsed.to_dict(),
        }


def _inline_parts(text: str) -> Iterator[tuple[str, str]]:
    """Match runs of equal length, keeping shorter backticks inside a code span."""
    # Index closing runs once to avoid rescanning long paragraphs for unmatched delimiters.
    runs = list(re.finditer(r"`+|\n[ \t]*\r?\n", text))
    next_run: dict[int, int] = {}
    closing: dict[int, int] = {}
    for i in reversed(range(len(runs))):
        run = runs[i]
        if run[0][0] == "\n":
            next_run.clear()
            continue
        size = len(run[0])
        if size in next_run:
            closing[i] = next_run[size]
        next_run[size] = i
    start = 0
    for i, end in reversed(closing.items()):
        opening = runs[i].start()
        if opening < start:
            continue
        before = opening
        while before and text[before - 1] == "\\":
            before -= 1
        if (opening - before) % 2:
            continue
        if opening > start:
            yield text[start:opening], "text"
        start = runs[end].end()
        yield text[opening:start], "inline"
    if start < len(text):
        yield text[start:], "text"


def iter_markdown_parts(text: str) -> Iterator[tuple[str, str]]:
    """Yield unchanged Markdown fragments and their kind (text, inline, fence)."""
    start = 0
    fence = ""
    for match in _FENCE_RE.finditer(text):
        marker, info = match.groups()
        if not fence:
            if marker.startswith("`") and "`" in info:
                continue
            yield from _inline_parts(text[start:match.start()])
            start = match.start()
            fence = marker
        elif marker.startswith(fence) and not info.strip():
            yield text[start:match.end()], "fence"
            start = match.end()
            fence = ""
    if fence:
        yield text[start:], "fence"
    else:
        yield from _inline_parts(text[start:])


def _shield_markdown_code(text: str) -> tuple[str, dict[str, str]]:
    saved: dict[str, str] = {}
    parts: list[str] = []
    for part, kind in iter_markdown_parts(text):
        if kind == "text":
            parts.append(part)
        else:
            token = f"\x00RELATOR_CODE_{len(saved)}\x00"
            saved[token] = part
            parts.append(token)
    return "".join(parts), saved


def _restore_markdown_code(text: str, saved: Mapping[str, str]) -> str:
    return _CODE_TOKEN_RE.sub(lambda m: saved.get(m[0], m[0]), text)


def _has_relator_syntax(shielded: str) -> bool:
    return bool(PLACEHOLDER_RE.search(shielded) or SLOT_RE.search(shielded) or _RELATOR_DIRECTIVE_RE.search(shielded))


def _extract_scenarios_and_questions(text: str, diagnostics: list[str]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    scenarios: list[dict[str, Any]] = []
    questions: list[dict[str, Any]] = []
    invariants: list[str] = []
    lines = text.splitlines()
    i = 0
    in_invariants_section = False
    while i < len(lines):
        stripped = lines[i].strip()
        if re.match(r"^#{1,3}\s+(?:Инварианты|Invariants)\b", stripped, re.IGNORECASE):
            in_invariants_section = True
            i += 1
            continue
        if re.match(r"^#{1,3}\s+", stripped):
            in_invariants_section = False
        if in_invariants_section and re.match(r"^[-*]\s+", stripped):
            inv = re.sub(r"^[-*]\s+", "", stripped).strip()
            if inv:
                invariants.append(inv[:500])
        m_sc = re.match(
            r"^#{2,4}\s+(?:Сценарий|Scenario|Пример|Example|Прецедент|Use\s+Case)\b\s*:?\s*(.+)$",
            stripped,
            re.IGNORECASE,
        )
        if m_sc:
            sc_title = m_sc.group(1).strip()[:200] or "Сценарий"
            given_parts: list[str] = []
            when_parts: list[str] = []
            then_parts: list[str] = []
            bucket: str | None = None
            j = i + 1
            while j < len(lines):
                nxt = lines[j].strip()
                if nxt.startswith("#") or re.match(r"^(?:[-*]\s+\[\?\]|\?)\s+", nxt):
                    break
                if not nxt:
                    # Абзац закончился: дальнейший текст не относится к последнему Given/When/Then.
                    bucket = None
                    j += 1
                    continue
                if nxt == "%%":
                    # Конец блока %%len=...%% (например, неразрешённого в гибридном режиме).
                    break
                if nxt in ("%%render%%",) or nxt.startswith("%%len="):
                    bucket = None
                    j += 1
                    continue
                mg = re.match(r"^(?:[-*]\s+)?\*{0,2}(?:Дано|GIVEN)\b\*{0,2}\s*:?\s*\*{0,2}\s*(.*)$", nxt, re.IGNORECASE)
                mw = re.match(r"^(?:[-*]\s+)?\*{0,2}(?:Когда|WHEN)\b\*{0,2}\s*:?\s*\*{0,2}\s*(.*)$", nxt, re.IGNORECASE)
                mt = re.match(r"^(?:[-*]\s+)?\*{0,2}(?:Тогда|THEN)\b\*{0,2}\s*:?\s*\*{0,2}\s*(.*)$", nxt, re.IGNORECASE)
                if mg:
                    bucket = "given"
                    if mg.group(1).strip():
                        given_parts.append(mg.group(1).strip())
                elif mw:
                    bucket = "when"
                    if mw.group(1).strip():
                        when_parts.append(mw.group(1).strip())
                elif mt:
                    bucket = "then"
                    if mt.group(1).strip():
                        then_parts.append(mt.group(1).strip())
                elif nxt and bucket:
                    target = given_parts if bucket == "given" else when_parts if bucket == "when" else then_parts
                    target.append(nxt)
                j += 1
            if given_parts and when_parts and then_parts:
                scenarios.append(
                    {
                        "title": sc_title,
                        "given": " ".join(given_parts)[:2000],
                        "when": " ".join(when_parts)[:2000],
                        "then": " ".join(then_parts)[:2000],
                    }
                )
            else:
                missing = [step for step, values in (
                    ("Дано", given_parts), ("Когда", when_parts), ("Тогда", then_parts)
                ) if not values]
                diagnostics.append(
                    f"Неполный сценарий «{sc_title}» (строка {i + 1} в теле документа). "
                    f"Заполните {', '.join(missing)}."
                )
            i = j
            continue
        m_q = re.match(r"^#{2,4}\s+(?:Вопрос|Открытый\s+вопрос|Question)\b\s*:?\s*(.+)$", stripped, re.IGNORECASE)
        if m_q:
            q_title = m_q.group(1).strip()[:200] or "Открытый вопрос"
            q_lines: list[str] = []
            j = i + 1
            while j < len(lines) and not lines[j].strip().startswith("#"):
                q_line = lines[j].strip()
                if re.match(r"^(?:[-*]\s+\[\?\]|\?)\s+(.+)$", q_line):
                    # Явные вопросы-маркеры внутри раздела — отдельные вопросы, а не текст заголовка.
                    break
                if q_line:
                    q_lines.append(q_line)
                j += 1
            q_text = " ".join(q_lines).strip() or q_title
            questions.append({"title": q_title, "question": q_text[:2000]})
            i = j
            continue
        m_qline = re.match(r"^(?:[-*]\s+\[\?\]|\?)\s+(.+)$", stripped)
        if m_qline:
            q_text = m_qline.group(1).strip()[:2000]
            questions.append({"title": q_text[:120], "question": q_text})
        i += 1
    return scenarios[:100], questions[:100], invariants[:100]


def _document_parts(body: str) -> tuple[str, str, list[dict[str, Any]]]:
    """Keep inline examples in the prose but exclude all code from executable syntax."""
    prose: list[str] = []
    plain: list[str] = []
    diagrams: list[dict[str, Any]] = []
    line = 1
    for part, kind in iter_markdown_parts(body):
        newlines = part.count("\n")
        if kind == "text":
            prose.append(part)
            plain.append(part)
        elif kind == "inline":
            # A soft line break inside code cannot start a scenario or question.
            prose.append(part.replace("\r\n", " ").replace("\n", " "))
            plain.append(" ")
        else:
            prose.append("\n" * newlines)
            plain.append("\n" * newlines)
            lines = part.splitlines()
            marker, info = _FENCE_RE.match(lines[0]).groups()
            lang = info.strip().split()[0].lower() if info.strip() else ""
            if lang in ("mermaid", "uml", "plantuml", "puml"):
                closing = _FENCE_RE.fullmatch(lines[-1]) if len(lines) > 1 else None
                if closing and closing[1].startswith(marker) and not closing[2].strip():
                    lines.pop()
                code = "\n".join(lines[1:])
                diagram_kind = "plantuml" if lang in ("plantuml", "puml") else detect_diagram_kind(code)
                diagrams.append({"lang": lang, "kind": diagram_kind, "line": line, "code": code})
        line += newlines
    return "".join(prose), "".join(plain), diagrams


def _extract_images(plain: str, *, base_dir: Path | None = None) -> list[dict[str, Any]]:
    images: list[dict[str, Any]] = []
    for m in _IMAGE_RE.finditer(plain):
        alt, src = m.group(1).strip(), m.group(2).strip()
        is_remote = bool(re.match(r"^(?:https?://|data:|/)", src, re.IGNORECASE))
        exists: bool | None = None
        if not is_remote and base_dir is not None:
            exists = (base_dir / src).is_file()
        images.append({"alt": alt, "src": src, "is_local": not is_remote, "exists": exists})
    return images


def parse_spec_document(text: str, base_dir: str | Path | None = None) -> ParsedSpec:
    base_path = Path(base_dir) if base_dir is not None else None
    fm, body = parse_frontmatter(text)
    prose, plain, diagrams = _document_parts(body)
    title = str(fm.get("title") or "").strip()
    if not title:
        for line in prose.splitlines():
            s = line.strip()
            if s.startswith("# ") and not s.startswith("## "):
                title = s[2:].strip()[:200]
                break
    purpose = str(fm.get("purpose") or "").strip()
    diagnostics: list[str] = []
    scenarios, questions, invariants = _extract_scenarios_and_questions(prose, diagnostics)
    images = _extract_images(plain, base_dir=base_path)
    placeholders = sorted(set(PLACEHOLDER_RE.findall(plain)))
    for img in images:
        if img["is_local"] and img["exists"] is False:
            diagnostics.append(f"Локальное изображение не найдено: {img['src']}")
    return ParsedSpec(
        frontmatter=fm,
        title=title,
        purpose=purpose,
        question=str(fm.get("question") or "").strip(),
        audience=str(fm.get("audience") or "").strip(),
        scope=str(fm.get("scope") or "").strip(),
        out_of_scope=str(fm.get("out_of_scope") or "").strip(),
        paradigm=str(fm.get("paradigm") or "").strip(),
        lifecycle=str(fm.get("lifecycle") or "").strip(),
        scenarios=scenarios,
        questions=questions,
        invariants=invariants,
        diagrams=diagrams,
        images=images,
        placeholders=placeholders,
        diagnostics=diagnostics,
    )


def _split_context_and_slots(raw_ctx: Mapping[str, Any] | None) -> tuple[dict[str, Any], dict[str, str]]:
    data: dict[str, Any] = {}
    slots: dict[str, str] = {}
    if not raw_ctx:
        return data, slots
    for k, v in raw_ctx.items():
        if isinstance(k, str) and k.startswith(SLOT_KEY_PREFIX) and len(k) > len(SLOT_KEY_PREFIX):
            slots[k[len(SLOT_KEY_PREFIX):]] = v if isinstance(v, str) else str(v)
        else:
            data[str(k)] = v
    return data, slots


def _render_non_strict(
    body_shielded: str,
    root_context: Mapping[str, Any],
    slots: Mapping[str, str],
    assets_dir: Path,
    template_kind: str,
    sql_dialect: str | None,
    warnings: list[str],
) -> str:
    """Resolve every block and placeholder whose root variable exists; preserve unresolved tokens."""
    current = body_shielded
    max_iters = 64
    for _ in range(max_iters):
        try:
            first = find_first_struct_block(current)
        except TemplateError as exc:
            warnings.append(str(exc))
            break
        if first is None:
            break
        kind, block = first
        lines = current.splitlines(keepends=True)
        prefix = "".join(lines[: block.start_line])
        suffix = "".join(lines[block.end_line + 1 :])
        if kind == "render":
            rendered_body = _render_non_strict(
                block.body, root_context, slots, assets_dir, template_kind, sql_dialect, warnings
            )
            current = prefix + rendered_body + suffix
        else:
            loop_available = block.var_name in root_context
            if not loop_available and '.' in block.var_name:
                try:
                    resolve_context_path(block.var_name.split('.'), root_context, set())
                    loop_available = True
                except TemplateError:
                    loop_available = False
            if loop_available:
                try:
                    piece = render_template(
                        template=lines[block.start_line] + block.body + lines[block.end_line],
                        root_context=root_context,
                        assets_dir=assets_dir,
                        template_kind=template_kind,
                        sql_dialect=sql_dialect,
                    )
                    current = prefix + piece + suffix
                    continue
                except TemplateError as exc:
                    warnings.append(str(exc))
            else:
                warnings.append(f"Не задан ключ цикла '{block.var_name}' для %%len={block.var_name}%%")
            # Protect this unresolved block so we don't spin forever
            sentinel_open = f"\x00UNRES_LEN_OPEN_{block.start_line}\x00"
            sentinel_close = f"\x00UNRES_LEN_CLOSE_{block.end_line}\x00"
            raw_open = lines[block.start_line].replace("%%len=", sentinel_open, 1)
            raw_close = lines[block.end_line].replace("%%", sentinel_close, 1)
            current = prefix + raw_open + block.body + raw_close + suffix

    # Restore any unresolved block sentinels
    current = re.sub(r"\x00UNRES_LEN_OPEN_\d+\x00", "%%len=", current)
    current = re.sub(r"\x00UNRES_LEN_CLOSE_\d+\x00", "%%", current)

    def _safe_ph(match: re.Match[str]) -> str:
        ph = match.group(1)
        needed = _context_keys_from_placeholder(ph)
        if needed and not needed.issubset(root_context.keys()):
            missing = ", ".join(sorted(needed - set(root_context.keys())))
            msg = f"Не задан ключ контекста '{missing}' для [[{ph}]]"
            if msg not in warnings:
                warnings.append(msg)
            return match.group(0)
        try:
            return render_template(
                template=match.group(0),
                root_context=root_context,
                assets_dir=assets_dir,
                template_kind=template_kind,
                sql_dialect=sql_dialect,
            )
        except TemplateError as exc:
            msg = str(exc)
            if msg not in warnings:
                warnings.append(msg)
            return match.group(0)

    out = PLACEHOLDER_RE.sub(_safe_ph, current)

    def _safe_slot(match: re.Match[str]) -> str:
        sname = match.group(1)
        if sname in slots:
            return slots[sname]
        msg = f"Не заполнен слот '@@{sname}@@'"
        if msg not in warnings:
            warnings.append(msg)
        return match.group(0)

    return SLOT_RE.sub(_safe_slot, out)


def compile_spec(
    source: str | Path,
    context: Mapping[str, Any] | None = None,
    *,
    assets_dir: str | Path | None = None,
    template_kind: str = "md",
    strict: bool = False,
    sql_dialect: str | None = None,
) -> CompiledSpec:
    base_dir: Path | None = None
    warnings: list[str] = []
    sidecar_ctx: dict[str, Any] = {}
    if isinstance(source, Path):
        raw_text = source.read_text(encoding="utf-8")
        base_dir = source.parent
        fm_peek, _ = parse_frontmatter(raw_text)
        ctx_file = fm_peek.get("context_file")
        candidates: list[Path] = []
        if isinstance(ctx_file, str) and ctx_file.strip():
            candidates.append(source.parent / ctx_file.strip())
        candidates.append(source.with_name(f"{source.stem}.relator-context.json"))
        for cand in candidates:
            if cand.is_file():
                try:
                    loaded = json.loads(cand.read_text(encoding="utf-8"))
                    if not isinstance(loaded, dict):
                        raise ValueError("ожидается JSON-объект")
                    sidecar_ctx = loaded
                    break
                except (OSError, ValueError) as exc:
                    problem = f"Ошибка контекста {cand.name} — {exc}"
                    if strict:
                        raise TemplateError(problem) from exc
                    warnings.append(problem)
    else:
        raw_text = str(source)

    fm, body = parse_frontmatter(raw_text)
    merged_raw: dict[str, Any] = dict(fm)
    merged_raw.update(sidecar_ctx)
    if context:
        merged_raw.update(dict(context))
    root_ctx, slots = _split_context_and_slots(merged_raw)

    resolved_assets = Path(assets_dir) if assets_dir else (base_dir / "assets" if base_dir else Path("assets"))
    shielded, saved = _shield_markdown_code(body)
    has_relator = _has_relator_syntax(shielded)
    is_relator = has_relator or str(fm.get("spec_format") or "").startswith("relator-spec") or bool(context)

    if not has_relator:
        rendered = body
    else:
        if strict:
            rendered_shielded = render_template(
                template=shielded,
                root_context=root_ctx,
                assets_dir=resolved_assets,
                template_kind=template_kind,
                sql_dialect=sql_dialect,
            )
            if SLOT_RE.search(rendered_shielded):
                rendered_shielded = replace_slots(rendered_shielded, slots)
        else:
            rendered_shielded = _render_non_strict(
                shielded, root_ctx, slots, resolved_assets, template_kind, sql_dialect, warnings
            )
        rendered = _restore_markdown_code(rendered_shielded, saved)

    parsed_text = (dump_frontmatter(fm) + rendered) if fm else rendered
    parsed = parse_spec_document(parsed_text, base_dir=base_dir)
    if parsed.diagnostics:
        warnings.extend(d for d in parsed.diagnostics if d not in warnings)
    return CompiledSpec(
        source=raw_text,
        frontmatter=fm,
        body_source=body,
        rendered_markdown=rendered,
        is_relator=is_relator,
        warnings=warnings,
        parsed=parsed,
    )


def inspect_spec_manifest(text: str) -> dict[str, Any]:
    _, body = parse_frontmatter(text)
    shielded, _ = _shield_markdown_code(body)
    return build_template_manifest(shielded)


# ---------------------------------------------------------------------------
# Universal starter templates across paradigms and methodologies
# ---------------------------------------------------------------------------

SPEC_TEMPLATES: dict[str, dict[str, Any]] = {
    "feature": {
        "id": "feature",
        "name": "Feature / BDD / Agile",
        "paradigm": "agnostic",
        "lifecycle": "agile",
        "summary": "Универсальная фича: цель, границы, сценарии Дано/Когда/Тогда, sequence-поток и вопросы.",
        "diagrams": ["sequence"],
        "sample_context": {
            "owner": "team",
            "metrics": [
                {"name": "p95 latency", "target": "< 250 ms"},
                {"name": "error rate", "target": "< 0.1%"},
            ],
        },
        "body": """# {{TITLE}}

## Цель и границы
- **Вопрос модели:** {{PURPOSE}}
- **Читатель:** продукт, разработка, QA, агенты.
- **Входит в объём:** основной поток и обработка ошибок.
- **Вне объёма:** сопутствующие рефакторинги и будущие этапы.

## Поток взаимодействия
```mermaid
sequenceDiagram
    actor User as Пользователь
    participant API as Сервис
    participant DB as Хранилище
    User->>+API: Запрос операции
    API->>DB: Проверка и сохранение
    alt Успешно
        DB-->>API: OK
        API-->>User: 200 Результат
    else Конфликт / ошибка
        DB-->>API: Ошибка
        API-->>User: 409 / 422 Описание причины
    end
    deactivate API
```

## Сценарии

### Сценарий: Основной успешный поток
- **Дано:** корректный запрос и доступный сервис
- **Когда:** пользователь выполняет операцию
- **Тогда:** система сохраняет результат и возвращает подтверждение

### Сценарий: Повторная или ошибочная попытка
- **Дано:** некорректные данные или дубликат операции
- **Когда:** запрос приходит повторно
- **Тогда:** состояние не портится и возвращается понятная ошибка

## Открытые вопросы
- [?] Нужна ли отдельная квота или ограничение частоты вызовов?
""",
    },
    "oop": {
        "id": "oop",
        "name": "ООП / DDD / Классы и состояния",
        "paradigm": "oop",
        "lifecycle": "iterative",
        "summary": "Доменная модель, диаграмма классов (6 отношений + множественность), инварианты и конечный автомат.",
        "diagrams": ["class", "state", "sequence"],
        "sample_context": {},
        "body": """# {{TITLE}}

## Цель и контекст
{{PURPOSE}}

## Диаграмма классов и отношений
```mermaid
classDiagram
    class IRepository {
        <<interface>>
        +findById(id: ID) Entity
        +save(entity: Entity) void
    }
    class Aggregate {
        <<entity>>
        +id: ID
        -state: Status
        +apply(command: Cmd) void
    }
    class ValueItem {
        <<value_object>>
        +code: string
        +amount: int
    }
    class DomainService {
        +execute(id: ID) Result
    }
    IRepository <|.. DomainService : использует
    Aggregate "1" *-- "1..*" ValueItem : содержит
    DomainService ..> Aggregate : управляет
```

## Инварианты
- Агрегат не может существовать без обязательного элемента (`1..*`).
- Переходы состояний возможны только через публичные методы, сохраняющие инвариант.

## Жизненный цикл (конечный автомат)
```mermaid
stateDiagram-v2
    [*] --> Draft
    Draft --> Active : submit [valid] / notify()
    Active --> Active : update [allowed]
    Active --> Failed : timeout [attempts >= 3]
    Active --> Done : complete
    Done --> [*]
    Failed --> [*]
```

| Состояние \\ Событие | submit | update | timeout | complete |
| --- | --- | --- | --- | --- |
| **Draft** | -> Active [valid] | — (ошибка) | — (игнор) | — (ошибка) |
| **Active** | — (игнор) | -> Active | -> Failed [attempts>=3] | -> Done |
| **Done** | — (игнор) | — (игнор) | — (игнор) | — (игнор) |
| **Failed** | — (игнор) | — (игнор) | — (игнор) | — (игнор) |

## Сценарии

### Сценарий: Соблюдение инварианта при создании
- **Дано:** входные данные нарушают инвариант агрегата
- **Когда:** вызывается конструктор или фабричный метод
- **Тогда:** создание отклоняется до изменения состояния

## Открытые вопросы
- [?] Нужна ли защита от одновременной модификации через оптимистичную версию?
""",
    },
    "process": {
        "id": "process",
        "name": "Процессный / DFD / Data Pipeline",
        "paradigm": "procedural",
        "lifecycle": "iterative",
        "summary": "Потоки данных (DFD), диаграмма деятельности с дорожками (Activity), ER-схема и контракты входов/выходов.",
        "diagrams": ["dfd", "flowchart", "er"],
        "sample_context": {},
        "body": """# {{TITLE}}

## Цель и границы процесса
{{PURPOSE}}

## Потоки данных (DFD)
```mermaid
flowchart LR
    Ext["Источник данных"] --> P1(("1. Приём и валидация"))
    P1 -->|"очищенные записи"| P2(("2. Преобразование"))
    P1 -->|"ошибки"| S_Err[("Журнал ошибок")]
    P2 --> S_Main[("Основное хранилище")]
    S_Main --> Out["Потребитель"]
```

## Деятельность и ответственность (Activity)
```mermaid
flowchart TD
    subgraph Ingest["Приём"]
        A(["Старт"]) --> B["Чтение пакета"]
        B --> C{"Схема валидна?"}
    end
    subgraph Worker["Обработка"]
        C -->|"Да"| D["Нормализация"]
        D --> E["Запись результата"]
        C -->|"Нет"| F["Сохранение в quarantine"]
    end
    E --> Z((("Конец")))
    F --> Z
```

## Модель данных (ER)
```mermaid
erDiagram
    BATCH ||--o{ RECORD : contains
    BATCH {
        uuid id PK
        string status
        timestamp created_at
    }
    RECORD {
        uuid id PK
        uuid batch_id FK
        jsonb payload
    }
```

## Сценарии

### Сценарий: Частично некорректный пакет
- **Дано:** в пакете есть валидные и невалидные записи
- **Когда:** запускается конвейер обработки
- **Тогда:** валидные записи сохраняются, а ошибочные попадают в журнал без остановки потока

## Открытые вопросы
- [?] Какой размер батча и политика повторной обработки quarantine?
""",
    },
    "agent": {
        "id": "agent",
        "name": "Агенты / ИС / База знаний",
        "paradigm": "agentic",
        "lifecycle": "iterative",
        "summary": "Роли агентов, факты и правила (IF → THEN), протокол сообщений и контур обратной связи.",
        "diagrams": ["sequence", "flowchart"],
        "sample_context": {},
        "body": """# {{TITLE}}

## Цель системы
{{PURPOSE}}

## Факты, правила и объяснимость
| Тип | Описание | Источник / владелец |
| --- | --- | --- |
| **Факт** | Входящее событие, контекст и метка времени | Наблюдатель / API |
| **Правило** | `IF условие THEN действие` (отдельно от алгоритма) | База знаний / владелец |
| **Заключение** | Решение со ссылкой на факты и сработавшее правило | Машина вывода / агент |

## Протокол взаимодействия агентов
```mermaid
sequenceDiagram
    actor Human as Оператор
    participant Coord as Координатор
    participant Worker as Исполнитель
    participant KB as База знаний
    Human->>Coord: Цель и ограничения
    Coord->>KB: Запрос правил и контекста
    KB-->>Coord: Факты + правила
    Coord->>Worker: Подзадача + контракт ответа
    Worker-->>Coord: Вывод + объяснение (trace)
    Coord-->>Human: Результат на проверку
```

## Контур обратной связи
```mermaid
flowchart LR
    Run["Вывод агента"] --> Check{"Оценка / оператор"}
    Check -->|"Ошибка"| Fix["Уточнение правила / примера"]
    Fix --> Test["Проверка регрессии"]
    Test --> KB["Версионирование БЗ"]
    Check -->|"Принято"| Log["Журнал эпизодов"]
```

## Сценарии

### Сценарий: Объяснимость решения
- **Дано:** агент выдал заключение или тревогу
- **Когда:** оператор открывает карточку решения
- **Тогда:** видны исходные факты, сработавшее правило и уверенность

## Открытые вопросы
- [?] Какие действия требуют обязательного подтверждения человека (human-in-the-loop)?
""",
    },
    "rup": {
        "id": "rup",
        "name": "RUP / Архитектура C4 и Прецеденты",
        "paradigm": "architecture",
        "lifecycle": "rup",
        "summary": "Фаза и веха (LCO/LCA/IOC/PR), прецеденты (include/extend), C4 и развёртывание с точками отказа.",
        "diagrams": ["usecase", "c4", "deployment"],
        "sample_context": {},
        "body": """# {{TITLE}}

## Фаза и веха RUP
- **Цель:** {{PURPOSE}}
- **Фаза:** `Elaboration` *(Inception / Elaboration / Construction / Transition)*
- **Веха:** `LCA` *(LCO / LCA / IOC / PR)*
- **Критерий выхода:** работающий архитектурный каркас, проверенные главные риски.

## Диаграмма прецедентов
```mermaid
flowchart LR
    Actor(["Актёр"])
    subgraph SYS["Граница системы"]
        UC1(("Основной прецедент"))
        UC2(("Общий шаг"))
        UC3(("Критическое расширение"))
    end
    Actor --- UC1
    UC1 -.->|"«include»"| UC2
    UC3 -.->|"«extend»"| UC1
```

## Архитектура (C4 Container)
```mermaid
flowchart TB
    U(["Пользователь<br/>[Person]"])
    subgraph SYS["Система"]
        Web["Веб-интерфейс<br/>[SPA]"]
        API["API-сервис<br/>[HTTP/JSON]"]
        DB[("База данных<br/>[PostgreSQL]")]
    end
    U -->|"HTTPS"| Web
    Web -->|"REST"| API
    API -->|"SQL"| DB
```

## Развёртывание и точки отказа
```mermaid
flowchart LR
    subgraph N1["Сервер приложений (SPOF?)"]
        A1["«artifact» api-service"]
    end
    subgraph N2["Узел БД"]
        A2["«artifact» postgres"]
    end
    N1 -->|"TLS / TCP"| N2
```

## Сценарии

### Сценарий: Отказ внешнего узла
- **Дано:** зависимый узел временно недоступен
- **Когда:** поступает пользовательский запрос
- **Тогда:** система корректно деградирует и сохраняет наблюдаемость в журнале

## Открытые вопросы
- [?] Какие компоненты требуют резервирования до вехи `IOC`?
""",
    },
    "v_model": {
        "id": "v_model",
        "name": "V-Model / Критичные системы и трассировка",
        "paradigm": "safety",
        "lifecycle": "v_model",
        "summary": "Матрица трассировки «уровень ↔ тесты», инварианты, полная таблица «состояние × событие» и отказ.",
        "diagrams": ["state", "deployment"],
        "sample_context": {},
        "body": """# {{TITLE}}

## Назначение и границы безопасности
{{PURPOSE}}

## Матрица трассировки (V-Model)
| Уровень разработки | Артефакт | Уровень проверки | Тест / критерий |
| --- | --- | --- | --- |
| **Требования** | Эта спецификация | Приёмочные тесты | Сценарии ниже |
| **Архитектура** | Схема узлов / контракты | Интеграционные тесты | Проверка отказов и границ |
| **Детальный проект** | Матрица состояний | Модульные тесты | Покрытие каждой клетки |

## Инварианты
- Ни одно опасное действие не выполняется без проверки предусловия и аудита.
- В таблице «состояние × событие» не остаётся необъяснённых пустых клеток.

## Автомат состояний
```mermaid
stateDiagram-v2
    [*] --> Idle
    Idle --> Running : start [ready] / init()
    Running --> Degraded : fault / alert()
    Degraded --> Running : recover [healthy]
    Degraded --> SafeStop : escalate
    Running --> SafeStop : stop
    SafeStop --> [*]
```

| Состояние \\ Событие | start | fault | recover | stop | escalate |
| --- | --- | --- | --- | --- | --- |
| **Idle** | -> Running [ready] | — (ошибка) | — (игнор) | — (игнор) | — (игнор) |
| **Running** | — (игнор) | -> Degraded / alert() | — (игнор) | -> SafeStop | -> SafeStop |
| **Degraded** | — (игнор) | -> Degraded | -> Running [healthy] | -> SafeStop | -> SafeStop |
| **SafeStop** | — (запрет) | — (игнор) | — (игнор) | — (игнор) | — (игнор) |

## Сценарии

### Сценарий: Безопасная остановка при сбое
- **Дано:** система находится в состоянии `Running`
- **Когда:** возникает событие `fault` и затем `escalate`
- **Тогда:** система переходит в `SafeStop` с записью причины в неизменяемый журнал

## Открытые вопросы
- [?] Какие максимальные задержки перехода в `SafeStop` допустимы по SLA?
""",
    },
    "ui": {
        "id": "ui",
        "name": "UI / ЧМВ / Доступность",
        "paradigm": "ui",
        "lifecycle": "agile",
        "summary": "Состояния экрана, защита от опасных действий, доступность (контраст, клавиатура, DPI) и макеты.",
        "diagrams": ["state"],
        "sample_context": {},
        "body": """# {{TITLE}}

## Задача интерфейса и пользователь
- **Цель:** {{PURPOSE}}
- **Режим:** чётко разделять просмотр / черновик / опасное действие.

## Состояния экрана
```mermaid
stateDiagram-v2
    [*] --> Empty
    Empty --> Loading : fetch
    Loading --> Ready : ok
    Loading --> Error : fail
    Error --> Loading : retry
    Ready --> Confirming : dangerous_action
    Confirming --> Ready : cancel
    Confirming --> Saving : confirm
    Saving --> Ready : done / undo_toast
```

## Чек-лист ЧМВ и доступности
- [ ] Контраст обычного текста ≥ 4.5:1, крупного ≥ 3:1 (светлая и тёмная темы).
- [ ] Все действия доступны с клавиатуры (`Tab`, `Shift+Tab`, `Enter`, `Esc`).
- [ ] Опасные действия отделены визуально, диалог называет конкретный объект и последствие.
- [ ] Есть Undo/черновик и понятная обратная связь (без пустого «Вы уверены?»).
- [ ] Масштабирование `100%–200%` и узкий экран (`390px`) без горизонтальной прокрутки.

## Макеты и скриншоты
<!-- Вставьте скриншот через Ctrl/Cmd+V или кнопку загрузки изображения -->

## Сценарии

### Сценарий: Предотвращение случайного удаления
- **Дано:** пользователь нажал опасную кнопку на карточке объекта
- **Когда:** открывается диалог подтверждения
- **Тогда:** показаны имя объекта, последствие и явный глагол действия, `Esc` отменяет без изменений

## Открытые вопросы
- [?] Нужен ли экранный диктор (`aria-label`) для динамических статусов?
""",
    },
    "adr": {
        "id": "adr",
        "name": "ADR / RFC (Архитектурное решение)",
        "paradigm": "architecture",
        "lifecycle": "adr",
        "summary": "Вопрос, варианты с плюсами/минусами, решение, схема «было → стало» и последствия.",
        "diagrams": ["flowchart"],
        "sample_context": {},
        "body": """# {{TITLE}}

## Контекст и вопрос
{{PURPOSE}}

## Рассмотренные варианты
| Вариант | Плюсы | Минусы / риски |
| --- | --- | --- |
| **A (текущий)** | Нет затрат на внедрение | Не решает ключевую проблему |
| **B (выбранный)** | Проще поддержка и понятные границы | Нужна миграция |

## Принятое решение
```mermaid
flowchart LR
    subgraph Before["Было"]
        B1["Связанные модули"]
    end
    subgraph After["Стало"]
        A1["Контракт"] --> A2["Независимая реализация"]
    end
    Before -->|"миграция"| After
```

## Последствия
- Что упрощается:
- Что усложняется / какие компромиссы приняты:

## Открытые вопросы
- [?] По какому критерию мы пересмотрим это решение через квартал?
""",
    },
}


def list_spec_templates() -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for tpl in SPEC_TEMPLATES.values():
        result.append(
            {
                "id": tpl["id"],
                "name": tpl["name"],
                "paradigm": tpl["paradigm"],
                "lifecycle": tpl["lifecycle"],
                "summary": tpl["summary"],
                "diagrams": list(tpl["diagrams"]),
                "sample_context": dict(tpl.get("sample_context") or {}),
            }
        )
    return result


def get_spec_template(
    template_id: str = "feature",
    title: str | None = None,
    purpose: str | None = None,
    extra_frontmatter: Mapping[str, Any] | None = None,
) -> str:
    key = (template_id or "feature").strip().lower()
    tpl = SPEC_TEMPLATES.get(key)
    if tpl is None:
        available = ", ".join(SPEC_TEMPLATES)
        raise TemplateError(f"Unknown spec template '{template_id}'. Available: {available}.")
    resolved_title = (title or tpl["name"]).strip()
    resolved_purpose = (purpose or tpl["summary"]).strip()
    fm: dict[str, Any] = {
        "spec_format": "relator-spec/v1",
        "template": tpl["id"],
        "paradigm": tpl["paradigm"],
        "lifecycle": tpl["lifecycle"],
        "title": resolved_title,
        "purpose": resolved_purpose,
    }
    if extra_frontmatter:
        for k, v in extra_frontmatter.items():
            fm[k] = v
    body = tpl["body"].replace("{{TITLE}}", resolved_title).replace("{{PURPOSE}}", resolved_purpose)
    return dump_frontmatter(fm) + "\n" + body.lstrip()
