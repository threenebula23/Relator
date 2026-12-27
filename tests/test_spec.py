from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest

from relator import (
    TemplateError,
    cli,
    compile_spec,
    dump_frontmatter,
    get_spec_template,
    list_spec_templates,
    parse_frontmatter,
    parse_spec_document,
)
from relator.engine import render_template
from relator.spec import inspect_spec_manifest

_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def test_frontmatter_roundtrip() -> None:
    meta = {
        "spec_format": "relator-spec/v1",
        "title": "Потоки: v2",
        "paradigm": "oop",
        "tags": ["core", "camera"],
        "version": 3,
        "draft": False,
    }
    text = dump_frontmatter(meta) + "\n# Body\n"
    parsed_meta, body = parse_frontmatter(text)
    assert parsed_meta["spec_format"] == "relator-spec/v1"
    assert parsed_meta["title"] == "Потоки: v2"
    assert parsed_meta["tags"] == ["core", "camera"]
    assert parsed_meta["version"] == 3
    assert parsed_meta["draft"] is False
    assert body.strip() == "# Body"


def test_all_universal_templates_valid_and_parseable() -> None:
    templates = list_spec_templates()
    ids = {t["id"] for t in templates}
    assert {"feature", "oop", "process", "agent", "rup", "v_model", "ui", "adr"}.issubset(ids)
    for tpl in templates:
        md = get_spec_template(tpl["id"], title=f"Тест {tpl['id']}", purpose="Проверка")
        parsed = parse_spec_document(md)
        assert parsed.title == f"Тест {tpl['id']}"
        assert parsed.frontmatter["spec_format"] == "relator-spec/v1"
        assert len(parsed.diagrams) >= 1
        assert len(parsed.scenarios) >= 1 or tpl["id"] == "adr"


def test_mermaid_subroutine_brackets_protected_from_relator() -> None:
    src = """---
spec_format: relator-spec/v1
title: Fence Guard
---
# Fence Guard

```mermaid
flowchart LR
    A[[SubProcess]] --> B["Done"]
```

Значение: [[val]]
"""
    compiled = compile_spec(src, context={"val": "OK"}, strict=True)
    assert "A[[SubProcess]]" in compiled.rendered_markdown
    assert "Значение: OK" in compiled.rendered_markdown
    assert compiled.parsed.diagrams[0]["kind"] == "flowchart"


def test_hybrid_compile_non_strict_preserves_missing_and_warns() -> None:
    src = """# Draft

[[TABLE.rows]]

[[MISSING_VAR]]

@@missing_slot@@

%%len=scenarios
### Сценарий: [[scenarios.title]]
- **Дано:** [[scenarios.given]]
- **Когда:** [[scenarios.when]]
- **Тогда:** [[scenarios.then]]
%%
"""
    compiled = compile_spec(
        src,
        context={
            "rows": [{"k": "a", "v": 1}],
            "scenarios": [{"title": "S1", "given": "g1", "when": "w1", "then": "t1"}],
        },
        strict=False,
    )
    assert compiled.is_relator is True
    assert "|k|v|" in compiled.rendered_markdown
    assert "[[MISSING_VAR]]" in compiled.rendered_markdown
    assert "@@missing_slot@@" in compiled.rendered_markdown
    assert any("MISSING_VAR" in w for w in compiled.warnings)
    assert any("missing_slot" in w for w in compiled.warnings)
    assert len(compiled.parsed.scenarios) == 1
    assert compiled.parsed.scenarios[0]["title"] == "S1"


def test_media_bytes_svg_base64_and_caption(tmp_path: Path) -> None:
    tpl = "[[MEDIA.raw_png]]\n\n[[MEDIA.svg_doc]]\n\n[[MEDIA.b64_img]]"
    ctx = {
        "raw_png": _TINY_PNG,
        "svg_doc": {"svg": '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"></svg>', "alt": "Схема", "caption": "Рис. 1"},
        "b64_img": {"base64": base64.b64encode(_TINY_PNG).decode("ascii"), "media_type": "image/png", "alt": "Пиксель", "caption": "Кадр"},
    }
    md = render_template(tpl, ctx, tmp_path / "assets", "md")
    assert ".png)" in md
    assert ".svg)" in md
    assert "![Схема](" in md and "*Рис. 1*" in md
    assert "![Пиксель](" in md and "*Кадр*" in md

    html = render_template("[[MEDIA.svg_doc.HTML]]", ctx, tmp_path / "assets", "html")
    assert "<figure>" in html and "<figcaption>Рис. 1</figcaption>" in html


