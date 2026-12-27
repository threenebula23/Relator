from __future__ import annotations

import copy
from pathlib import Path

import pytest

from relator import TemplateError, compile_spec, resolve_basic_path, resolve_context_path
from relator.engine import render_template
from relator.resolver import LoopInfo
from relator.template_manifest import build_template_manifest


def _training() -> dict:
    return {
        "model": {"name": "Detector", "version": "2.1"},
        "metrics": {"accuracy": 0.87, "loss": 0.31},
        "epochs": [
            {"epoch": 1, "loss": 0.9, "accuracy": 0.6},
            {"epoch": 2, "loss": 0.5, "accuracy": 0.8},
            {"epoch": 3, "loss": 0.4, "accuracy": 0.85},
        ],
        "items": ["alpha", "beta"],
        "tree": {"src": {"main.py": None}, "README.md": None},
        "chart": {"kind": "xychart", "title": "Loss", "x": ["e1", "e2"], "series": [{"values": [0.9, 0.5]}]},
        "pie": {"kind": "pie", "title": "Статусы", "items": [{"label": "ok", "value": 3}, {"label": "bad", "value": 1}]},
    }


def test_resolve_context_path_strips_modes_and_indexes_lists() -> None:
    ctx = {"training": _training()}
    value, modes = resolve_context_path(["training", "epochs", "NUMBERED"], ctx, {"NUMBERED", "HTML"})
    assert isinstance(value, list) and len(value) == 3
    assert modes == ["NUMBERED"]
    assert resolve_context_path(["training", "epochs", "0", "loss"], ctx, set()) == (0.9, [])
    assert resolve_context_path(["training", "metrics", "accuracy"], ctx, set()) == (0.87, [])
    with pytest.raises(TemplateError):
        resolve_context_path(["training", "missing"], ctx, set())
    with pytest.raises(TemplateError):
        resolve_context_path(["training", "epochs", "9", "loss"], ctx, set())


def test_resolve_basic_path_numeric_index_and_loop_i_segment() -> None:
    ctx = {"training": _training()}
    assert resolve_basic_path("training.epochs.1.loss", [ctx]) == 0.5
    loop = LoopInfo(var_name="training.epochs", seq=ctx["training"]["epochs"], index=2)
    assert resolve_basic_path("training.epochs.i.loss", [{"training.epochs": ctx["training"]["epochs"][2]}, ctx], [loop]) == 0.4
    assert resolve_basic_path("training.epochs.loss", [{"training.epochs": ctx["training"]["epochs"][2]}, ctx], [loop]) == 0.4
    assert resolve_basic_path("epochs.accuracy", [{"training.epochs": ctx["training"]["epochs"][2]}, ctx], [loop]) == 0.85
    # Родительский объект в корневом контексте не перезаписан.
    assert isinstance(ctx["training"]["epochs"], list)
    assert resolve_basic_path("training.model.name", [{"training.epochs": ctx["training"]["epochs"][2]}, ctx], [loop]) == "Detector"


def test_nested_namespaces_table_list_tree_json_uml(tmp_path: Path) -> None:
    ctx = {"training": _training()}
    table = render_template("[[TABLE.training.epochs]]", ctx, tmp_path, "md")
    assert "|epoch|loss|accuracy|" in table
    assert "|2|0.5|0.8|" in table
    numbered = render_template("[[TABLE.training.epochs.NUMBERED]]", ctx, tmp_path, "md")
    assert "|#|epoch|loss|accuracy|" in numbered
    html = render_template("[[TABLE.training.epochs.HTML]]", ctx, tmp_path, "md")
    assert "<table><thead><tr><th>epoch</th>" in html
    assert render_template("[[LIST.training.items]]", ctx, tmp_path, "md") == "- alpha\n- beta"
    assert render_template("[[ENUM.training.items]]", ctx, tmp_path, "md") == "1. alpha\n2. beta"
    tree = render_template("[[TREE.training.tree.COMPACT]]", ctx, tmp_path, "md")
    assert "README.md" in tree and "src/" in tree and "main.py" in tree
    raw_json = render_template("[[JSON.training.model.RAW]]", ctx, tmp_path, "md")
    assert '"name": "Detector"' in raw_json and not raw_json.startswith("```")
    inline_json = render_template("[[JSON.training.model.INLINE]]", ctx, tmp_path, "md")
    assert '"name": "Detector"' in inline_json and "\n" not in inline_json.strip("`json\n")
    uml_raw = render_template("[[UML.training.chart.RAW]]", ctx, tmp_path, "md")
    assert uml_raw.startswith("xychart-beta") and "line [0.9, 0.5]" in uml_raw
    mermaid = render_template("[[MERMAID.training.pie]]", ctx, tmp_path, "md")
    assert "```mermaid\npie showData" in mermaid and '"ok" : 3' in mermaid


