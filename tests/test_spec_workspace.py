from __future__ import annotations

import hashlib
import io
import json
import sys
from pathlib import Path

import relator
from relator import (
    archive_spec_file,
    cli,
    compile_spec,
    discover_local_specs,
    dump_frontmatter,
    get_spec_template,
    init_spec_workspace,
    migrate_openspec_dir,
    parse_frontmatter,
    slugify_spec_name,
    spec_content_sha256,
    validate_spec_file,
    validate_workspace,
)
from relator.spec_workspace import MANAGED_END, MANAGED_START, normalize_spec_sha256


def test_slugify_cyrillic_and_punctuation() -> None:
    assert slugify_spec_name("Обновление Токенов v2!") == "obnovlenie-tokenov-v2"
    assert slugify_spec_name("   ---   ") == "spec"


def test_init_spec_workspace_idempotent(tmp_path: Path) -> None:
    first = init_spec_workspace(tmp_path, agents=("all",), halvo_mode=True)
    assert (tmp_path / "specs" / "spec.config.json").is_file()
    assert (tmp_path / "specs" / "archive").is_dir()
    assert (tmp_path / "specs" / "assets").is_dir()
    assert (tmp_path / "AGENTS.md").is_file()
    assert (tmp_path / "CLAUDE.md").is_file()
    assert (tmp_path / ".claude" / "commands" / "spec-new.md").is_file()
    assert (tmp_path / ".opencode" / "commands" / "spec-sync.md").is_file()
    assert (tmp_path / ".codex" / "skills" / "relator-spec" / "SKILL.md").is_file()
    assert (tmp_path / ".cursor" / "rules" / "relator-spec.mdc").is_file()
    assert (tmp_path / ".lorne" / "rules" / "relator-spec.md").is_file()
    assert (tmp_path / "specs" / "AGENT-GUIDE.md").is_file()
    assert first["halvo_mode"] is True

    # User content outside managed block must survive re-run
    agents_md = tmp_path / "AGENTS.md"
    agents_md.write_text("# Custom Header\n\n" + agents_md.read_text(encoding="utf-8") + "\n# Footer\n", encoding="utf-8")
    init_spec_workspace(tmp_path, agents=("claude",), halvo_mode=True)
    updated_text = agents_md.read_text(encoding="utf-8")
    assert "# Custom Header" in updated_text and "# Footer" in updated_text
    assert updated_text.count("<!-- relator-spec:start -->") == 1


