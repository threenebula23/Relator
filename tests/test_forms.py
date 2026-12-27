from __future__ import annotations

import json
from pathlib import Path

import pytest

from relator import (
    FormDefinition,
    FormInputSlot,
    GeneratedDocument,
    TemplateError,
    compile_spec,
    detect_forms,
    generate_document_from_form,
    get_form,
    list_forms,
    load_workspace_forms,
    parse_form_markdown,
)
from relator import cli


def _training() -> dict:
    return {
        "model": {"name": "Detector", "version": "2.0", "task": "detection"},
        "hyperparams": {"lr": 0.0003, "batch_size": 32, "epochs": 5},
        "metrics": {"accuracy": 0.87, "loss": 0.31, "latency_ms": 120, "wer": 0.12},
        "epochs": [
            {"epoch": 1, "loss": 0.9, "accuracy": 0.6},
            {"epoch": 2, "loss": 0.6, "accuracy": 0.75},
            {"epoch": 3, "loss": 0.4, "accuracy": 0.85},
        ],
        "confusion_matrix": {"labels": ["A", "B"], "matrix": [[8, 2], [1, 9]]},
        "top_errors": [{"input": "x1", "expected": "A", "predicted": "B", "score": 0.9}],
    }


def _baseline() -> dict:
    return {
        "model": {"name": "DetectorOld", "version": "1.0", "task": "detection"},
        "hyperparams": {"lr": 0.001, "batch_size": 32, "epochs": 5},
        "metrics": {"accuracy": 0.82, "loss": 0.36, "latency_ms": 110, "wer": 0.15},
    }


def _eval() -> dict:
    return {"metrics": {"accuracy": 0.85, "loss": 0.33}}


def _qa_cases() -> list[dict]:
    return [
        {"name": "login ok", "status": "passed", "duration_ms": 10},
        {"name": "login bad password", "status": "failed", "duration_ms": 25, "error": "401 expected"},
        {"name": "logout", "status": "passed", "duration_ms": 8},
        {"name": "legacy", "status": "skipped", "duration_ms": 0},
    ]


def _api_schema() -> dict:
    return {
        "openapi": "3.1.0",
        "info": {"title": "Users API", "version": "1.0.0"},
        "paths": {
            "/users": {
                "get": {"summary": "List users"},
                "post": {"summary": "Create user", "description": "Creates a user account"},
            },
            "/users/{id}": {"delete": {"summary": "Delete user"}},
        },
        "components": {
            "schemas": {
                "User": {"type": "object", "properties": {"id": {"type": "integer"}, "name": {"type": "string"}}},
                "Error": {"type": "object", "properties": {"code": {"type": "integer"}, "message": {"type": "string"}}},
            }
        },
    }


def test_builtin_forms_catalog_and_get() -> None:
    forms = list_forms()
    assert [form.id for form in forms] == [
        "ml-training-report",
        "model-comparison",
        "qa-benchmark-report",
        "api-data-spec",
        "universal-json-doc",
    ]
    assert all(isinstance(form, FormDefinition) for form in forms)
    assert all(form.source == "builtin" for form in forms)
    assert all(form.template_markdown.strip() for form in forms)
    assert all(form.transforms is not None for form in forms)
    ml = get_form("ml-training-report")
    assert ml.doc_kind == "report"
    assert ml.inputs[0] == FormInputSlot("training", ml.inputs[0].label, True, ("ml_training",), ml.inputs[0].description)
    assert [slot.alias for slot in ml.inputs] == ["training", "baseline", "eval"]
    assert [slot.required for slot in ml.inputs] == [True, False, False]
    assert get_form("model-comparison").doc_kind == "report"
    assert get_form("qa-benchmark-report").doc_kind == "report"
    assert get_form("api-data-spec").doc_kind == "spec"
    assert get_form("universal-json-doc").doc_kind == "doc"
    with pytest.raises(TemplateError, match="не найдена"):
        get_form("missing-form")