def test_cli_spec_commands(tmp_path: Path, capsys) -> None:
    assert cli.main(["spec", "templates", "--json"]) == 0
    tpls = json.loads(capsys.readouterr().out)
    assert any(t["id"] == "oop" for t in tpls)

    spec_file = tmp_path / "camera.md"
    assert cli.main(["spec", "init", str(spec_file), "--template", "rup", "--title", "Периметр"]) == 0
    capsys.readouterr()
    assert spec_file.is_file()

    assert cli.main(["spec", "inspect", str(spec_file)]) == 0
    inspected = json.loads(capsys.readouterr().out)
    assert inspected["title"] == "Периметр"
    assert len(inspected["diagrams"]) == 3

    out_file = tmp_path / "built.md"
    assert cli.main(["spec", "build", str(spec_file), "-o", str(out_file)]) == 0
    assert out_file.is_file()
    assert "Периметр" in out_file.read_text(encoding="utf-8")


_ACCEPTANCE_SPEC = """---
spec_format: relator-spec/v1
title: Периметр
paradigm: oop
lifecycle: iterative
---
# Периметр

## Автомат состояний

[[UML.fsm]]

## Матрица состояний

[[UML.fsm.MATRIX]]

## Метрики

[[TABLE.metrics]]

## Сценарии

%%len=scenarios%%
### Сценарий: [[scenarios.title]]
- **Дано:** [[scenarios.given]]
- **Когда:** [[scenarios.when]]
- **Тогда:** [[scenarios.then]]
%%

Итоговое примечание после цикла — не часть последнего сценария.

## Поток

```mermaid
flowchart LR
    A[[SubProcess]] --> B
```
"""


def _acceptance_context() -> dict:
    return {
        "fsm": {
            "kind": "state",
            "initial": "Idle",
            "final": ["Stopped"],
            "states": ["Idle", "Running", "Stopped"],
            "transitions": [
                {"from": "Idle", "to": "Running", "event": "start"},
                {"from": "Running", "to": "Stopped", "event": "stop"},
            ],
        },
        "metrics": [
            {"name": "p95 latency", "target": "< 250 ms"},
            {"name": "error rate", "target": "< 1%"},
        ],
        "scenarios": [
            {"title": "Запуск", "given": "система в Idle", "when": "приходит start", "then": "переход в Running"},
            {"title": "Остановка", "given": "система в Running", "when": "приходит stop", "then": "переход в Stopped"},
        ],
    }


def test_relator_spec_acceptance_fsm_matrix_metrics_and_loop() -> None:
    compiled = compile_spec(_ACCEPTANCE_SPEC, context=_acceptance_context())
    assert compiled.warnings == []
    assert compiled.is_relator is True
    md = compiled.rendered_markdown
    assert "```mermaid\nstateDiagram-v2" in md
    assert "Idle --> Running : start" in md
    assert "| Состояние \\ Событие | start | stop |" in md
    assert "| **Idle** | -> Running | — (не задано) |" in md
    # 3 состояния × 2 события = 6 пар, заданы 2 перехода → 4 пробела.
    assert "Пробелы в матрице состояний: 4" in md
    assert "|name|target|" in md and "|p95 latency|< 250 ms|" in md
    assert "%%len=scenarios" not in md and "%%\n" not in md
    assert "[[scenarios." not in md
    assert md.count("### Сценарий:") == 2
    assert "### Сценарий: Запуск" in md and "### Сценарий: Остановка" in md
    # Fenced Mermaid с узлом subroutine не съеден и не превращён в плейсхолдер.
    assert "```mermaid\nflowchart LR\n    A[[SubProcess]] --> B\n```" in md
    assert compiled.parsed.title == "Периметр"
    assert compiled.parsed.paradigm == "oop" and compiled.parsed.lifecycle == "iterative"
    assert [d["kind"] for d in compiled.parsed.diagrams] == ["state", "flowchart"]
    assert compiled.parsed.placeholders == []
    assert compiled.parsed.scenarios == [
        {"title": "Запуск", "given": "система в Idle", "when": "приходит start", "then": "переход в Running"},
        {"title": "Остановка", "given": "система в Running", "when": "приходит stop", "then": "переход в Stopped"},
    ]