def test_flat_keys_and_unknown_modes_compatibility(tmp_path: Path) -> None:
    ctx = {"rows": [{"k": "a", "v": 1}], "raw": {"kind": "pie", "items": {"A": 1}}, "cfg": {"x": 1}}
    assert render_template("[[TABLE.rows]]", ctx, tmp_path, "md") == "|k|v|\n|---|---|\n|a|1|"
    assert render_template("[[TABLE.rows.NUMBERED]]", ctx, tmp_path, "md").startswith("|#|k|v|")
    assert render_template("[[JSON.cfg]]", ctx, tmp_path, "md").startswith("```json\n{")
    assert "pie showData" in render_template("[[UML.raw.RAW]]", ctx, tmp_path, "md")
    # Имя переменной, совпадающее с названием режима, не съедается: RAW — это режим, а не имя.
    raw_text = render_template("[[JSON.raw.RAW]]", ctx, tmp_path, "md")
    assert '"kind": "pie"' in raw_text and not raw_text.startswith("```")
    assert render_template("[[JSON.raw]]", ctx, tmp_path, "md").startswith("```json")
    with pytest.raises(TemplateError):
        render_template("[[TABLE.rows.BOGUS]]", ctx, tmp_path, "md")


def test_dotted_loop_uses_current_item_and_keeps_root_intact(tmp_path: Path) -> None:
    ctx = {"training": _training()}
    before = copy.deepcopy(ctx)
    tpl = (
        "%%len=training.epochs%%\n"
        "- [[training.epochs.i.epoch]] | [[training.epochs.i.loss]] | [[training.epochs.loss]] | "
        "[[ITEM.loss]] | [[training.epochs.KEYS]] | [[training.epochs.VALUES]] | [[CELL.ONE]]/[[CELL.COUNT]]\n"
        "%%\n"
    )
    out = render_template(tpl, ctx, tmp_path, "md")
    assert "- 1 | 0.9 | 0.9 | 0.9 | epoch|loss|accuracy | 1|0.9|0.6 | 1/3" in out
    assert "- 2 | 0.5 | 0.5 | 0.5 |" in out
    assert "- 3 | 0.4 | 0.4 | 0.4 |" in out
    assert ctx == before
    assert isinstance(ctx["training"]["epochs"], list)


def test_compile_spec_dotted_loop_and_manifest(tmp_path: Path) -> None:
    src = (
        "---\nspec_format: relator-spec/v1\ntitle: T\n---\n# T\n\n"
        "[[TABLE.training.epochs]]\n\n"
        "%%len=training.epochs%%\n"
        "### Сценарий: Эпоха [[training.epochs.i.epoch]]\n"
        "- **Дано:** loss [[training.epochs.i.loss]] ([[ITEM.loss]])\n"
        "- **Когда:** идёт обучение\n"
        "- **Тогда:** accuracy [[training.epochs.accuracy]]\n"
        "%%\n"
    )
    manifest = build_template_manifest(src)
    assert manifest["len_loop_vars"] == ["training.epochs"]
    assert manifest["context_keys"] == ["training"]
    assert "training.epochs.i.loss" in manifest["placeholders_requiring_loop"]
    compiled = compile_spec(src, context={"training": _training()}, strict=True)
    assert compiled.warnings == []
    assert "|1|0.9|0.6|" in compiled.rendered_markdown
    assert "### Сценарий: Эпоха 3" in compiled.rendered_markdown
    assert "- **Дано:** loss 0.4 (0.4)" in compiled.rendered_markdown
    assert [s["title"] for s in compiled.parsed.scenarios] == ["Эпоха 1", "Эпоха 2", "Эпоха 3"]
    # Корневой ключ остался исходным объектом.
    assert compiled.parsed.scenarios[0]["then"] == "accuracy 0.6"


def test_compile_spec_missing_dotted_loop_is_warning_not_crash() -> None:
    src = "%%len=training.missing%%\n- [[ITEM]]\n%%\n\n[[known]]\n"
    compiled = compile_spec(src, context={"training": {}, "known": "да"})
    assert "%%len=training.missing%%" in compiled.rendered_markdown
    assert "да" in compiled.rendered_markdown
    assert any("training.missing" in w for w in compiled.warnings)
    with pytest.raises(TemplateError):
        compile_spec(src, context={"training": {}, "known": "да"}, strict=True)