def test_detect_forms_and_recommendations() -> None:
    train = [{"alias": "training", "data": _training()}]
    recs = detect_forms(train)
    assert recs[0]["id"] == "ml-training-report"
    assert recs[0]["score"] > recs[-1]["score"]
    assert set(recs[0]) >= {"id", "name", "score", "reason"}
    assert recs[0]["reason"]

    both = detect_forms([{"alias": "training", "data": _training()}, {"alias": "baseline", "data": _baseline()}])
    assert both[0]["id"] == "ml-training-report"
    assert {"ml-training-report", "model-comparison", "universal-json-doc"} <= {r["id"] for r in both}
    assert [r["score"] for r in both] == sorted((r["score"] for r in both), reverse=True)

    qa = detect_forms([{"alias": "results", "data": _qa_cases()}])
    assert qa[0]["id"] == "qa-benchmark-report"
    qa_dict = detect_forms([{"alias": "results", "data": {"cases": _qa_cases(), "metrics": {"pass_rate": 0.5}}}])
    assert qa_dict[0]["id"] == "qa-benchmark-report"
    report = detect_forms([{"alias": "results", "data": {"tests": [{"name": "t", "status": "passed"}], "passed": 1, "failed": 0}}])
    assert report[0]["id"] == "qa-benchmark-report"

    api = detect_forms([{"alias": "schema", "data": _api_schema()}])
    assert api[0]["id"] == "api-data-spec"
    api_endpoints = detect_forms([{"alias": "schema", "data": {"endpoints": [{"method": "GET", "path": "/health"}]}}])
    assert api_endpoints[0]["id"] == "api-data-spec"

    unknown = detect_forms([{"alias": "misc", "data": {"foo": [1, 2], "bar": {"baz": 1}}}])
    assert [r["id"] for r in unknown] == ["universal-json-doc"]


