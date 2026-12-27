from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any

from .spec import (
    CompiledSpec,
    _IMAGE_RE,
    _restore_markdown_code,
    _shield_markdown_code,
    compile_spec,
    dump_frontmatter,
    get_spec_template,
    parse_frontmatter,
    parse_spec_document,
)
from .uml import _MERMAID_HEADER_RE

MANAGED_START = "<!-- relator-spec:start -->"
MANAGED_END = "<!-- relator-spec:end -->"
WORKSPACE_SCHEMA = "relator-spec-workspace/v1"
CONFIG_FILENAME = "spec.config.json"
IGNORED_SPEC_FILES = frozenset({"README.md", "AGENT-GUIDE.md"})

_CYR_TO_LAT: dict[str, str] = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}


def slugify_spec_name(name: str) -> str:
    raw = str(name or "").strip().lower()
    translit = "".join(_CYR_TO_LAT.get(ch, ch) for ch in raw)
    slug = re.sub(r"[^a-z0-9]+", "-", translit).strip("-")
    slug = re.sub(r"-{2,}", "-", slug)
    return slug[:80].strip("-") or "spec"


def normalize_spec_sha256(text: str) -> str:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def spec_content_sha256(raw_text: str) -> str:
    """Хэш содержимого спецификации без служебного поля ``synced_sha``.

    Позволяет сравнивать локальную спеку с ``synced_sha`` из frontmatter:
    запись самого ``synced_sha`` (как и переводы строк CRLF/CR) хэш не меняет.
    """
    # Приводим переводы строк к LF до разбора: иначе body.lstrip("\n") оставлял
    # бы ведущий "\r" у CRLF-файлов и хэш зависел бы от формата перевода строк.
    text = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    fm, body = parse_frontmatter(text)
    fm_clean = {key: value for key, value in fm.items() if key != "synced_sha"}
    if fm_clean:
        canonical = dump_frontmatter(fm_clean) + "\n" + body.lstrip("\n")
    else:
        canonical = body.lstrip("\n")
    return normalize_spec_sha256(canonical)


def _find_git_root(start: Path) -> Path | None:
    cur = start.resolve()
    for candidate in (cur, *cur.parents):
        if (candidate / ".git").exists():
            return candidate
    return None


def find_spec_dir(root: Path, explicit: str | None = None) -> Path:
    base = root.resolve()
    if explicit:
        p = Path(explicit).expanduser()
        return p.resolve() if p.is_absolute() else (base / p).resolve()
    git_root = _find_git_root(base)
    stop_at = git_root if git_root is not None else base
    cur = base
    while True:
        if (cur / "specs" / CONFIG_FILENAME).is_file():
            return (cur / "specs").resolve()
        halvo_cfg = cur / ".halvo" / "specs.json"
        if halvo_cfg.is_file():
            try:
                data = json.loads(halvo_cfg.read_text(encoding="utf-8"))
                cfg_dir = data.get("spec_dir") if isinstance(data, dict) else None
                if isinstance(cfg_dir, str) and cfg_dir.strip():
                    p = Path(cfg_dir.strip())
                    return p.resolve() if p.is_absolute() else (cur / p).resolve()
            except (OSError, json.JSONDecodeError):
                pass
        if cur == stop_at or cur.parent == cur:
            break
        cur = cur.parent
    return (base / "specs").resolve()


def resolve_spec_target_path(
    target: str,
    *,
    root: Path | None = None,
    spec_dir: str | None = None,
    for_new: bool = False,
) -> Path:
    base = (root or Path.cwd()).resolve()
    raw = str(target or "").strip()
    if "/" in raw or "\\" in raw or raw.endswith(".md"):
        p = Path(raw).expanduser()
        return p if p.is_absolute() else (base / p)
    sdir = find_spec_dir(base, spec_dir)
    slug = slugify_spec_name(raw)
    if for_new:
        return sdir / f"{slug}.md"
    exact = sdir / f"{raw}.md"
    if exact.is_file():
        return exact
    slug_path = sdir / f"{slug}.md"
    if slug_path.is_file():
        return slug_path
    archive_dir = sdir / "archive"
    if archive_dir.is_dir():
        for cand in sorted(archive_dir.glob("*.md")):
            if cand.stem == raw or cand.stem == slug or cand.stem.endswith(f"-{slug}"):
                return cand
    return slug_path