def test_hybrid_unresolved_len_loop_preserved_and_strict_raises() -> None:
    src = """# Черновик

%%len=scenarios
### Сценарий: [[scenarios.title]]
- **Дано:** [[scenarios.given]]
- **Когда:** [[scenarios.when]]
- **Тогда:** [[scenarios.then]]
%%

Готово: [[known]]
"""
    compiled = compile_spec(src, context={"known": "да"})
    md = compiled.rendered_markdown
    assert "%%len=scenarios\n" in md and "\n%%\n" in md
    assert "[[scenarios.title]]" in md
    assert "Готово: да" in md
    assert any("scenarios" in w and "len=scenarios" in w for w in compiled.warnings)
    assert any("scenarios.title" in w for w in compiled.warnings)
    # Незакрытый блок не должен «съедать» хвост документа в последний сценарий.
    assert compiled.parsed.scenarios == [
        {
            "title": "[[scenarios.title]]",
            "given": "[[scenarios.given]]",
            "when": "[[scenarios.when]]",
            "then": "[[scenarios.then]]",
        }
    ]
    with pytest.raises(TemplateError):
        compile_spec(src, context={"known": "да"}, strict=True)


def test_hybrid_invalid_uml_mode_and_media_become_warnings(tmp_path: Path) -> None:
    fsm = {"kind": "state", "states": ["A", "B"], "transitions": [{"from": "A", "to": "B", "event": "go"}]}
    spec_src = "[[UML.fsm.BOGUS]]\n\n[[val]]\n"
    compiled = compile_spec(spec_src, context={"fsm": fsm, "val": "OK"})
    assert "[[UML.fsm.BOGUS]]" in compiled.rendered_markdown
    assert "OK" in compiled.rendered_markdown
    assert any("BOGUS" in w for w in compiled.warnings)
    with pytest.raises(TemplateError):
        compile_spec(spec_src, context={"fsm": fsm, "val": "OK"}, strict=True)

    media_src = "[[MEDIA.pic]]\n\n[[val]]\n"
    media_ctx = {"pic": {"base64": "!!!not-base64", "media_type": "image/png"}, "val": "OK"}
    compiled_media = compile_spec(media_src, context=media_ctx, assets_dir=tmp_path / "assets")
    assert "[[MEDIA.pic]]" in compiled_media.rendered_markdown
    assert "OK" in compiled_media.rendered_markdown
    assert any("base64" in w for w in compiled_media.warnings)
    with pytest.raises(TemplateError):
        compile_spec(media_src, context=media_ctx, assets_dir=tmp_path / "assets", strict=True)


def test_len_loop_open_line_with_inline_trailing_percent(tmp_path: Path) -> None:
    # В документации цикл часто пишут как `%%len=rows%%`; закрывающий `%%` — отдельной строкой.
    src = "%%len=rows%%\n- [[rows.KEYS]] / [[ITEM]] / [[CELL.ONE]]\n%%\n"
    manifest = inspect_spec_manifest(src)
    assert manifest["len_loop_vars"] == ["rows"]
    assert manifest["context_keys"] == ["rows"]
    assert render_template(src, {"rows": [{"k": "a"}, {"k": "b"}]}, tmp_path, "md") == (
        "- k / k: a / 1\n- k / k: b / 2\n"
    )

    spec_src = (
        "---\nspec_format: relator-spec/v1\ntitle: T\n---\n# T\n\n"
        "%%len=rows%%\n### Сценарий: [[rows.title]]\n"
        "- **Дано:** [[rows.g]]\n- **Когда:** [[rows.w]]\n- **Тогда:** [[rows.t]]\n%%\n"
    )
    compiled = compile_spec(spec_src, context={"rows": [{"title": "S", "g": "g", "w": "w", "t": "t"}]}, strict=True)
    assert compiled.warnings == []
    assert "%%" not in compiled.rendered_markdown
    assert compiled.parsed.scenarios == [{"title": "S", "given": "g", "when": "w", "then": "t"}]

    unresolved = compile_spec("%%len=missing%%\n[[ITEM]]\n%%\n")
    assert "%%len=missing%%" in unresolved.rendered_markdown
    assert any("missing" in w and "len=missing" in w for w in unresolved.warnings)


def test_frontmatter_roundtrip_edge_scalars() -> None:
    meta = {
        "title": "123",
        "version": "1.5",
        "lead": "  пробелы  ",
        "win_path": "C:\\new\\file",
        "multiline": "строка 1\nстрока 2",
        "quoted": 'Он сказал "да"',
        "empty": "",
        "num": 7,
        "flag": True,
        "none": "null",
        "list": ["a", "b: c", "12"],
    }
    text = dump_frontmatter(meta) + "\nbody\n"
    parsed_meta, body = parse_frontmatter(text)
    assert parsed_meta == meta
    assert body.strip() == "body"