def test_ml_training_report_with_baseline_eval() -> None:
    import copy

    training = _training()
    snapshot = copy.deepcopy(training)
    doc = generate_document_from_form(
        "ml-training-report",
        [
            {"alias": "training", "data": training, "item_id": "item-1", "source": "file:training.json"},
            {"alias": "baseline", "data": _baseline()},
            {"alias": "eval", "data": _eval()},
        ],
        title="Отчёт обучения Detector",
        purpose="Проверка готовности модели к релизу",
    )
    assert isinstance(doc, GeneratedDocument)
    assert doc.form_id == "ml-training-report" and doc.doc_kind == "report"
    assert doc.title == "Отчёт обучения Detector"
    assert doc.purpose == "Проверка готовности модели к релизу"
    assert doc.warnings == []
    assert training == snapshot  # исходные данные не мутированы
    src = doc.source_markdown
    assert src.startswith("---\n")
    assert "spec_format: relator-spec/v1" in src
    assert "title: Отчёт обучения Detector" in src
    assert "purpose: Проверка готовности модели к релизу" in src
    assert "[[TABLE.metrics_table]]" in src and "[[UML.epochs_chart]]" in src and "[[TABLE.metrics_diff]]" in src
    assert "[[title]]" not in src and "[[purpose]]" not in src
    parsed_src = compile_spec(src, context={}, strict=False)
    assert parsed_src.parsed.title == "Отчёт обучения Detector"

    rendered = doc.rendered_markdown
    # Паспорт модели и гиперпараметры/метрики.
    assert "## 1. Паспорт модели" in rendered
    assert "|Поле|Значение|" in rendered and "|name|Detector|" in rendered and "|version|2.0|" in rendered
    assert "|Гиперпараметр|Значение|" in rendered and "|lr|0.0003|" in rendered
    assert "|Метрика|Значение|" in rendered and "|accuracy|0.87|" in rendered
    # График эпох xychart-beta.
    assert "```mermaid\nxychart-beta" in rendered
    assert 'title "Динамика обучения по эпохам"' in rendered
    assert "x-axis [1, 2, 3]" in rendered
    assert "line [0.9, 0.6, 0.4]" in rendered and "line [0.6, 0.75, 0.85]" in rendered
    # Δ-таблица с baseline.
    assert "|Метрика|Baseline|Current|Δ|Δ%|Итог|" in rendered
    assert "|accuracy|0.82|0.87|0.05|6.1|лучше|" in rendered
    assert "|loss|0.36|0.31|-0.05|-13.89|лучше|" in rendered
    assert "|latency_ms|110.0|120.0|10.0|9.09|хуже|" in rendered
    assert "|Параметр|Baseline|Current|Изменение|" in rendered and "|lr|0.001|0.0003|-0.0007|" in rendered
    # Оценка eval, матрица ошибок, топ ошибок, чеклист.
    assert "|accuracy|0.85|" in rendered and "|loss|0.33|" in rendered
    assert "|Истина \\ Прогноз|A|B|" in rendered and "|A|8|2|" in rendered
    assert "|input|expected|predicted|score|" in rendered and "|x1|A|B|0.9|" in rendered
    assert "Чеклист готовности к релизу" in rendered and "- [x]" in rendered
    assert "[[" not in rendered and "@@" not in rendered
    # relator_context / _relator_sources.
    ctx = doc.relator_context
    assert ctx["training"]["model"]["name"] == "Detector"
    assert ctx["_items_meta"]["training"]["item_id"] == "item-1"
    assert ctx["_items_meta"]["training"]["source"] == "file:training.json"
    assert ctx["_items_meta"]["training"]["kind"] == "ml_training"
    assert ctx["_digested"]["training"]["kind"] == "ml_training"
    assert "metrics_diff" in ctx and ctx["metrics_diff"]
    sources = ctx["_relator_sources"]
    assert sources["form_id"] == "ml-training-report"
    assert [entry["alias"] for entry in sources["items"]] == ["training", "baseline", "eval"]
    assert all("data" not in entry for entry in sources["items"])
    assert sources["items"][0]["item_id"] == "item-1"
    assert sources["mix"] == []
    assert isinstance(doc.composed_context.warnings, list)
    assert doc.composed_context.context["_relator_sources"] == sources
    # Сериализуемость в JSON.
    json.dumps(doc.to_dict(), ensure_ascii=False)


def test_ml_training_report_optional_sections_without_baseline_eval() -> None:
    doc = generate_document_from_form("ml-training-report", [{"alias": "training", "data": _training()}])
    assert doc.warnings == []
    rendered = doc.rendered_markdown
    assert "xychart-beta" in rendered and "|accuracy|0.87|" in rendered
    assert "|Baseline|Current|" not in rendered and "[[TABLE.baseline_model_table]]" not in rendered
    assert "[[" not in rendered

    # Минимальный training без опциональных полей: нет шумных unresolved-предупреждений.
    minimal = {"metrics": {"accuracy": 0.5}}
    doc_min = generate_document_from_form("ml-training-report", [{"alias": "training", "data": minimal}])
    assert doc_min.warnings == []
    assert "[[" not in doc_min.rendered_markdown
    assert "|accuracy|0.5|" in doc_min.rendered_markdown


def test_required_inputs_are_validated() -> None:
    with pytest.raises(TemplateError, match="training"):
        generate_document_from_form("ml-training-report", [{"alias": "baseline", "data": _baseline()}])
    with pytest.raises(TemplateError, match="candidate"):
        generate_document_from_form("model-comparison", [{"alias": "baseline", "data": _baseline()}])
    with pytest.raises(TemplateError, match="results"):
        generate_document_from_form("qa-benchmark-report", [{"alias": "previous", "data": _qa_cases()}])
    with pytest.raises(TemplateError, match="schema"):
        generate_document_from_form("api-data-spec", [{"alias": "examples", "data": {"a": 1}}])
    with pytest.raises(TemplateError):
        generate_document_from_form("universal-json-doc", [])