def _upsert_managed_block(path: Path, block_body: str) -> str:
    managed = f"{MANAGED_START}\n{block_body.rstrip()}\n{MANAGED_END}\n"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(managed, encoding="utf-8")
        return "created"
    existing = path.read_text(encoding="utf-8")
    pattern = re.compile(
        rf"{re.escape(MANAGED_START)}.*?{re.escape(MANAGED_END)}\r?\n?",
        re.DOTALL,
    )
    if pattern.search(existing):
        updated = pattern.sub(managed, existing, count=1)
    else:
        sep = "\n\n" if existing.strip() else ""
        updated = existing.rstrip() + sep + managed
    if updated == existing:
        return "unchanged"
    path.write_text(updated, encoding="utf-8")
    return "updated"


def _agent_rules_body(spec_dir_rel: str, *, halvo_mode: bool) -> str:
    cli_bin = "halvo spec" if halvo_mode else "relator spec"
    sync_line = (
        f"\n- Синхронизация с командой/Halvo: `{cli_bin} status` и `{cli_bin} sync` (автоматически подтягивает и пушит `.md`, `assets/` и `.relator-context.json`)."
        if halvo_mode
        else ""
    )
    return f"""## Спецификации (`relator-spec/v1`)

Этот проект использует единый формат спецификаций **Relator Spec v1** вместо OpenSpec.
Все спецификации лежат в `{spec_dir_rel}/<slug>.md` (архив: `{spec_dir_rel}/archive/`, картинки: `{spec_dir_rel}/assets/`).

- Создать новую спеку: `{cli_bin} new <slug> --template <feature|oop|process|agent|rup|v_model|ui|adr> --title "Название"`
- Проверить все спеки: `{cli_bin} validate --all`
- Посмотреть статус и список: `{cli_bin} status` и `{cli_bin} view <slug>`
- Перенести в архив после релиза: `{cli_bin} archive <slug>`{sync_line}

Правила оформления:
1. Один `.md`-файл с YAML frontmatter (`spec_format: relator-spec/v1`, `title`, `paradigm`, `lifecycle`, `question`, `audience`, `scope`, `out_of_scope`).
2. Используйте ` ```mermaid ` для UML/схем (sequence, class, state, er, flowchart, dfd, usecase, component, deployment, c4).
3. Сценарии пишите через `### Сценарий: ...` с `- **Дано:**`, `- **Когда:**`, `- **Тогда:**`. Открытые вопросы — `- [?] ...`.
4. При использовании Relator-плейсхолдеров (`[[UML.*]]`, `[[TABLE.*]]`, `[[TREE.*]]`, `%%len=...%%`) кладите данные рядом в `<slug>.relator-context.json`.
"""


def _write_agent_file(path: Path, content: str, *, force: bool, created: list[str], updated: list[str]) -> None:
    if path.exists() and not force:
        return
    existed = path.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content.rstrip() + "\n", encoding="utf-8")
    (updated if existed else created).append(str(path))