def test_media_bytes_signatures_and_width(tmp_path: Path) -> None:
    assets = tmp_path / "assets"
    cases = {
        "jpg": b"\xff\xd8\xff\xe0" + b"\x00" * 12,
        "gif": b"GIF89a" + b"\x00" * 12,
        "webp": b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 12,
        "svg": b'<svg xmlns="http://www.w3.org/2000/svg" width="4" height="4"></svg>',
    }
    for ext, raw in cases.items():
        md = render_template("[[MEDIA.pic]]", {"pic": raw}, assets, "md")
        assert f".{ext})" in md
        assert any(assets.glob(f"img_*.{ext}")), f"ожидался сохранённый .{ext} в assets_dir"

    descriptor = {"svg": "<svg></svg>", "alt": "Схема", "caption": "Рис. 2", "width": 320}
    html = render_template("[[MEDIA.d.HTML]]", {"d": descriptor}, assets, "html")
    assert html.startswith("<figure><img ") and 'alt="Схема"' in html and 'width="320"' in html
    assert "<figcaption>Рис. 2</figcaption></figure>" in html
    md = render_template("[[MEDIA.d]]", {"d": descriptor}, assets, "md")
    assert "![Схема](" in md and "*Рис. 2*" in md


def test_parse_spec_document_positional_base_dir_and_images(tmp_path: Path) -> None:
    (tmp_path / "pic.png").write_bytes(_TINY_PNG)
    doc = "# T\n\n![есть](pic.png)\n![нет](nope.png)\n![remote](https://example.com/a.png)\n"
    parsed = parse_spec_document(doc, tmp_path)
    assert [i["exists"] for i in parsed.images] == [True, False, None]
    assert [i["is_local"] for i in parsed.images] == [True, True, False]
    assert any("nope.png" in d for d in parsed.diagnostics)
    assert parse_spec_document(doc, base_dir=str(tmp_path)).images == parsed.images


def test_parse_spec_document_ru_en_scenarios_questions_and_invariants() -> None:
    doc = """---
spec_format: relator-spec/v1
title: EN/RU
question: Зачем?
audience: QA
scope: in
out_of_scope: out
paradigm: oop
lifecycle: iterative
---
# EN/RU

### Scenario: Payment
- Given a valid cart
- When the user pays
- Then the order is paid

### Прецедент: Возврат
**Дано:** оплаченный заказ
**Когда:** пользователь просит возврат
**Тогда:** деньги возвращаются

### Use Case: Отмена
- **GIVEN** заказ создан
- **WHEN** пользователь отменяет
- **THEN** заказ отменён

Пояснение после последнего сценария.

## Вопрос: Как считать лимит?
Подробности вопроса.

- [?] Нужен ли аудит?
? Простой вопрос без списка

## Invariants
- Инвариант A
- Инвариант B

## Другое
- не инвариант
"""
    parsed = parse_spec_document(doc)
    assert parsed.title == "EN/RU"
    assert (parsed.question, parsed.audience, parsed.scope, parsed.out_of_scope) == ("Зачем?", "QA", "in", "out")
    assert (parsed.paradigm, parsed.lifecycle) == ("oop", "iterative")
    assert [(s["title"], s["then"]) for s in parsed.scenarios] == [
        ("Payment", "the order is paid"),
        ("Возврат", "деньги возвращаются"),
        ("Отмена", "заказ отменён"),
    ]
    assert parsed.questions == [
        {"title": "Как считать лимит?", "question": "Подробности вопроса."},
        {"title": "Нужен ли аудит?", "question": "Нужен ли аудит?"},
        {"title": "Простой вопрос без списка", "question": "Простой вопрос без списка"},
    ]
    assert parsed.invariants == ["Инвариант A", "Инвариант B"]


def test_compiled_spec_to_dict_is_json_serializable() -> None:
    compiled = compile_spec("# Заголовок\n\nПривет, [[name]]!\n", context={"name": "мир"})
    data = compiled.to_dict()
    assert data["rendered_markdown"] == "# Заголовок\n\nПривет, мир!\n"
    assert data["parsed"] == compiled.parsed.to_dict()
    assert data["parsed"]["title"] == "Заголовок"
    assert data["is_relator"] is True and data["warnings"] == []
    assert json.loads(json.dumps(data, ensure_ascii=False)) == data


def test_inspect_spec_manifest_ignores_fenced_mermaid_and_slots() -> None:
    src = "[[UML.flow]]\n\n```mermaid\nflowchart LR\n    A[[SubProcess]] --> B\n```\n\n@@note@@\n"
    manifest = inspect_spec_manifest(src)
    assert manifest["context_keys"] == ["flow"]
    assert manifest["raw_placeholders"] == ["UML.flow"]
    assert manifest["slot_names"] == ["note"]
    assert "SubProcess" not in json.dumps(manifest)