def test_model_comparison_form() -> None:
    doc = generate_document_from_form(
        "model-comparison",
        [{"alias": "baseline", "data": _baseline()}, {"alias": "candidate", "data": _training()}, {"alias": "extra", "data": {"commit": "abc123", "owner": "ml"}}],
    )
    assert doc.warnings == []
    rendered = doc.rendered_markdown
    assert doc.doc_kind == "report" and doc.title == "Сравнение двух моделей"
    assert "### Baseline" in rendered and "### Candidate" in rendered
    assert "|Метрика|Baseline|Candidate|Δ|Δ%|Итог|" in rendered
    assert "|accuracy|0.82|0.87|0.05|6.1|лучше|" in rendered
    assert "|latency_ms|110.0|120.0|10.0|9.09|хуже|" in rendered
    assert "xychart-beta" in rendered and "bar [0.82, 0.36, 110, 0.15]" in rendered
    assert "bar [0.87, 0.31, 120, 0.12]" in rendered
    assert "|Параметр|Baseline|Candidate|Изменение|" in rendered and "|lr|0.001|0.0003|-0.0007|" in rendered
    assert "## 5. Вердикт" in rendered
    assert "|лучше|3|" in rendered and "|хуже|1|" in rendered
    assert "|commit|abc123|" in rendered and "|owner|ml|" in rendered
    # Без extra — без предупреждений.
    doc2 = generate_document_from_form("model-comparison", {"baseline": _baseline(), "candidate": _training()})
    assert doc2.warnings == [] and "abc123" not in doc2.rendered_markdown


def test_qa_benchmark_report_form_mapping_and_list() -> None:
    results = {"cases": _qa_cases(), "metrics": {"pass_rate": 0.75, "avg_ms": 10.75}}
    previous = {"cases": _qa_cases()[:2], "metrics": {"pass_rate": 0.5, "avg_ms": 17.5}}
    doc = generate_document_from_form("qa-benchmark-report", [{"alias": "results", "data": results}, {"alias": "previous", "data": previous}])
    assert doc.warnings == []
    rendered = doc.rendered_markdown
    assert doc.doc_kind == "report"
    assert "|pass_rate|0.75|" in rendered and "|avg_ms|10.75|" in rendered
    assert "pie showData" in rendered
    assert '"passed" : 2' in rendered and '"failed" : 1' in rendered and '"skipped" : 1' in rendered
    assert "|status|Количество|" in rendered and "|failed|1|" in rendered
    assert "|name|status|duration_ms|error|" in rendered and "|login ok|passed|10|" in rendered
    assert "## 4. Упавшие кейсы" in rendered
    failed_section = rendered.split("## 4. Упавшие кейсы", 1)[1].split("## 5.", 1)[0]
    assert "|login bad password|failed|25|401 expected|" in failed_section
    assert "|login ok|passed|10|" not in failed_section
    assert "|Метрика|Previous|Current|Δ|Δ%|Итог|" in rendered
    assert "|pass_rate|0.5|0.75|0.25|50.0|лучше|" in rendered
    assert "|avg_ms|17.5|10.75|-6.75|-38.57|хуже|" in rendered
    assert "[[" not in rendered

    # Список кейсов как results + без previous.
    doc_list = generate_document_from_form("qa-benchmark-report", [{"alias": "results", "data": _qa_cases()}])
    assert doc_list.warnings == []
    md = doc_list.rendered_markdown
    assert "pie showData" in md and '"failed" : 1' in md
    assert "|login bad password|failed|25|401 expected|" in md
    assert "|Baseline|" not in md and "|Previous|" not in md