def init_spec_workspace(
    root: Path,
    *,
    spec_dir: str = "specs",
    default_template: str = "feature",
    agents: Sequence[str] = ("all",),
    halvo_mode: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    base = root.resolve()
    sdir = find_spec_dir(base, spec_dir)
    try:
        spec_dir_rel = sdir.relative_to(base).as_posix()
    except ValueError:
        spec_dir_rel = sdir.as_posix()

    created: list[str] = []
    updated: list[str] = []

    for sub in (sdir, sdir / "archive", sdir / "assets"):
        if not sub.exists():
            sub.mkdir(parents=True, exist_ok=True)
            created.append(str(sub))

    cfg_path = sdir / CONFIG_FILENAME
    cfg_payload = {
        "schema": WORKSPACE_SCHEMA,
        "spec_dir": spec_dir_rel,
        "default_template": default_template,
        "halvo_mode": halvo_mode,
    }
    if not cfg_path.exists() or force:
        existed = cfg_path.exists()
        cfg_path.write_text(json.dumps(cfg_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (updated if existed else created).append(str(cfg_path))

    cli_bin = "halvo spec" if halvo_mode else "relator spec"
    readme_text = f"""# Спецификации (`relator-spec/v1`)

Этот каталог хранит спецификации проекта в универсальном формате **Relator Spec v1** (совместим с Obsidian, Git, UML/Mermaid и { "Halvo" if halvo_mode else "Relator CLI" }).

## Быстрые команды

```bash
{cli_bin} new auth-refresh --template feature --title "Обновление токенов"
{cli_bin} validate --all
{cli_bin} status
{cli_bin} view auth-refresh
{cli_bin} archive auth-refresh
{"halvo spec sync" if halvo_mode else "relator spec build specs/auth-refresh.md -o dist/auth-refresh.md"}
```

## Структура

- `*.md` — активные спецификации (один файл = одна спека).
- `*.relator-context.json` — опциональный JSON-контекст для плейсхолдеров `[[UML.*]]`, `[[TABLE.*]]`, `[[TREE.*]]`, `%%len=...%%`.
- `assets/` — локальные изображения и скриншоты.
- `archive/` — архивные спецификации.
"""
    _write_agent_file(sdir / "README.md", readme_text, force=force, created=created, updated=updated)

    normalized_agents = {a.strip().lower() for a in agents if a and a.strip()}
    if not normalized_agents or "all" in normalized_agents:
        selected = {"claude", "opencode", "codex", "cursor", "lorne", "dsh"}
    else:
        selected = normalized_agents

    rules_body = _agent_rules_body(spec_dir_rel, halvo_mode=halvo_mode)
    agents_md = base / "AGENTS.md"
    status = _upsert_managed_block(agents_md, rules_body)
    if status == "created":
        created.append(str(agents_md))
    elif status == "updated":
        updated.append(str(agents_md))

    claude_md = base / "CLAUDE.md"
    if "claude" in selected or claude_md.exists():
        c_status = _upsert_managed_block(claude_md, rules_body)
        if c_status == "created":
            created.append(str(claude_md))
        elif c_status == "updated":
            updated.append(str(claude_md))

    cmd_new = f"""---
description: Создать новую спецификацию relator-spec/v1 по задаче
---
Создай спецификацию по запросу: $ARGUMENTS

1. Выбери подходящий шаблон (`feature`, `oop`, `process`, `agent`, `rup`, `v_model`, `ui`, `adr`).
2. Выполни `{cli_bin} new <slug> --template <tpl> --title "<название>"`.
3. Заполни цель/триаду модели (вопрос, читатель, границы), Mermaid UML-диаграммы, сценарии `### Сценарий:` (`Дано/Когда/Тогда`) и открытые вопросы `- [?]`.
4. Проверь через `{cli_bin} validate {spec_dir_rel}/<slug>.md`."""
    cmd_validate = f"""---
description: Проверить все спецификации relator-spec/v1
---
Выполни `{cli_bin} validate --all` и исправь все найденные ошибки (frontmatter, битые картинки, пустые/некорректные Mermaid-блоки, неразрешённые плейсхолдеры)."""
    cmd_sync = f"""---
description: Синхронизировать локальные спецификации {"с Halvo" if halvo_mode else "и проверить статус"}
---
{"Выполни `halvo spec status`, затем `halvo spec sync` (или сначала `--dry-run`, если есть конфликты)." if halvo_mode else "Выполни `relator spec status` и `relator spec validate --all`."}"""

    if "claude" in selected:
        _write_agent_file(base / ".claude" / "commands" / "spec-new.md", cmd_new, force=force, created=created, updated=updated)
        _write_agent_file(base / ".claude" / "commands" / "spec-validate.md", cmd_validate, force=force, created=created, updated=updated)
        _write_agent_file(base / ".claude" / "commands" / "spec-sync.md", cmd_sync, force=force, created=created, updated=updated)

    if "opencode" in selected:
        _write_agent_file(base / ".opencode" / "commands" / "spec-new.md", cmd_new, force=force, created=created, updated=updated)
        _write_agent_file(base / ".opencode" / "commands" / "spec-sync.md", cmd_sync, force=force, created=created, updated=updated)

    if "codex" in selected:
        codex_skill = f"""---
name: relator-spec
description: Создание, валидация и синхронизация спецификаций в формате relator-spec/v1 вместо OpenSpec.
---
{rules_body}
"""
        _write_agent_file(base / ".codex" / "skills" / "relator-spec" / "SKILL.md", codex_skill, force=force, created=created, updated=updated)

    if "cursor" in selected:
        cursor_rule = f"""---
description: Правила ведения спецификаций relator-spec/v1 ({spec_dir_rel}/)
globs: "{spec_dir_rel}/**/*.md"
alwaysApply: false
---
{rules_body}
"""
        _write_agent_file(base / ".cursor" / "rules" / "relator-spec.mdc", cursor_rule, force=force, created=created, updated=updated)

    if "lorne" in selected:
        _write_agent_file(base / ".lorne" / "rules" / "relator-spec.md", rules_body, force=force, created=created, updated=updated)

    if "dsh" in selected:
        _write_agent_file(sdir / "AGENT-GUIDE.md", f"# Руководство для агентов (Relator Spec v1)\n\n{rules_body}", force=force, created=created, updated=updated)

    return {
        "root": str(base),
        "spec_dir": str(sdir),
        "config_path": str(cfg_path),
        "created": created,
        "updated": updated,
        "agents": sorted(selected),
        "halvo_mode": halvo_mode,
    }


def _collect_spec_files(sdir: Path, *, include_archived: bool = False) -> list[tuple[Path, bool]]:
    entries: list[tuple[Path, bool]] = []
    if sdir.is_dir():
        for p in sorted(sdir.glob("*.md")):
            if p.name in IGNORED_SPEC_FILES:
                continue
            entries.append((p, False))
        if include_archived:
            arch = sdir / "archive"
            if arch.is_dir():
                for p in sorted(arch.glob("*.md")):
                    if p.name in IGNORED_SPEC_FILES:
                        continue
                    entries.append((p, True))
    return entries


def validate_spec_file(path: Path, *, strict: bool = False) -> dict[str, Any]:
    file_path = path.resolve()
    if not file_path.is_file():
        return {
            "ok": False,
            "path": str(file_path),
            "slug": file_path.stem,
            "errors": [f"Файл не найден: {file_path}"],
            "warnings": [],
            "stats": {},
        }

    return _validate_compiled(file_path, compile_spec(file_path, strict=False), strict=strict)


def _validate_compiled(file_path: Path, compiled: CompiledSpec, *, strict: bool) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    fm = compiled.frontmatter
    parsed = compiled.parsed

    spec_format = str(fm.get("spec_format") or "").strip()
    if not fm or not spec_format.startswith("relator-spec"):
        msg = "Отсутствует frontmatter `spec_format: relator-spec/v1`"
        (errors if strict else warnings).append(msg)

    if not parsed.title.strip():
        errors.append("Отсутствует заголовок спецификации (`title` во frontmatter или `# H1`)")

    for img in parsed.images:
        if img.get("is_local") and img.get("exists") is False:
            errors.append(f"Локальное изображение не найдено: {img['src']}")

    for w in compiled.warnings:
        if w.startswith("Локальное изображение не найдено:"):
            continue
        if strict and any(tok in w for tok in (
            "Ошибка контекста", "Неполный сценарий", "Не задан ключ", "Не заполнен слот", "Unclosed", "Unknown"
        )):
            errors.append(w)
        else:
            warnings.append(w)

    for diag in parsed.diagrams:
        if diag.get("lang") == "mermaid":
            code = str(diag.get("code") or "").strip()
            line_no = diag.get("line", 0)
            if not code:
                errors.append(f"Пустой блок ```mermaid (строка {line_no})")
            elif not _MERMAID_HEADER_RE.search(code):
                errors.append(f"Нераспознанный заголовок диаграммы Mermaid (строка {line_no})")

    template_id = str(fm.get("template") or "").strip().lower()
    if len(parsed.scenarios) == 0 and template_id != "adr":
        warnings.append("Нет ни одного сценария `### Сценарий:` (Дано/Когда/Тогда)")

    if parsed.questions:
        warnings.append(f"Открытых вопросов: {len(parsed.questions)} (блокируют приёмку)")

    if "— (не задано)" in _shield_markdown_code(compiled.rendered_markdown)[0]:
        msg = "В матрице состояний есть незаполненные ячейки `— (не задано)`"
        (errors if strict else warnings).append(msg)

    return {
        "ok": len(errors) == 0,
        "path": str(file_path),
        "slug": file_path.stem,
        "errors": errors,
        "warnings": warnings,
        "stats": {
            "scenarios": len(parsed.scenarios),
            "questions": len(parsed.questions),
            "diagrams": len(parsed.diagrams),
            "images": len(parsed.images),
            "placeholders": len(parsed.placeholders),
            "is_relator": compiled.is_relator,
        },
    }


def validate_workspace(root: Path, *, spec_dir: str | None = None, strict: bool = False) -> dict[str, Any]:
    sdir = find_spec_dir(root, spec_dir)
    files = _collect_spec_files(sdir, include_archived=False)
    results = [validate_spec_file(p, strict=strict) for p, _ in files]
    return {
        "ok": all(r["ok"] for r in results),
        "spec_dir": str(sdir),
        "total": len(results),
        "failed": sum(1 for r in results if not r["ok"]),
        "warnings_total": sum(len(r["warnings"]) for r in results),
        "results": results,
    }


def discover_local_specs(
    root: Path,
    *,
    spec_dir: str | None = None,
    include_archived: bool = False,
) -> list[dict[str, Any]]:
    base = root.resolve()
    sdir = find_spec_dir(base, spec_dir)
    items: list[dict[str, Any]] = []
    for p, archived in _collect_spec_files(sdir, include_archived=include_archived):
        compiled = compile_spec(p, strict=False)
        raw_text = compiled.source
        fm = compiled.frontmatter
        parsed = compiled.parsed
        ctx_path = p.with_name(f"{p.stem}.relator-context.json")
        if isinstance(fm.get("context_file"), str) and fm["context_file"].strip():
            cand = p.parent / fm["context_file"].strip()
            if cand.is_file():
                ctx_path = cand
        validation = _validate_compiled(p, compiled, strict=False)
        try:
            rel_path = p.relative_to(base).as_posix()
        except ValueError:
            rel_path = p.as_posix()
        items.append(
            {
                "slug": p.stem,
                "path": str(p),
                "rel_path": rel_path,
                "archived": archived,
                "title": parsed.title or p.stem,
                "purpose": parsed.purpose,
                "paradigm": parsed.paradigm,
                "lifecycle": parsed.lifecycle,
                "status": str(fm.get("status") or ("archived" if archived else "draft")),
                "halvo_spec": str(fm["halvo_spec"]).strip() if fm.get("halvo_spec") else None,
                "version": fm.get("version"),
                "synced_sha": str(fm["synced_sha"]).strip() if fm.get("synced_sha") else None,
                "task": str(fm["task"]).strip() if fm.get("task") else None,
                "scenarios_count": len(parsed.scenarios),
                "questions_count": len(parsed.questions),
                "diagrams_count": len(parsed.diagrams),
                "images_count": len(parsed.images),
                "has_context": ctx_path.is_file(),
                "context_path": str(ctx_path) if ctx_path.is_file() else None,
                "sha256": normalize_spec_sha256(raw_text),
                "content_sha256": spec_content_sha256(raw_text),
                "warnings": validation["warnings"],
                "errors_count": len(validation["errors"]),
                "is_relator": compiled.is_relator,
            }
        )
    return items


def _rewrite_relative_assets_for_archive(body: str) -> str:
    shielded, saved = _shield_markdown_code(body)

    def _repl(match: re.Match[str]) -> str:
        alt, src = match.group(1), match.group(2)
        if src.startswith("./assets/"):
            return f"![{alt}](../assets/{src[len('./assets/'):]})"
        if src.startswith("assets/"):
            return f"![{alt}](../assets/{src[len('assets/'):]})"
        return match.group(0)

    updated = _IMAGE_RE.sub(_repl, shielded)
    return _restore_markdown_code(updated, saved)


def _resolve_context_inside(base_dir: Path, raw: Any) -> Path | None:
    """Вернуть путь к существующему файлу контекста внутри ``base_dir`` или ``None``."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        candidate = (base_dir / raw.strip()).resolve()
        candidate.relative_to(base_dir)
    except (ValueError, OSError, RuntimeError):
        return None
    return candidate if candidate.is_file() else None


def archive_spec_file(
    path: Path,
    *,
    spec_dir: Path | None = None,
    date_prefix: str | None = None,
) -> dict[str, Any]:
    src = path.resolve()
    if not src.is_file():
        raise FileNotFoundError(f"Спецификация не найдена: {src}")
    sdir = spec_dir.resolve() if spec_dir else src.parent
    archive_dir = sdir / "archive"
    archive_dir.mkdir(parents=True, exist_ok=True)
    stamp = date_prefix or date.today().isoformat()
    dest = archive_dir / f"{stamp}-{src.name}"

    raw_text = src.read_text(encoding="utf-8")
    fm, body = parse_frontmatter(raw_text)
    fm["status"] = "archived"
    fm["archived_at"] = stamp
    warnings: list[str] = []

    # Контекст спецификации: sidecar <stem>.relator-context.json и/или кастомный
    # context_file из frontmatter. Кастомный файл переносим, только если он лежит
    # внутри каталога спецификации (защита от path traversal).
    sidecar_src = src.with_name(f"{src.stem}.relator-context.json")
    sidecar_dest = archive_dir / f"{stamp}-{sidecar_src.name}"
    custom_src: Path | None = None
    custom_raw = fm.get("context_file")
    if isinstance(custom_raw, str) and custom_raw.strip():
        candidate = _resolve_context_inside(src.parent, custom_raw)
        if candidate is not None and candidate == src:
            candidate = None
        if candidate is None:
            warnings.append(f"context_file не перенесён (не найден или вне каталога спецификации): {custom_raw}")
        elif candidate == sidecar_src:
            # Файл уже переносится как sidecar — обновляем только ссылку во frontmatter.
            if sidecar_src.is_file():
                fm["context_file"] = sidecar_dest.name
        else:
            custom_src = candidate
            fm["context_file"] = f"{stamp}-{custom_src.name}"

    moved_contexts: list[str] = []
    new_body = _rewrite_relative_assets_for_archive(body)
    dest.write_text(dump_frontmatter(fm) + "\n" + new_body.lstrip(), encoding="utf-8")
    src.unlink()

    if sidecar_src.is_file():
        sidecar_dest.write_bytes(sidecar_src.read_bytes())
        sidecar_src.unlink()
        moved_contexts.append(str(sidecar_dest))
    if custom_src is not None and custom_src.is_file():
        custom_dest = archive_dir / f"{stamp}-{custom_src.name}"
        custom_dest.write_bytes(custom_src.read_bytes())
        custom_src.unlink()
        moved_contexts.append(str(custom_dest))

    return {
        "ok": True,
        "slug": src.stem,
        "from": str(src),
        "to": str(dest),
        "context_to": moved_contexts[0] if moved_contexts else None,
        "context_files": moved_contexts,
        "warnings": warnings,
    }


def _convert_openspec_text(text: str) -> str:
    lines = text.splitlines()
    out: list[str] = []
    i = 0
    in_fence = False
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if stripped.startswith(("```", "~~~")):
            in_fence = not in_fence
            out.append(line)
            i += 1
            continue
        if in_fence:
            out.append(line)
            i += 1
            continue
        if re.match(r"^##\s+(?:ADDED|MODIFIED|REMOVED|RENAMED)\s+Requirements\b", stripped, re.IGNORECASE):
            out.append("## Требования")
            i += 1
            continue
        m_sc = re.match(r"^#{3,4}\s+Scenario\s*:\s*(.+)$", stripped, re.IGNORECASE)
        if m_sc:
            out.append(f"### Сценарий: {m_sc.group(1).strip()}")
            i += 1
            continue
        m_gwt = re.match(r"^-\s+\*{0,2}(GIVEN|WHEN|THEN|AND)\*{0,2}\s*(.*)$", stripped, re.IGNORECASE)
        if m_gwt:
            kw = m_gwt.group(1).upper()
            rest = m_gwt.group(2).strip().lstrip(":").strip()
            ru_map = {"GIVEN": "Дано", "WHEN": "Когда", "THEN": "Тогда", "AND": "И"}
            if kw == "AND":
                out.append(f"  - {rest}")
            else:
                out.append(f"- **{ru_map[kw]}:** {rest}")
            i += 1
            continue
        out.append(line)
        i += 1
    return "\n".join(out).strip()


def migrate_openspec_dir(
    openspec_dir: Path,
    *,
    out_dir: Path,
    dry_run: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    src_root = openspec_dir.resolve()
    target_dir = out_dir.resolve()
    migrated: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []

    candidates: list[tuple[str, Path, bool]] = []
    changes_dir = src_root / "changes"
    if changes_dir.is_dir():
        for child in sorted(changes_dir.iterdir()):
            if child.is_dir() and child.name != "archive":
                candidates.append((slugify_spec_name(child.name), child, True))
    specs_dir = src_root / "specs"
    if specs_dir.is_dir():
        for child in sorted(specs_dir.iterdir()):
            if child.is_dir():
                candidates.append((slugify_spec_name(child.name), child, False))

    if not candidates:
        return {
            "migrated": [],
            "skipped": [{"path": str(src_root), "reason": "No OpenSpec changes/ or specs/ found"}],
            "dry_run": dry_run,
            "force": force,
            "out_dir": str(target_dir),
        }

    if not dry_run:
        target_dir.mkdir(parents=True, exist_ok=True)

    for slug, folder, is_change in candidates:
        out_path = target_dir / f"{slug}.md"
        if out_path.exists() and not force:
            skipped.append({"path": str(folder), "reason": f"Target already exists: {out_path}"})
            continue

        parts: list[str] = []
        title = slug.replace("-", " ").capitalize()
        purpose = ""
        if is_change:
            prop = folder / "proposal.md"
            design = folder / "design.md"
            tasks = folder / "tasks.md"
            if prop.is_file():
                p_text = prop.read_text(encoding="utf-8").strip()
                m_h1 = re.search(r"^#\s+(.+)$", p_text, re.MULTILINE)
                if m_h1:
                    title = m_h1.group(1).strip()
                m_why = re.search(r"^##\s+(?:Why|Purpose|Цель)\s*\n+(.+?)(?:\n##|\Z)", p_text, re.MULTILINE | re.DOTALL | re.IGNORECASE)
                if m_why:
                    purpose = " ".join(m_why.group(1).strip().splitlines())[:240]
                parts.append(_convert_openspec_text(p_text))
            if design.is_file():
                parts.append(_convert_openspec_text(design.read_text(encoding="utf-8").strip()))
            nested_specs = sorted((folder / "specs").glob("*/spec.md")) if (folder / "specs").is_dir() else []
            for sp in nested_specs:
                parts.append(_convert_openspec_text(sp.read_text(encoding="utf-8").strip()))
            if tasks.is_file():
                parts.append("## Задачи (перенесено из tasks.md)\n\n" + tasks.read_text(encoding="utf-8").strip())
        else:
            sp = folder / "spec.md"
            if sp.is_file():
                s_text = sp.read_text(encoding="utf-8").strip()
                m_h1 = re.search(r"^#\s+(.+)$", s_text, re.MULTILINE)
                if m_h1:
                    title = m_h1.group(1).strip()
                parts.append(_convert_openspec_text(s_text))
        if not parts:
            skipped.append({"path": str(folder), "reason": "No markdown files found"})
            continue

        fm = {
            "spec_format": "relator-spec/v1",
            "template": "feature",
            "paradigm": "agnostic",
            "lifecycle": "agile",
            "title": title,
            "purpose": purpose or f"Мигрировано из OpenSpec ({folder.name})",
            "migrated_from": "openspec",
        }
        combined = dump_frontmatter(fm) + "\n" + "\n\n---\n\n".join(parts).strip() + "\n"
        if not dry_run:
            out_path.write_text(combined, encoding="utf-8")
        parsed = parse_spec_document(combined)
        migrated.append(
            {
                "slug": slug,
                "source_dir": str(folder),
                "output_path": str(out_path),
                "scenarios_count": len(parsed.scenarios),
                "questions_count": len(parsed.questions),
            }
        )

    return {"migrated": migrated, "skipped": skipped, "dry_run": dry_run, "force": force, "out_dir": str(target_dir)}