def test_inspect_spec_manifest_long_text_and_detects_loops() -> None:
    """Манифест длинного текста (>255 символов) не уходит в Path/stat и видит циклы."""
    from relator.spec import inspect_spec_manifest

    long_text = "# L\n\n%%len=items%%\n- [[items.name]]\n%%\n\n" + ("x" * 600)
    manifest = inspect_spec_manifest(long_text)
    assert manifest["len_loop_vars"] == ["items"]
    assert "items.name" in manifest["raw_placeholders"]
    crlf = "---\nspec_format: relator-spec/v1\n---\n# L\n\n%%len=[[name]]\n".replace("[[name]]", "rows")
    assert inspect_spec_manifest(crlf)["len_loop_vars"] == ["rows"]


def test_question_heading_word_boundary() -> None:
    """Заголовки «## Вопросы»/«## Questions» — не вопрос с обрезанным заголовком."""
    from relator.spec import parse_spec_document

    parsed = parse_spec_document("# T\n\n## Questions\n\n- [?] Is audit needed?\n")
    assert [q["title"] for q in parsed.questions] == ["Is audit needed?"]
    parsed_ru = parse_spec_document("# T\n\n## Вопросы\n\n- [?] Нужен ли аудит?\n")
    assert [q["title"] for q in parsed_ru.questions] == ["Нужен ли аудит?"]
    # Настоящий заголовок вопроса с двоеточием по-прежнему разбирается.
    parsed_head = parse_spec_document("# T\n\n## Вопрос: Нужен ли аудит?\n\nПодробности.\n")
    assert len(parsed_head.questions) == 1 and parsed_head.questions[0]["title"] == "Нужен ли аудит?"
    # «## Сценарии» — не сценарий.
    assert parse_spec_document("# T\n\n## Сценарии\n\nТекст.\n").scenarios == []


@pytest.mark.parametrize("strict", [False, True])
def test_inline_examples_are_literal_everywhere(strict: bool) -> None:
    examples = (
        "`[[title]]` `[[UML.fsm]]` `@@note@@` `%%len=rows%%` "
        "`` `[[unknown]]` `` `![demo](./assets/example.png)`"
    )
    source = f"# [[title]]\n\n{examples}\n\n@@note@@\n"
    doc = compile_spec(source, {"title": "Справка", "__slot__note": "OK"}, strict=strict)
    assert doc.rendered_markdown == f"# Справка\n\n{examples}\n\nOK\n"
    assert doc.warnings == doc.parsed.placeholders == doc.parsed.images == []
    manifest = inspect_spec_manifest(source)
    assert manifest["raw_placeholders"] == ["title"]
    assert manifest["len_loop_vars"] == [] and manifest["slot_names"] == ["note"]
    assert not compile_spec(examples).is_relator


def test_nested_fences_and_multiline_examples_are_not_criteria() -> None:
    example = """    ````markdown
    ```mermaid
    flowchart LR
    A[[SubProcess]] --> B
    ```
    # Not the title
    ### Scenario: Nested
    Given a
    When b
    Then c
    ````
``Example:
### Scenario: Fake
[[fake]]
``
"""
    doc = compile_spec(example + "# [[name]]\n", {"name": "Valid"}, strict=True)
    assert doc.rendered_markdown == example + "# Valid\n"
    assert doc.parsed.title == "Valid"
    assert doc.parsed.scenarios == doc.parsed.diagrams == doc.warnings == []


def test_code_spans_repeat_in_loop_but_escaped_and_unmatched_delimiters_do_not_hide_data() -> None:
    doc = compile_spec(
        "%%len=rows%%\n`[[x]]` [[rows.i.x]]\n%%\n\n\\` [[value]]\n\n` [[value]]\n",
        {"rows": [{"x": "A"}, {"x": "B"}], "value": "OK"},
        strict=True,
    )
    assert doc.rendered_markdown == "`[[x]]` A\n`[[x]]` B\n\n\\` OK\n\n` OK\n"

def test_inline_example_followed_by_question() -> None:
    parsed = parse_spec_document(
        "### Пример: Оплата\n- **Дано:** заказ\n- **Когда:** перевод\n- **Тогда:** чек\n\n"
        "- [?] Кто отвечает?\n\n### Example: Retry\nGiven: payment\nWhen: retry\nThen: same receipt\n"
    )
    assert [(s["title"], s["then"]) for s in parsed.scenarios] == [("Оплата", "чек"), ("Retry", "same receipt")]
    assert [q["title"] for q in parsed.questions] == ["Кто отвечает?"]