def test_api_data_spec_form_openapi_and_endpoints() -> None:
    doc = generate_document_from_form(
        "api-data-spec",
        [
            {"alias": "schema", "data": _api_schema()},
            {"alias": "examples", "data": {"createUser": {"request": {"name": "Ann"}, "response": {"id": 1}}}},
            {"alias": "architecture", "data": {"gateway": "nginx", "services": 2}},
        ],
        title="Users API",
        purpose="Контракт API пользователей",
    )
    assert doc.warnings == []
    rendered = doc.rendered_markdown
    assert doc.doc_kind == "spec"
    assert "|title|Users API|" in rendered and "|version|1.0.0|" in rendered
    assert "|method|path|summary|" in rendered
    assert "|GET|/users|List users|" in rendered and "|POST|/users|Create user|" in rendered and "|DELETE|/users/{id}|Delete user|" in rendered
    assert "```mermaid\nflowchart LR" in rendered and 'ep1["GET /users"]' in rendered
    assert "```mermaid\nerDiagram" in rendered and "User {" in rendered and "integer id" in rendered
    assert "|schema|fields|" in rendered and "|User|id: integer, name: string|" in rendered
    assert "createUser" in rendered or "request" in rendered
    assert "|gateway|nginx|" in rendered and "|services|2|" in rendered
    assert "### Сценарий: List users" in rendered
    assert "- **Дано:** клиент API" in rendered
    assert "- **Когда:** вызывается `GET /users`" in rendered
    assert "- **Тогда:** API возвращает ответ согласно контракту" in rendered
    assert rendered.count("### Сценарий:") == 3
    assert "[[" not in rendered and "%%" not in rendered
    parsed = compile_spec(doc.source_markdown, context=doc.relator_context).parsed
    assert len(parsed.scenarios) == 3

    # Вариант {"endpoints": [...]} без examples/architecture.
    doc2 = generate_document_from_form(
        "api-data-spec",
        [{"alias": "schema", "data": {"endpoints": [{"method": "post", "path": "/orders", "summary": "Create order"}]}}],
    )
    assert doc2.warnings == []
    assert "|POST|/orders|Create order|" in doc2.rendered_markdown
    assert "### Сценарий: Create order" in doc2.rendered_markdown
    assert "```mermaid\nerDiagram" in doc2.rendered_markdown
    assert "[[" not in doc2.rendered_markdown


def test_universal_json_doc_training_baseline_and_arbitrary_shapes() -> None:
    doc = generate_document_from_form(
        "universal-json-doc",
        [{"alias": "training", "data": _training(), "title": "Обучение"}, {"alias": "baseline", "data": _baseline(), "title": "Baseline"}],
    )
    assert doc.warnings == []
    rendered = doc.rendered_markdown
    assert doc.doc_kind == "doc"
    assert "## Обучение" in rendered and "## Baseline" in rendered
    # Авто diff_metrics по общим числовым метрикам.
    assert "Сравнение метрик (Δ)" in rendered
    assert "|Метрика|Обучение|Baseline|Δ|Δ%|Итог|" in rendered
    assert "|accuracy|0.87|0.82|-0.05|-5.75|хуже|" in rendered
    # Таблицы, графики, JSON-блоки.
    assert "|epoch|loss|accuracy|" in rendered
    assert "xychart-beta" in rendered and "line [0.9, 0.6, 0.4]" in rendered
    assert "```json" in rendered and '"name": "Detector"' in rendered
    assert "|Истина \\ Прогноз|A|B|" in rendered
    for token in ("[[TABLE.", "[[UML.", "[[JSON.", "[[ENUM.", "[[TREE."):
        assert token not in rendered
    assert "u_diff_" in json.dumps(list(doc.relator_context.keys()))

    weird = {
        "name": "demo",
        "tags": ["alpha", "beta"],
        "files": {"src": {"main.py": None, "util.py": None}, "README.md": None},
        "pie_chart": {"kind": "pie", "title": "Доли", "items": [{"label": "A", "value": 2}, {"label": "B", "value": 3}]},
        "scores": [{"name": "a", "score": 1}, {"name": "b", "score": 4}, {"name": "c", "score": 2}],
    }
    doc2 = generate_document_from_form("universal-json-doc", [{"alias": "weird-data", "data": weird}])
    assert doc2.warnings == []
    md = doc2.rendered_markdown
    assert "## weird_data" in md or "## weird-data" in md
    assert "|name|demo|" in md
    assert "1. alpha" in md and "2. beta" in md
    assert "├──" in md and "main.py" in md
    assert "pie showData" in md and '"A" : 2' in md
    assert "|name|score|" in md and "xychart-beta" in md
    # Скалярный item и пустой список не роняют генерацию.
    doc3 = generate_document_from_form("universal-json-doc", [{"alias": "n", "data": 42}, {"alias": "empty", "data": []}])
    assert doc3.warnings == []
    assert "42" in doc3.rendered_markdown and "_Пустой список._" in doc3.rendered_markdown