def test_discover_validate_and_archive(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    init_spec_workspace(tmp_path, agents=("claude",), halvo_mode=False)
    assert cli.main(["spec", "new", "auth-flow", "--template", "oop", "--title", "Авторизация"]) == 0
    spec_path = tmp_path / "specs" / "auth-flow.md"
    assert spec_path.is_file()

    # Valid template passes non-strict validation
    res = validate_spec_file(spec_path, strict=False)
    assert res["ok"] is True

    # Broken local image and invalid mermaid fail validation
    bad_path = tmp_path / "specs" / "broken.md"
    bad_path.write_text(
        "---\nspec_format: relator-spec/v1\ntitle: Broken\n---\n# Broken\n\n![x](./assets/missing.png)\n\n```mermaid\nnotADiagram x\n```\n\n[[MISSING_KEY]]\n",
        encoding="utf-8",
    )
    bad_res = validate_spec_file(bad_path, strict=True)
    assert bad_res["ok"] is False
    assert any("missing.png" in e for e in bad_res["errors"])
    assert any("Mermaid" in e for e in bad_res["errors"])
    assert any("MISSING_KEY" in e for e in bad_res["errors"])

    ws = validate_workspace(tmp_path, strict=False)
    assert ws["total"] == 2 and ws["failed"] == 1

    # Add asset link & sidecar context then archive
    (tmp_path / "specs" / "assets" / "shot.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    spec_path.write_text(spec_path.read_text(encoding="utf-8") + "\n![shot](./assets/shot.png)\n", encoding="utf-8")
    spec_path.with_name("auth-flow.relator-context.json").write_text('{"k": 1}\n', encoding="utf-8")

    arch = archive_spec_file(spec_path, spec_dir=tmp_path / "specs", date_prefix="2026-12-26")
    arch_md = Path(arch["to"])
    assert arch_md.is_file() and not spec_path.exists()
    assert arch["context_to"] and Path(arch["context_to"]).is_file()
    content = arch_md.read_text(encoding="utf-8")
    assert "status: archived" in content
    assert "![shot](../assets/shot.png)" in content

    listed_active = discover_local_specs(tmp_path, include_archived=False)
    listed_all = discover_local_specs(tmp_path, include_archived=True)
    assert [s["slug"] for s in listed_active] == ["broken"]
    assert any(s["archived"] and s["slug"] == "2026-12-26-auth-flow" for s in listed_all)


def test_migrate_openspec_dir(tmp_path: Path) -> None:
    os_dir = tmp_path / "openspec"
    chg = os_dir / "changes" / "add-refunds"
    (chg / "specs" / "refunds").mkdir(parents=True)
    (chg / "proposal.md").write_text("# Refund flow\n\n## Why\nPrevent duplicate refunds.\n", encoding="utf-8")
    (chg / "design.md").write_text("## Architecture\nUse idempotency keys.\n", encoding="utf-8")
    (chg / "specs" / "refunds" / "spec.md").write_text(
        "## ADDED Requirements\n### Requirement: Idempotency\n#### Scenario: Repeat call\n- **GIVEN** refund exists\n- **WHEN** client retries\n- **THEN** return same id\n",
        encoding="utf-8",
    )
    (chg / "tasks.md").write_text("- [ ] Add DB unique key\n", encoding="utf-8")

    out_dir = tmp_path / "specs"
    dry = migrate_openspec_dir(os_dir, out_dir=out_dir, dry_run=True)
    assert len(dry["migrated"]) == 1 and not (out_dir / "add-refunds.md").exists()

    real = migrate_openspec_dir(os_dir, out_dir=out_dir, dry_run=False)
    assert len(real["migrated"]) == 1
    assert real["migrated"][0]["scenarios_count"] == 1
    md = (out_dir / "add-refunds.md").read_text(encoding="utf-8")
    assert "spec_format: relator-spec/v1" in md
    assert "## Требования" in md
    assert "### Сценарий: Repeat call" in md
    assert "- **Дано:** refund exists" in md
    assert "migrated_from: openspec" in md


def test_cli_workspace_commands(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    assert cli.main(["spec", "init-repo", "--json"]) == 0
    capsys.readouterr()
    assert cli.main(["spec", "new", "billing", "--template", "feature", "--title", "Биллинг", "--with-context"]) == 0
    capsys.readouterr()
    assert (tmp_path / "specs" / "billing.relator-context.json").is_file()
    assert cli.main(["spec", "list", "--json"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed["items"][0]["slug"] == "billing"
    assert cli.main(["spec", "validate", "--all", "--json"]) == 0
    val = json.loads(capsys.readouterr().out)
    assert val["ok"] is True
    assert cli.main(["spec", "archive", "billing", "--json"]) == 0
    arch = json.loads(capsys.readouterr().out)
    assert arch["ok"] is True


def _write_openspec_change(root: Path, name: str = "add-refunds") -> Path:
    folder = root / "changes" / name
    (folder / "specs" / name).mkdir(parents=True)
    (folder / "proposal.md").write_text("# Refund flow\n\n## Why\nPrevent duplicate refunds.\n", encoding="utf-8")
    (folder / "specs" / name / "spec.md").write_text(
        "## ADDED Requirements\n### Requirement: Idempotency\n#### Scenario: Repeat call\n- **GIVEN** refund exists\n- **WHEN** client retries\n- **THEN** return same id\n",
        encoding="utf-8",
    )
    return folder


def test_spec_content_sha256_ignores_synced_sha_and_line_endings() -> None:
    assert "spec_content_sha256" in relator.__all__
    base = get_spec_template("feature", title="Токены", purpose="Проверка хэша")
    fm, body = parse_frontmatter(base)
    synced_fm = dict(fm)
    synced_fm["halvo_spec"] = "11111111-1111-1111-1111-111111111111"
    synced_fm["version"] = 3
    canonical = dump_frontmatter(synced_fm) + "\n" + body.lstrip("\n")
    expected = spec_content_sha256(canonical)
    assert len(expected) == 64

    # Запись synced_sha и его значение не влияют на content_sha256.
    persisted_fm = dict(synced_fm)
    persisted_fm["synced_sha"] = "a" * 64
    persisted = dump_frontmatter(persisted_fm) + "\n" + body.lstrip("\n")
    assert persisted != canonical
    assert spec_content_sha256(persisted) == expected
    persisted_fm["synced_sha"] = "b" * 64
    assert spec_content_sha256(dump_frontmatter(persisted_fm) + "\n" + body.lstrip("\n")) == expected

    # LF / CRLF / CR дают одинаковый хэш.
    assert spec_content_sha256(canonical.replace("\n", "\r\n")) == expected
    assert spec_content_sha256(persisted.replace("\n", "\r\n")) == expected
    assert spec_content_sha256(persisted.replace("\n", "\r")) == expected

    # Изменение содержимого меняет хэш.
    assert spec_content_sha256(persisted + "\nДополнение\n") != expected

    # Без frontmatter (или только с synced_sha) хэшируется тело без ведущих переводов строк.
    assert spec_content_sha256("\n\n# Черновик\nТекст\n") == hashlib.sha256("# Черновик\nТекст\n".encode("utf-8")).hexdigest()
    assert spec_content_sha256("---\nsynced_sha: abc\n---\n\n# Черновик\n") == hashlib.sha256("# Черновик\n".encode("utf-8")).hexdigest()


def test_spec_content_sha256_round_trip_dump_parse() -> None:
    text = (
        "---\nspec_format: relator-spec/v1\ntitle: \"Отчёт: итоги\"\npurpose: Проверка\nlabels: [a, b]\n---\n\n"
        "# Отчёт: итоги\n\n## Сценарий: один\n- **Дано:** a\n- **Когда:** b\n- **Тогда:** c\n"
    )
    expected = spec_content_sha256(text)
    fm, body = parse_frontmatter(text)
    dumped = dump_frontmatter(fm) + "\n" + body.lstrip("\n")
    assert dumped == text
    assert spec_content_sha256(dumped) == expected
    # Повторный parse -> dump стабилен.
    fm_again, body_again = parse_frontmatter(dumped)
    assert dump_frontmatter(fm_again) + "\n" + body_again.lstrip("\n") == dumped
    assert spec_content_sha256(dump_frontmatter(fm_again) + "\n" + body_again.lstrip("\n")) == expected
    # synced_sha в середине frontmatter не меняет хэш.
    with_middle_sync = text.replace("title: \"Отчёт: итоги\"\n", "title: \"Отчёт: итоги\"\nsynced_sha: deadbeef\n")
    assert spec_content_sha256(with_middle_sync) == expected


def test_discover_local_specs_exposes_content_sha256(tmp_path: Path) -> None:
    init_spec_workspace(tmp_path, agents=("claude",))
    spec = tmp_path / "specs" / "auth.md"
    text = get_spec_template("feature", title="Auth")
    spec.write_text(text, encoding="utf-8")

    item = discover_local_specs(tmp_path)[0]
    assert item["content_sha256"] == spec_content_sha256(text)
    assert item["sha256"] == normalize_spec_sha256(text)

    fm, body = parse_frontmatter(text)
    synced_fm = dict(fm)
    synced_fm["halvo_spec"] = "spec-1"
    synced_fm["version"] = 1
    linked_text = dump_frontmatter(synced_fm) + "\n" + body.lstrip("\n")
    spec.write_text(linked_text, encoding="utf-8")
    linked = discover_local_specs(tmp_path)[0]
    # halvo_spec и version — часть содержимого, они меняют content_sha256.
    assert linked["content_sha256"] == spec_content_sha256(linked_text)
    assert linked["content_sha256"] != item["content_sha256"]
    assert linked["synced_sha"] is None

    synced_fm["synced_sha"] = "a" * 64
    spec.write_text(dump_frontmatter(synced_fm) + "\n" + body.lstrip("\n"), encoding="utf-8")
    after = discover_local_specs(tmp_path)[0]
    assert after["synced_sha"] == "a" * 64
    assert after["halvo_spec"] == "spec-1" and after["version"] == 1
    # content_sha256 не зависит от synced_sha, а сырой sha256 файла — зависит.
    assert after["content_sha256"] == linked["content_sha256"]
    assert after["sha256"] != linked["sha256"]


def test_archive_moves_custom_context_file(tmp_path: Path) -> None:
    specs = tmp_path / "specs"
    (specs / "context").mkdir(parents=True)
    ctx = specs / "context" / "demo-ctx.json"
    ctx.write_text('{"who": "команда"}\n', encoding="utf-8")
    spec = specs / "demo.md"
    spec.write_text(
        "---\nspec_format: relator-spec/v1\ntitle: Demo\ncontext_file: context/demo-ctx.json\n---\n\n# Demo\n\n[[who]]\n",
        encoding="utf-8",
    )

    res = archive_spec_file(spec, spec_dir=specs, date_prefix="2026-12-26")
    arch = Path(res["to"])
    moved = specs / "archive" / "2026-12-26-demo-ctx.json"
    assert arch.is_file() and not spec.exists()
    assert moved.is_file() and not ctx.exists()
    assert json.loads(moved.read_text(encoding="utf-8")) == {"who": "команда"}
    assert res["context_to"] == str(moved)
    assert res["context_files"] == [str(moved)]
    assert res["warnings"] == []

    fm, _ = parse_frontmatter(arch.read_text(encoding="utf-8"))
    assert fm["context_file"] == "2026-12-26-demo-ctx.json"
    assert fm["status"] == "archived"
    compiled = compile_spec(arch, strict=False)
    assert "команда" in compiled.rendered_markdown
    assert compiled.warnings == []

    archived_item = next(i for i in discover_local_specs(tmp_path, include_archived=True) if i["archived"])
    assert archived_item["has_context"] is True
    assert archived_item["context_path"] == str(moved)


def test_archive_does_not_move_context_outside_spec_dir(tmp_path: Path) -> None:
    specs = tmp_path / "specs"
    specs.mkdir()
    outside = tmp_path / "outside.json"
    outside.write_text('{"secret": 1}\n', encoding="utf-8")
    link = specs / "link.json"
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        link = None  # type: ignore[assignment]

    cases = [("escape", "../outside.json"), ("missing", "nope.json")]
    if link is not None:
        cases.append(("symlink", "link.json"))

    for name, value in cases:
        spec = specs / f"{name}.md"
        spec.write_text(
            f"---\nspec_format: relator-spec/v1\ntitle: {name}\ncontext_file: {value}\n---\n\n# {name}\n",
            encoding="utf-8",
        )
        res = archive_spec_file(spec, spec_dir=specs, date_prefix="2026-12-26")
        arch = Path(res["to"])
        assert arch.is_file() and not spec.exists()
        assert res["context_to"] is None and res["context_files"] == []
        assert res["warnings"], name
        fm, _ = parse_frontmatter(arch.read_text(encoding="utf-8"))
        assert fm["context_file"] == value

    assert outside.is_file()
    if link is not None:
        assert link.is_symlink()
    archive_files = sorted(p.name for p in (specs / "archive").iterdir())
    assert archive_files == sorted(f"2026-12-26-{name}.md" for name, _ in cases)


def test_archive_sidecar_referenced_by_context_file_moved_once(tmp_path: Path) -> None:
    specs = tmp_path / "specs"
    specs.mkdir()
    spec = specs / "demo.md"
    ctx = specs / "demo.relator-context.json"
    spec.write_text(
        "---\nspec_format: relator-spec/v1\ntitle: Demo\ncontext_file: demo.relator-context.json\n---\n\n# Demo\n\n[[who]]\n",
        encoding="utf-8",
    )
    ctx.write_text('{"who": "sidecar"}\n', encoding="utf-8")

    res = archive_spec_file(spec, spec_dir=specs, date_prefix="2026-12-26")
    arch = Path(res["to"])
    moved = specs / "archive" / "2026-12-26-demo.relator-context.json"
    assert moved.is_file() and not ctx.exists() and not spec.exists()
    assert res["context_files"] == [str(moved)]
    assert res["context_to"] == str(moved)
    assert res["warnings"] == []
    assert sorted(p.name for p in (specs / "archive").iterdir()) == [
        "2026-12-26-demo.md",
        "2026-12-26-demo.relator-context.json",
    ]
    fm, _ = parse_frontmatter(arch.read_text(encoding="utf-8"))
    assert fm["context_file"] == "2026-12-26-demo.relator-context.json"
    assert "sidecar" in compile_spec(arch, strict=False).rendered_markdown


def test_migrate_openspec_force_and_skip(tmp_path: Path) -> None:
    os_dir = tmp_path / "openspec"
    folder = _write_openspec_change(os_dir, "add-refunds")
    out_dir = tmp_path / "specs"

    # dry-run ничего не создаёт
    dry = migrate_openspec_dir(os_dir, out_dir=out_dir, dry_run=True)
    assert len(dry["migrated"]) == 1 and dry["skipped"] == []
    assert not out_dir.exists()

    first = migrate_openspec_dir(os_dir, out_dir=out_dir)
    assert len(first["migrated"]) == 1 and first["skipped"] == []
    assert first["force"] is False and first["dry_run"] is False
    target = out_dir.resolve() / "add-refunds.md"
    assert target.is_file()

    # Локальная правка цели не затирается без force.
    target.write_text(target.read_text(encoding="utf-8") + "\n<!-- local edit -->\n", encoding="utf-8")
    edited = target.read_text(encoding="utf-8")
    skipped = migrate_openspec_dir(os_dir, out_dir=out_dir)
    assert skipped["migrated"] == []
    assert skipped["skipped"] == [{"path": str(folder.resolve()), "reason": f"Target already exists: {target}"}]
    assert target.read_text(encoding="utf-8") == edited

    # dry-run с force показывает миграцию, но не пишет файлы.
    preview = migrate_openspec_dir(os_dir, out_dir=out_dir, dry_run=True, force=True)
    assert preview["dry_run"] is True and preview["force"] is True
    assert len(preview["migrated"]) == 1 and preview["skipped"] == []
    assert target.read_text(encoding="utf-8") == edited

    # force перезаписывает цель.
    forced = migrate_openspec_dir(os_dir, out_dir=out_dir, force=True)
    assert len(forced["migrated"]) == 1 and forced["skipped"] == []
    assert forced["force"] is True
    rewritten = target.read_text(encoding="utf-8")
    assert "<!-- local edit -->" not in rewritten
    assert "### Сценарий: Repeat call" in rewritten


def test_cli_migrate_openspec_force_exit_codes(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    _write_openspec_change(tmp_path / "openspec", "add-refunds")

    assert cli.main(["spec", "migrate-openspec", "--json"]) == 0
    first = json.loads(capsys.readouterr().out)
    assert len(first["migrated"]) == 1 and first["skipped"] == [] and first["dry_run"] is False
    target = tmp_path / "specs" / "add-refunds.md"
    assert target.is_file()

    target.write_text(target.read_text(encoding="utf-8") + "\n<!-- local edit -->\n", encoding="utf-8")
    edited = target.read_text(encoding="utf-8")

    # Повтор без --force: exit 1, skipped с причиной, файл не тронут.
    assert cli.main(["spec", "migrate-openspec", "--json"]) == 1
    second = json.loads(capsys.readouterr().out)
    assert second["migrated"] == []
    assert second["skipped"] == [
        {"path": str((tmp_path / "openspec" / "changes" / "add-refunds").resolve()), "reason": f"Target already exists: {target.resolve()}"}
    ]
    assert target.read_text(encoding="utf-8") == edited

    # --force --dry-run: exit 0, миграция в плане, файл не тронут.
    assert cli.main(["spec", "migrate-openspec", "--force", "--dry-run", "--json"]) == 0
    preview = json.loads(capsys.readouterr().out)
    assert preview["dry_run"] is True and preview["force"] is True and len(preview["migrated"]) == 1
    assert target.read_text(encoding="utf-8") == edited

    # --force: перезапись и exit 0.
    assert cli.main(["spec", "migrate-openspec", "--force", "--json"]) == 0
    forced = json.loads(capsys.readouterr().out)
    assert len(forced["migrated"]) == 1 and forced["skipped"] == []
    assert "<!-- local edit -->" not in target.read_text(encoding="utf-8")

    # Нет исходников — skipped, exit 1, каталог --out не создаётся.
    assert cli.main(["spec", "migrate-openspec", str(tmp_path / "no-such-openspec"), "--out", str(tmp_path / "out"), "--json"]) == 1
    missing = json.loads(capsys.readouterr().out)
    assert missing["migrated"] == [] and missing["skipped"]
    assert not (tmp_path / "out").exists()


def test_cli_spec_command_review_regressions(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    assert cli.main(["spec", "init-repo", "--halvo-mode", "--agents", "claude,dsh", "--json"]) == 0
    init_res = json.loads(capsys.readouterr().out)
    assert init_res["halvo_mode"] is True
    assert init_res["agents"] == ["claude", "dsh"]
    claude_before = (tmp_path / "CLAUDE.md").read_text(encoding="utf-8")
    agents_before = (tmp_path / "AGENTS.md").read_text(encoding="utf-8")
    assert "halvo spec" in claude_before and claude_before.count(MANAGED_START) == 1 and claude_before.count(MANAGED_END) == 1
    assert "halvo spec" in (tmp_path / "specs" / "AGENT-GUIDE.md").read_text(encoding="utf-8")
    # Выбраны только claude и dsh — чужие конфиги не генерируются.
    assert not (tmp_path / ".codex").exists() and not (tmp_path / ".cursor").exists()
    assert not (tmp_path / ".opencode").exists() and not (tmp_path / ".lorne").exists()

    # Повторный запуск полностью идемпотентен.
    assert cli.main(["spec", "init-repo", "--halvo-mode", "--agents", "claude,dsh", "--json"]) == 0
    again = json.loads(capsys.readouterr().out)
    assert again["created"] == [] and again["updated"] == []
    assert (tmp_path / "CLAUDE.md").read_text(encoding="utf-8") == claude_before
    assert (tmp_path / "AGENTS.md").read_text(encoding="utf-8") == agents_before

    # Смена halvo_mode обновляет блок на месте, не дублируя его.
    assert cli.main(["spec", "init-repo", "--agents", "claude,dsh", "--json"]) == 0
    plain = json.loads(capsys.readouterr().out)
    assert plain["halvo_mode"] is False
    claude_plain = (tmp_path / "CLAUDE.md").read_text(encoding="utf-8")
    assert claude_plain.count(MANAGED_START) == 1 and claude_plain.count(MANAGED_END) == 1
    assert "relator spec status" in claude_plain and "halvo spec status" not in claude_plain

    # new: --paradigm/--lifecycle/--json.
    assert cli.main(
        ["spec", "new", "billing", "--template", "feature", "--title", "Биллинг", "--paradigm", "oop", "--lifecycle", "rup", "--json"]
    ) == 0
    created = json.loads(capsys.readouterr().out)
    assert created["ok"] is True and created["slug"] == "billing" and created["context_path"] is None
    billing = tmp_path / "specs" / "billing.md"
    fm, _ = parse_frontmatter(billing.read_text(encoding="utf-8"))
    assert fm["paradigm"] == "oop" and fm["lifecycle"] == "rup"

    # Существующая спека не перезаписывается без --force.
    billing.write_text(billing.read_text(encoding="utf-8") + "\n<!-- keep -->\n", encoding="utf-8")
    assert cli.main(["spec", "new", "billing", "--json"]) == 1
    duplicate = json.loads(capsys.readouterr().out)
    assert duplicate["ok"] is False and "already exists" in duplicate["error"]
    assert "<!-- keep -->" in billing.read_text(encoding="utf-8")

    # Неизвестный шаблон — JSON-ошибка и exit 1, файл не создаётся.
    assert cli.main(["spec", "new", "ghost", "--template", "unknown", "--json"]) == 1
    bad_template = json.loads(capsys.readouterr().out)
    assert bad_template["ok"] is False and not (tmp_path / "specs" / "ghost.md").exists()

    # list/status/validate/view принимают --dir как каталог спек (контракт 2.1).
    billing_text = billing.read_text(encoding="utf-8")
    assert cli.main(["spec", "list", "--dir", "specs", "--json"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert [i["slug"] for i in listed["items"]] == ["billing"]
    assert listed["items"][0]["content_sha256"] == spec_content_sha256(billing_text)

    assert cli.main(["spec", "status", "--dir", "specs"]) == 0
    status_out = capsys.readouterr().out
    assert "billing" in status_out and "err:0" in status_out
    assert "halvo:-" in status_out and "synced:-" in status_out

    assert cli.main(["spec", "validate", "--all", "--dir", "specs", "--json"]) == 0
    validation = json.loads(capsys.readouterr().out)
    assert validation["ok"] is True and validation["total"] == 1

    # view: по умолчанию сырой текст, --compiled компилирует, без target — список активных.
    assert cli.main(["spec", "view", "billing", "--dir", "specs", "--json"]) == 0
    raw = json.loads(capsys.readouterr().out)
    assert raw["compiled"] is False and raw["content"] == billing_text
    assert raw["content"].startswith("---\nspec_format: relator-spec/v1")

    assert cli.main(["spec", "view", "billing", "--dir", "specs", "--compiled", "--json"]) == 0
    compiled = json.loads(capsys.readouterr().out)
    assert compiled["compiled"] is True and compiled["ok"] is True
    assert "spec_format:" not in compiled["content"] and "# Биллинг" in compiled["content"]

    assert cli.main(["spec", "view", "--dir", "specs", "--json"]) == 0
    active = json.loads(capsys.readouterr().out)
    assert [i["slug"] for i in active["items"]] == ["billing"]

    assert cli.main(["spec", "view", "ghost", "--dir", "specs", "--json"]) == 1
    view_missing = json.loads(capsys.readouterr().out)
    assert view_missing["ok"] is False

    assert cli.main(["spec", "archive", "ghost", "--spec-dir", "specs", "--json"]) == 1
    archive_missing = json.loads(capsys.readouterr().out)
    assert archive_missing["ok"] is False


def test_tty_status_table_keeps_brackets_in_title(tmp_path: Path, monkeypatch) -> None:
    class _Tty(io.StringIO):
        encoding = "utf-8"

        def isatty(self) -> bool:
            return True

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "stdout", io.StringIO())
    assert cli.main(["spec", "init-repo", "--agents", "claude"]) == 0
    assert cli.main(["spec", "new", "demo", "--title", "Демо [v1]"]) == 0

    buf = _Tty()
    monkeypatch.setattr(sys, "stdout", buf)
    assert cli.main(["spec", "status", "--dir", str(tmp_path / "specs")]) == 0
    out = buf.getvalue()
    # "[v1]" в заголовке — часть названия, а не разметка Rich.
    assert "Демо [v1]" in out


def test_incomplete_scenarios_are_reported_alongside_valid_ones(tmp_path: Path, capsys) -> None:
    path = tmp_path / "incomplete.md"
    path.write_text("""---
spec_format: relator-spec/v1
---
# Проверка
### Сценарий: Полный
- Дано: сервис
- Когда: запрос
- Тогда: ответ
### Сценарий: Нет действия
- **Дано:** сервис
- **Когда:**
- **Тогда:** ответ
### Scenario: Missing two steps
- Whenever I want
- When a user logs in
""", encoding="utf-8")
    draft = validate_spec_file(path)
    assert draft["ok"] and draft["stats"]["scenarios"] == 1
    assert len(draft["warnings"]) == 2
    assert "Нет действия" in draft["warnings"][0] and "Когда" in draft["warnings"][0]
    assert "Missing two steps" in draft["warnings"][1] and "Дано, Тогда" in draft["warnings"][1]
    assert cli.main(["spec", "validate", str(path), "--strict", "--json"]) == 1
    summary = json.loads(capsys.readouterr().out)
    assert summary["results"][0]["errors"] == draft["warnings"]


def test_archive_keeps_literal_links_and_matrix_examples(tmp_path: Path) -> None:
    path = tmp_path / "examples.md"
    source = "---\nspec_format: relator-spec/v1\n---\n# Demo\n`![a](./assets/missing.png)` `— (не задано)`\n"
    path.write_text(source, encoding="utf-8")
    assert validate_spec_file(path, strict=True)["ok"]
    target = archive_spec_file(path, spec_dir=tmp_path)
    assert "`![a](./assets/missing.png)`" in Path(target["to"]).read_text(encoding="utf-8")