def test_compile_now_false_and_source_markdown_valid() -> None:
    doc = generate_document_from_form("qa-benchmark-report", [{"alias": "results", "data": _qa_cases()}], compile_now=False)
    assert doc.rendered_markdown == doc.source_markdown
    assert "[[TABLE.cases_table]]" in doc.source_markdown
    compiled = compile_spec(doc.source_markdown, context=doc.relator_context, strict=True)
    assert compiled.warnings == []
    assert "xychart" not in doc.rendered_markdown and "pie showData" in compiled.rendered_markdown
    assert compiled.parsed.title == doc.title


WORKSPACE_FORM = '''---
id: custom-release
name: "Кастомный релиз"
doc_kind: report
description: "Проверка релиза по метрикам"
inputs_schema:
  - alias: training
    label: "Обучение"
    required: true
    accepted_kinds: [ml_training]
  - alias: notes
    label: Заметки
    required: false
detect_rules: {"kinds": ["ml_training"], "require_keys": ["metrics"], "min_items": 1, "base_score": 0.4}
transforms:
  - op: dict_to_table
    as: custom_metrics
    source: training.metrics
    key_col: "Метрика"
    val_col: "Значение"
  - op: diff_metrics
    as: custom_diff
    left: training.metrics
    right: training.metrics
    left_label: A
    right_label: B
    lower_is_better: [latency_ms, accuracy]
---
# [[title]]

> [[purpose]]

## Метрики

[[TABLE.custom_metrics]]

[[TABLE.custom_diff]]

[[JSON.notes]]
'''


def test_load_workspace_forms_parse_nested_frontmatter_and_generate(tmp_path: Path) -> None:
    forms_dir = tmp_path / "forms"
    forms_dir.mkdir()
    (forms_dir / "custom-release.form.md").write_text(WORKSPACE_FORM, encoding="utf-8")
    (forms_dir / "broken.form.md").write_text("---\nid: broken\n", encoding="utf-8")
    loaded = load_workspace_forms(tmp_path)
    assert [form.id for form in loaded] == ["custom-release"]
    form = loaded[0]
    assert form.name == "Кастомный релиз" and form.doc_kind == "report" and form.source == "workspace"
    assert [slot.alias for slot in form.inputs] == ["training", "notes"]
    assert form.inputs[0].required is True and form.inputs[0].accepted_kinds == ("ml_training",)
    assert form.inputs[1].required is False
    assert form.detect_rules == {"kinds": ["ml_training"], "require_keys": ["metrics"], "min_items": 1, "base_score": 0.4}
    assert len(form.transforms) == 2 and form.transforms[0]["op"] == "dict_to_table"
    assert form.transforms[1]["lower_is_better"] == ["latency_ms", "accuracy"]
    assert "# [[title]]" in form.template_markdown

    combined = list_forms(loaded)
    assert "custom-release" in [f.id for f in combined] and "ml-training-report" in [f.id for f in combined]
    recs = detect_forms([{"alias": "training", "data": _training()}], custom_forms=loaded)
    assert "custom-release" in [r["id"] for r in recs]
    assert recs[0]["id"] == "ml-training-report"  # встроенная с более высокой оценкой

    doc = generate_document_from_form(
        "custom-release",
        [{"alias": "training", "data": _training()}, {"alias": "notes", "data": {"release": "1.0"}}],
        title="Релиз 1.0",
        custom_forms=loaded,
    )
    assert doc.warnings == []
    assert doc.title == "Релиз 1.0"
    assert "|accuracy|0.87|" in doc.rendered_markdown
    assert "|Метрика|A|B|Δ|Δ%|Итог|" in doc.rendered_markdown
    assert '"release": "1.0"' in doc.rendered_markdown
    assert doc.relator_context["_relator_sources"]["form_id"] == "custom-release"

    # Пользовательский mix может ссылаться на результаты form_mix и переопределять их.
    doc_mix = generate_document_from_form(
        "custom-release",
        [{"alias": "training", "data": _training()}, {"alias": "notes", "data": {"a": 1}}],
        mix=[{"op": "dict_to_table", "as": "custom_metrics", "source": "training.hyperparams"}],
        custom_forms=loaded,
    )
    assert doc_mix.warnings == []
    assert "|batch_size|32|" in doc_mix.rendered_markdown
    override_rows = doc_mix.relator_context["custom_metrics"]
    assert {"Параметр": "batch_size", "Значение": 32} in override_rows
    assert all(row["Параметр"] != "accuracy" for row in override_rows)
    assert doc_mix.relator_context["_relator_sources"]["mix"][0]["as"] == "custom_metrics"

    # Без custom_forms форма не видна.
    with pytest.raises(TemplateError):
        generate_document_from_form("custom-release", [{"alias": "training", "data": _training()}])
    # load_workspace_forms на каталоге без forms/ — пусто.
    assert load_workspace_forms(tmp_path / "nope") == []


def test_parse_form_markdown_inline_json_like_and_quoted_values() -> None:
    text = '''---
id: inline-form
name: 'Inline: форма'
doc_kind: doc
description: >
  Многострочное
  описание
inputs: [{"alias": "data", "label": "Данные", "required": true, "accepted_kinds": ["custom"]}]
detect_rules: {"any_items": true, "min_items": 1}
transforms: [{"op": "dict_to_table", "as": "tbl", "source": "data", "key_col": "K", "val_col": "V"}]
---
# [[title]]

[[TABLE.tbl]]
'''
    form = parse_form_markdown(text, default_id="fallback")
    assert form.id == "inline-form"
    assert form.name == "Inline: форма"
    assert form.description == "Многострочное описание"
    assert [slot.alias for slot in form.inputs] == ["data"] and form.inputs[0].accepted_kinds == ("custom",)
    assert form.detect_rules == {"any_items": True, "min_items": 1}
    assert form.transforms[0]["op"] == "dict_to_table"
    fallback = parse_form_markdown("---\nname: Без ID\n---\n# [[title]]\n", default_id="from-file")
    assert fallback.id == "from-file"
    with pytest.raises(TemplateError):
        parse_form_markdown("# Нет frontmatter\n")
    with pytest.raises(TemplateError):
        parse_form_markdown("---\nid: x\n---\n   \n")


def test_cli_form_list_detect_generate(tmp_path: Path, capsys) -> None:
    specs_dir = tmp_path / "specs"
    (specs_dir / "forms").mkdir(parents=True)
    (specs_dir / "forms" / "custom-release.form.md").write_text(WORKSPACE_FORM, encoding="utf-8")
    training_path = tmp_path / "training.json"
    training_path.write_text(json.dumps(_training()), encoding="utf-8")
    baseline_path = tmp_path / "baseline.json"
    baseline_path.write_text(json.dumps(_baseline()), encoding="utf-8")
    mix_path = tmp_path / "mix.json"
    mix_path.write_text(json.dumps([{"op": "dict_to_table", "as": "extra_hp", "source": "training.hyperparams"}]), encoding="utf-8")

    assert cli.main(["form", "list", "--json", "--dir", str(specs_dir)]) == 0
    payload = json.loads(capsys.readouterr().out)
    ids = [item["id"] for item in payload["items"]]
    assert "ml-training-report" in ids and "custom-release" in ids and "universal-json-doc" in ids
    custom = next(item for item in payload["items"] if item["id"] == "custom-release")
    assert custom["source"] == "workspace" and custom["inputs"][0]["alias"] == "training" and custom["inputs"][0]["required"] is True
    ml = next(item for item in payload["items"] if item["id"] == "ml-training-report")
    assert ml["source"] == "builtin" and ml["doc_kind"] == "report" and ml["template_markdown"]

    assert cli.main(["form", "list"]) == 0
    human = capsys.readouterr().out
    assert "ml-training-report" in human and "qa-benchmark-report" in human

    assert cli.main(["form", "detect", str(training_path), "--json"]) == 0
    detected = json.loads(capsys.readouterr().out)
    assert detected["items"][0]["kind"] == "ml_training"
    assert detected["items"][0]["alias"] == "training"
    assert detected["detected_forms"][0]["id"] == "ml-training-report"

    assert cli.main(["form", "detect", str(training_path), str(baseline_path)]) == 0
    text = capsys.readouterr().out
    assert "ml-training-report" in text and "kind=ml_training" in text

    out_path = tmp_path / "out" / "report.md"
    assert cli.main([
        "form", "generate", "ml-training-report",
        "--item", f"training={training_path}",
        "--item", f"baseline={baseline_path}",
        "--mix", str(mix_path),
        "-o", str(out_path),
        "--compiled",
        "--write-context",
        "--json",
    ]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["ok"] is True and result["form_id"] == "ml-training-report"
    assert result["output"] == str(out_path)
    assert "xychart-beta" in result["rendered_markdown"]
    assert "[[TABLE.metrics_diff]]" in result["source_markdown"]
    assert result["relator_context"]["extra_hp"]
    assert result["relator_context"]["_relator_sources"]["mix"][0]["as"] == "extra_hp"
    written = out_path.read_text(encoding="utf-8")
    assert "xychart-beta" in written and "|Метрика|Baseline|Current|Δ|Δ%|Итог|" in written
    ctx_path = out_path.with_name("report.relator-context.json")
    assert ctx_path.is_file()
    ctx = json.loads(ctx_path.read_text(encoding="utf-8"))
    assert ctx["training"]["model"]["name"] == "Detector" and ctx["_relator_sources"]["form_id"] == "ml-training-report"

    # Без --compiled выводится исходный Relator Markdown с плейсхолдерами.
    src_out = tmp_path / "source.md"
    assert cli.main(["form", "generate", "qa-benchmark-report", "--item", f"results={training_path}", "-o", str(src_out)]) == 0
    capsys.readouterr()
    source_text = src_out.read_text(encoding="utf-8")
    assert "spec_format: relator-spec/v1" in source_text and "[[TABLE.cases_table]]" in source_text

    # Проектная форма из --dir.
    assert cli.main(["form", "generate", "custom-release", "--dir", str(specs_dir), "--item", f"training={training_path}", "--compiled"]) == 0
    assert "|accuracy|0.87|" in capsys.readouterr().out

    # Ошибки: неизвестная форма, нет обязательного входа, битый файл.
    assert cli.main(["form", "generate", "unknown-form", "--item", f"training={training_path}", "--json"]) == 1
    err = json.loads(capsys.readouterr().out)
    assert err["ok"] is False and "unknown-form" in err["error"]
    assert cli.main(["form", "generate", "ml-training-report", "--item", f"baseline={baseline_path}"]) == 1
    assert "training" in capsys.readouterr().err
    assert cli.main(["form", "detect", str(tmp_path / "missing.json"), "--json"]) == 1
