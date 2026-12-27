from __future__ import annotations

import math

import pytest

from relator import TemplateError, digest_json_item
from relator.composer import (
    MAX_ITEMS,
    MAX_RESULT_LINES,
    MAX_RULES,
    MIX_OPS,
    compose_items,
    normalize_alias,
)


def _training() -> dict:
    return {
        "model": {"name": "Detector", "version": "2.0", "task": "detection"},
        "hyperparams": {"lr": 0.0003, "batch_size": 32, "optimizer": {"name": "adam", "wd": 0.01}},
        "metrics": {"accuracy": 0.87, "loss": 0.31, "latency_ms": 120, "wer": 0.12},
        "epochs": [
            {"epoch": 1, "loss": 0.9, "accuracy": 0.6},
            {"epoch": 2, "loss": 0.5, "accuracy": 0.8},
            {"epoch": 3, "loss": 0.4, "accuracy": 0.85},
        ],
        "confusion_matrix": {"labels": ["A", "B"], "matrix": [[8, 2], [1, 9]]},
        "top_errors": [
            {"input": "x1", "expected": "A", "predicted": "B", "score": 0.9},
            {"input": "x2", "expected": "B", "predicted": "A", "score": 0.4},
        ],
    }


def _baseline() -> dict:
    return {
        "model": {"name": "DetectorOld", "version": "1.0", "task": "detection"},
        "hyperparams": {"lr": 0.001, "batch_size": 32, "optimizer": {"name": "adam", "wd": 0.02}},
        "metrics": {"accuracy": 0.82, "loss": 0.36, "latency_ms": 110, "wer": 0.15},
    }


def _compose(mix_rules, items=None):
    items = items or [{"alias": "training", "data": _training()}, {"alias": "baseline", "data": _baseline()}]
    return compose_items(items, mix=mix_rules)


def test_normalize_alias_and_reserved() -> None:
    assert normalize_alias("training") == "training"
    assert normalize_alias("my-run 2") == "my_run_2"
    assert normalize_alias("1st run") == "item_1st_run"
    assert normalize_alias("--x--") == "x"
    for bad in ("_items_meta", "_digested", "_relator_sources", "_hidden", "", "   ", None):
        with pytest.raises(TemplateError):
            normalize_alias(bad)


def test_limits_items_rules_and_result_lines() -> None:
    with pytest.raises(TemplateError, match="Too many items"):
        compose_items([{"alias": f"i{i}", "data": {}} for i in range(MAX_ITEMS + 1)])
    rules = [{"op": "dict_to_table", "as": f"t{i}", "source": "training"} for i in range(MAX_RULES + 1)]
    with pytest.raises(TemplateError, match="Too many mix rules"):
        compose_items([{"alias": "training", "data": {"a": 1}}], mix=rules)
    # > 2000 строк в JSON-результате правила: правило отбрасывается с warning, остальные живут.
    result = _compose(
        [
            {"op": "query_list", "as": "huge", "source": "training.top_errors", "where": [{"field": "score", "op": "gte", "value": 0}]},
            {"op": "dict_to_table", "as": "ok", "source": "training.hyperparams"},
        ],
        items=[{"alias": "training", "data": {"top_errors": [{"i": i, "score": i, "s": "x" * 20} for i in range(600)], "hyperparams": {"lr": 0.1}}}],
    )
    assert "huge" not in result.context
    assert any("huge" in w for w in result.warnings)
    assert result.context["ok"] == [{"Параметр": "lr", "Значение": 0.1}]
    assert MAX_RESULT_LINES == 2000
    # Лимит 1 MiB на JSON-item.
    from relator.composer import MAX_JSON_ITEM_BYTES

    with pytest.raises(TemplateError, match="too large"):
        compose_items([{"alias": "big", "data": {"blob": "x" * MAX_JSON_ITEM_BYTES}}])


def test_dict_to_table_flatten_and_raw() -> None:
    res = _compose([{"op": "dict_to_table", "as": "hp", "source": "training.hyperparams"}])
    rows = res.context["hp"]
    assert {"Параметр": "optimizer.name", "Значение": "adam"} in rows
    assert {"Параметр": "lr", "Значение": 0.0003} in rows
    flat = _compose([{"op": "dict_to_table", "as": "hp", "source": "training.hyperparams", "flatten": False, "key_col": "K", "val_col": "V"}])
    by_key = {row["K"]: row["V"] for row in flat.context["hp"]}
    assert by_key["lr"] == 0.0003
    assert '"name":"adam"' in by_key["optimizer"]
    # dotted path и корневой alias
    wrong = _compose([{"op": "dict_to_table", "as": "hp", "source": "training.missing"}])
    assert "hp" not in wrong.context and wrong.warnings


def test_diff_metrics_columns_lower_is_better_and_labels() -> None:
    res = _compose(
        [
            {
                "op": "diff_metrics",
                "as": "diff",
                "left": "baseline.metrics",
                "right": "training.metrics",
                "left_label": "Baseline",
                "right_label": "Current",
            }
        ]
    )
    rows = {row["Метрика"]: row for row in res.context["diff"]}
    assert list(rows["accuracy"].keys()) == ["Метрика", "Baseline", "Current", "Δ", "Δ%", "Итог"]
    assert rows["accuracy"]["Δ"] == pytest.approx(0.05)
    assert rows["accuracy"]["Δ%"] == pytest.approx(6.1)
    assert rows["accuracy"]["Итог"] == "лучше"  # accuracy: больше = лучше
    assert rows["loss"]["Итог"] == "лучше" and rows["loss"]["Δ"] == pytest.approx(-0.05)
    assert rows["latency_ms"]["Итог"] == "хуже" and rows["latency_ms"]["Δ"] == pytest.approx(10.0)
    assert rows["wer"]["Итог"] == "лучше"

    # Без суффикса .metrics — объект-item с вложенным metrics тоже принимается.
    res2 = _compose(
        [{"op": "diff_metrics", "as": "diff", "left": "baseline", "right": "training", "left_label": "Было", "right_label": "Стало"}],
        items=[{"alias": "training", "data": _training()}, {"alias": "baseline", "data": {**_baseline(), "metrics": {"accuracy": 0.5, "loss": 0.6}}}],
    )
    rows2 = {row["Метрика"]: row for row in res2.context["diff"]}
    assert rows2["accuracy"]["Было"] == 0.5 and rows2["accuracy"]["Стало"] == 0.87 and rows2["accuracy"]["Итог"] == "лучше"
    assert rows2["loss"]["Итог"] == "лучше"  # loss 0.6 -> 0.31: меньше = лучше
    res_worse = _compose(
        [{"op": "diff_metrics", "as": "diff", "left": "a", "right": "b"}],
        items=[{"alias": "a", "data": {"metrics": {"loss": 0.2, "accuracy": 0.9}}}, {"alias": "b", "data": {"metrics": {"loss": 0.3, "accuracy": 0.8}}}],
    )
    worse_rows = {row["Метрика"]: row for row in res_worse.context["diff"]}
    assert worse_rows["loss"]["Итог"] == "хуже" and worse_rows["accuracy"]["Итог"] == "хуже"
    assert "latency_ms" in rows2 and rows2["latency_ms"]["Было"] == "—" and rows2["latency_ms"]["Δ"] == "—"

    # Явный lower_is_better переопределяет эвристику.
    res3 = _compose(
        [{"op": "diff_metrics", "as": "diff", "left": "baseline.metrics", "right": "training.metrics", "lower_is_better": ["accuracy"]}]
    )
    rows3 = {row["Метрика"]: row for row in res3.context["diff"]}
    assert rows3["accuracy"]["Итог"] == "хуже"
    assert rows3["loss"]["Итог"] == "лучше"
    # Нулевая база: Δ% не считается; равные значения: «без изменений».
    res4 = _compose(
        [{"op": "diff_metrics", "as": "diff", "left": "a", "right": "b"}],
        items=[{"alias": "a", "data": {"metrics": {"x": 0.0, "y": 2.0, "nan": float("nan"), "str": "n/a"}}}, {"alias": "b", "data": {"metrics": {"x": 1.0, "y": 2.0, "nan": 1.0}}}],
    )
    rows4 = {row["Метрика"]: row for row in res4.context["diff"]}
    assert rows4["x"]["Δ%"] == "—"
    assert rows4["y"]["Итог"] == "без изменений" and rows4["y"]["Δ"] == 0.0
    assert "nan" not in rows4 and "str" not in rows4


def test_diff_dicts_only_changed_and_labels() -> None:
    res = _compose([{"op": "diff_dicts", "as": "hp_diff", "left": "baseline.hyperparams", "right": "training.hyperparams"}])
    rows = {row["Параметр"]: row for row in res.context["hp_diff"]}
    assert set(rows) == {"lr", "optimizer.wd"}
    assert rows["lr"]["Baseline"] == 0.001 and rows["lr"]["Current"] == 0.0003
    assert rows["lr"]["Изменение"].startswith("-")
    assert rows["optimizer.wd"]["Current"] == 0.01
    all_rows = _compose(
        [{"op": "diff_dicts", "as": "hp_diff", "left": "baseline.hyperparams", "right": "training.hyperparams", "only_changed": False}]
    ).context["hp_diff"]
    by_name = {row["Параметр"]: row for row in all_rows}
    assert by_name["batch_size"]["Изменение"] == "без изменений"
    added = _compose(
        [{
            "op": "diff_dicts",
            "as": "d",
            "left": "a",
            "right": "b",
            "left_label": "L",
            "right_label": "R",
            **{"only_changed": True},
        }],
        items=[{"alias": "a", "data": {"x": 1, "gone": True}}, {"alias": "b", "data": {"x": 1, "new": "v"}}],
    ).context["d"]
    statuses = {row["Параметр"]: row["Изменение"] for row in added}
    assert statuses == {"gone": "удалено", "new": "добавлено"}


def test_series_chart_dotted_paths_and_output_shape() -> None:
    chart = _compose(
        [
            {
                "op": "series_chart",
                "as": "loss_chart",
                "source": "training.epochs",
                "x": "epoch",
                "y": ["loss", "accuracy"],
                "title": "Эпохи",
                "y_label": "Значение",
                "chart_type": "line",
            }
        ]
    ).context["loss_chart"]
    assert chart["kind"] == "xychart"
    assert chart["title"] == "Эпохи" and chart["y_label"] == "Значение"
    assert chart["x"] == [1, 2, 3]
    assert chart["series"][0]["name"] == "loss" and chart["series"][0]["values"] == [0.9, 0.5, 0.4]
    assert chart["series"][1]["type"] == "line" and chart["series"][1]["values"] == [0.6, 0.8, 0.85]
    # source — объект, x/y — вложенные пути относительно него.
    chart2 = _compose(
        [{"op": "series_chart", "as": "c", "source": "training", "x": "epochs.epoch", "y": "epochs.loss", "chart_type": "bar", "y_min": 0, "y_max": 1}]
    ).context["c"]
    assert chart2["series"][0]["type"] == "bar" and chart2["series"][0]["values"] == [0.9, 0.5, 0.4]
    assert chart2["series"][0]["name"] == "loss"
    assert chart2["y_min"] == 0 and chart2["y_max"] == 1
    # Отсутствующий источник: ошибка -> warning, данные не появляются.
    bad = _compose([{"op": "series_chart", "as": "bad", "source": "missing.epochs", "x": "epoch", "y": "loss"}])
    assert "bad" not in bad.context and bad.warnings
    # Явный список series с индивидуальными типами.
    manual = _compose([{"op": "series_chart", "as": "manual", "labels": ["a", "b"], "series": [{"name": "loss", "type": "line", "values": [1, 2]}, {"name": "count", "type": "bar", "values": [3, 4]}]}]).context["manual"]
    assert [s["type"] for s in manual["series"]] == ["line", "bar"]
    assert manual["x"] == ["a", "b"]
    # optional: пустой chart-словарь (валидная деградация без warning).
    opt = _compose([{"op": "series_chart", "as": "empty_chart", "source": "missing.epochs", "x": "epoch", "y": "loss", "title": "Нет данных", "optional": True}])
    assert opt.warnings == [] and opt.context["empty_chart"]["series"] == []


def test_confusion_table_formats_and_labels_source() -> None:
    res = _compose([{"op": "confusion_table", "as": "cm", "source": "training.confusion_matrix"}]).context["cm"]
    assert res[0]["Истина \\ Прогноз"] == "A"
    assert res[0]["A"] == 8 and res[0]["B"] == 2
    assert res[1]["A"] == 1 and res[1]["B"] == 9
    flat = _compose(
        [{"op": "confusion_table", "as": "cm", "source": "m"}],
        items=[{"alias": "m", "data": {"labels": ["x", "y", "z"], "values": [1, 2, 3, 4, 5, 6, 7, 8, 9]}}],
    ).context["cm"]
    assert flat[2]["z"] == 9 and flat[0]["y"] == 2
    records = _compose(
        [{"op": "confusion_table", "as": "cm", "source": "records"}],
        items=[{"alias": "records", "data": [{"actual": "yes", "predicted": "yes", "count": 3}, {"actual": "yes", "predicted": "no", "count": 1}, {"actual": "no", "predicted": "yes", "count": 2}]}],
    ).context["cm"]
    assert records[0]["yes"] == 3 and records[0]["no"] == 1 and records[1]["yes"] == 2 and records[1]["no"] == 0
    by_source = _compose(
        [{"op": "confusion_table", "as": "cm", "source": "raw_matrix", "labels_source": "names"}],
        items=[{"alias": "raw_matrix", "data": [[5, 1], [2, 6]]}, {"alias": "names", "data": {"labels": ["cat", "dog"]}}],
    ).context["cm"]
    assert by_source[0]["cat"] == 5 and by_source[1]["dog"] == 6


def test_merge_lists_and_join_lists() -> None:
    merged = _compose(
        [{"op": "merge_lists", "as": "all", "sources": ["training.top_errors", "extra_items"], "tag_field": "origin"}],
        items=[
            {"alias": "training", "data": _training()},
            {"alias": "extra_items", "data": [{"input": "x3", "score": 0.1}, "raw-scalar"]},
        ],
    ).context["all"]
    assert len(merged) == 4
    assert merged[0]["origin"] == "training.top_errors" and merged[0]["input"] == "x1"
    assert merged[2]["origin"] == "extra_items" and merged[2]["input"] == "x3"
    assert merged[3] == {"origin": "extra_items", "value": "raw-scalar"}

    items = [
        {"alias": "left", "data": [{"id": 1, "name": "A", "score": 10}, {"id": 2, "name": "B", "score": 20}]},
        {"alias": "right", "data": [{"id": 2, "pts": 5, "score": 99}, {"id": 3, "pts": 7}]},
    ]
    joined = compose_items(items, mix=[{"op": "join_lists", "as": "j", "left": "left", "right": "right", "on": "id", "how": "left"}]).context["j"]
    assert len(joined) == 2
    assert joined[0] == {"id": 1, "name": "A", "score": 10}
    assert joined[1]["id"] == 2 and joined[1]["name"] == "B" and joined[1]["score"] == 99 and joined[1]["pts"] == 5
    inner = compose_items(
        items,
        mix=[{"op": "join_lists", "as": "j", "left": "left", "right": "right", "left_on": "id", "right_on": "id", "how": "inner", "right_prefix": "r_"}],
    ).context["j"]
    assert len(inner) == 1 and inner[0]["r_pts"] == 5 and inner[0]["r_score"] == 99 and inner[0]["r_id"] == 2
    assert inner[0]["score"] == 20 and inner[0]["id"] == 2
    bad_join = compose_items(items, mix=[{"op": "join_lists", "as": "j", "left": "left", "right": "right"}])
    assert "j" not in bad_join.context and any("join_lists" in w for w in bad_join.warnings)


def test_merge_objects_override_and_keep_deep() -> None:
    items = [
        {"alias": "a", "data": {"cfg": {"x": 1, "nested": {"a": 1, "b": 2}}, "name": "A"}},
        {"alias": "b", "data": {"cfg": {"x": 2, "nested": {"b": 3, "c": 4}}, "name": "B", "new": True}},
    ]
    override = compose_items(items, mix=[{"op": "merge_objects", "as": "m", "sources": ["a.cfg", "b.cfg"], "strategy": "override"}]).context["m"]
    assert override == {"x": 2, "nested": {"a": 1, "b": 3, "c": 4}}
    keep = compose_items(items, mix=[{"op": "merge_objects", "as": "m", "sources": ["a.cfg", "b.cfg"], "strategy": "keep"}]).context["m"]
    assert keep == {"x": 1, "nested": {"a": 1, "b": 2, "c": 4}}
    # Исходные объекты не мутированы.
    assert items[0]["data"]["cfg"]["nested"]["b"] == 2


def test_query_list_where_sort_limit_pick() -> None:
    items = [{"alias": "training", "data": _training()}]
    rows = compose_items(
        items,
        mix=[{
            "op": "query_list",
            "as": "q",
            "source": "training.top_errors",
            "where": [{"field": "score", "op": "gte", "value": 0.5}, {"field": "predicted", "op": "neq", "value": "A"}],
            "sort_by": "score",
            "desc": True,
            "limit": 1,
            "pick": ["input", "score"],
        }],
    ).context["q"]
    assert rows == [{"input": "x1", "score": 0.9}]
    rows_all = compose_items(
        items,
        mix=[{"op": "query_list", "as": "q", "source": "training.epochs", "where": [{"field": "loss", "op": "lt", "value": 0.6}], "sort_by": "epoch"}],
    ).context["q"]
    assert [row["epoch"] for row in rows_all] == [2, 3]
    ops_item = {"alias": "rows", "data": [{"name": "alpha", "v": 1, "tags": ["x", "y"]}, {"name": "beta", "v": 2, "tags": ["z"]}, {"name": "alphabet", "v": 3, "tags": []}]}
    for where, expected in [
        ({"field": "name", "op": "contains", "value": "alpha"}, ["alpha", "alphabet"]),
        ({"field": "tags", "op": "contains", "value": "z"}, ["beta"]),
        ({"field": "v", "op": "gt", "value": 1}, ["beta", "alphabet"]),
        ({"field": "v", "op": "lte", "value": 1}, ["alpha"]),
        ({"field": "name", "op": "neq", "value": "alpha"}, ["beta", "alphabet"]),
    ]:
        got = compose_items([ops_item], mix=[{"op": "query_list", "as": "q", "source": "rows", "where": [where]}]).context["q"]
        assert [row["name"] for row in got] == expected
    bad = compose_items([ops_item], mix=[{"op": "query_list", "as": "q", "source": "rows", "where": [{"field": "v", "op": "regex", "value": ".*"}]}])
    assert "q" not in bad.context and bad.warnings


def test_aggregate_group_by_and_metric_functions() -> None:
    data = {"rows": [
        {"team": "a", "score": 10, "ok": 1},
        {"team": "a", "score": 20, "ok": 0},
        {"team": "b", "score": 5, "ok": 1},
        {"team": "b", "score": "bad", "ok": 1},
    ]}
    rules = [
        {
            "op": "aggregate",
            "as": "agg",
            "source": "rows",
            "group_by": "team",
            "metrics": [
                {"field": "score", "fn": "count", "as": "n"},
                {"field": "score", "fn": "sum", "as": "total"},
                {"field": "score", "fn": "avg", "as": "mean"},
                {"field": "score", "fn": "min", "as": "lo"},
                {"field": "score", "fn": "max", "as": "hi"},
                {"fn": "count", "as": "rows"},
            ],
        },
        {"op": "aggregate", "as": "total", "source": "rows", "metrics": [{"fn": "count", "as": "n"}, {"field": "score", "fn": "avg", "as": "avg"}]},
    ]
    res = compose_items([{"alias": "rows", "data": data["rows"]}], mix=rules)
    assert res.warnings == []
    by_group = {row["team"]: row for row in res.context["agg"]}
    assert by_group["a"] == {"team": "a", "n": 2, "total": 30, "mean": 15.0, "lo": 10.0, "hi": 20.0, "rows": 2}
    assert by_group["b"]["n"] == 2 and by_group["b"]["total"] == 5 and by_group["b"]["mean"] == 5.0 and by_group["b"]["rows"] == 2
    assert res.context["total"] == [{"n": 4, "avg": 11.666667}]
    empty = compose_items([{"alias": "rows", "data": []}], mix=[{"op": "aggregate", "as": "a", "source": "rows", "metrics": [{"fn": "count", "as": "n"}]}]).context["a"]
    assert empty == [{"n": 0}]
    bad = compose_items([{"alias": "rows", "data": data["rows"]}], mix=[{"op": "aggregate", "as": "a", "source": "rows", "metrics": [{"fn": "median", "field": "score"}]}])
    assert "a" not in bad.context and bad.warnings


def test_compose_context_metadata_and_bad_rule_is_warning() -> None:
    res = compose_items(
        [
            {"alias": "my-training", "data": _training(), "title": "Обучение", "item_id": "id-1", "source": "file:training.json"},
            {"alias": "baseline", "data": _baseline()},
        ],
        mix=[
            {"op": "dict_to_table", "as": "hp", "source": "my_training.hyperparams"},
            {"op": "no_such_op", "as": "nope"},
            {"op": "diff_metrics", "as": "missing", "left": "nope.nothing", "right": "baseline.metrics"},
            {"as": "no_op"},
            {"op": "dict_to_table", "as": "_items_meta", "source": "baseline"},
            {"op": "dict_to_table", "as": "after_errors", "source": "baseline.metrics"},
        ],
    )
    assert "my_training" in res.context and "my-training" not in res.context
    assert res.items_meta["my_training"]["title"] == "Обучение"
    assert res.items_meta["my_training"]["item_id"] == "id-1"
    assert res.items_meta["my_training"]["source"] == "file:training.json"
    assert res.items_meta["baseline"]["kind"] == "ml_training"
    assert "_digested" in res.context and "my_training" in res.context["_digested"]
    assert res.context["_items_meta"]["my_training"]["alias"] == "my_training"
    assert res.context["_digested"]["my_training"]["kind"] == "ml_training"
    assert "after_errors" in res.context and "hp" in res.context
    assert "nope" not in res.context and "missing" not in res.context
    assert len(res.warnings) >= 4
    assert any("no_such_op" in w for w in res.warnings)
    assert res.context["_items_meta"]["my_training"]["title"] == "Обучение"  # reserved key не перезаписан
    assert any(f["id"] == "ml-training-report" for f in res.detected_forms)
    assert set(MIX_OPS) == {
        "aggregate", "confusion_table", "dict_to_table", "diff_dicts", "diff_metrics",
        "join_lists", "merge_lists", "merge_objects", "query_list", "series_chart",
    }


def test_compose_rejects_bad_items_and_aliases() -> None:
    with pytest.raises(TemplateError):
        compose_items([{"alias": "a", "data": 1}, {"alias": "a", "data": 2}])
    with pytest.raises(TemplateError):
        compose_items([{"alias": "_digested", "data": 1}])
    with pytest.raises(TemplateError):
        compose_items([{"alias": "a"}])
    with pytest.raises(TemplateError):
        compose_items([{"alias": "a", "data": 1}, "not-a-mapping"])  # type: ignore[list-item]


def test_digest_kinds_summary_derived_and_detected_forms() -> None:
    training = digest_json_item(_training())
    assert training["kind"] == "ml_training"
    assert training["summary"]["kind"] == "ml_training"
    assert "\n" not in training["summary"]["text"]
    assert "Detector" in training["summary"]["text"]
    kpis = {kpi["label"]: kpi["value"] for kpi in training["summary"]["kpis"]}
    assert kpis["accuracy"] == 0.87 and kpis["loss"] == 0.31
    assert training["summary"]["counts"]["epochs"] == 3 and training["summary"]["counts"]["metrics"] == 4
    assert "metrics_table" in training["derived"] and "hyperparams_table" in training["derived"]
    assert training["derived"]["epochs_chart"]["kind"] == "xychart"
    assert training["derived"]["confusion_table"][0]["A"] == 8
    assert training["detected_forms"] and training["detected_forms"][0]["id"] == "ml-training-report"

    qa = digest_json_item({"cases": [{"name": "a", "status": "passed"}, {"name": "b", "status": "failed"}, {"name": "c", "status": "passed"}], "metrics": {"pass_rate": 0.66}})
    assert qa["kind"] == "benchmark"
    assert qa["derived"]["status_pie"] == {
        "kind": "pie",
        "title": "Распределение статусов",
        "items": [{"label": "passed", "value": 2}, {"label": "failed", "value": 1}],
    }
    assert qa["summary"]["counts"]["cases"] == 3
    assert any(f["id"] == "qa-benchmark-report" for f in qa["detected_forms"])
    qa_list = digest_json_item([{"name": "a", "status": "passed"}, {"name": "b", "status": "skipped"}])
    assert qa_list["kind"] == "benchmark" and qa_list["derived"]["status_pie"]["items"][1]["label"] == "skipped"

    report = digest_json_item({"tests": [{"name": "t1", "status": "passed"}], "passed": 1, "failed": 0})
    assert report["kind"] == "test_report"
    assert report["derived"]["status_pie"]["items"][0]["value"] == 1
    assert any(f["id"] == "qa-benchmark-report" for f in report["detected_forms"])

    api = digest_json_item({
        "openapi": "3.1.0",
        "info": {"title": "Users API", "version": "1.0.0"},
        "paths": {
            "/users": {
                "get": {"summary": "List users"},
                "post": {"operationId": "createUser"},
            },
            "/users/{id}": {"delete": {"description": "Delete user\nwith notes"}},
        },
        "components": {"schemas": {"User": {"type": "object", "properties": {"id": {"type": "integer"}, "pet": {"$ref": "#/components/schemas/Pet"}}}, "Pet": {"type": "object", "properties": {"name": {"type": "string"}}}}},
    })
    assert api["kind"] == "api_schema"
    assert [(r["method"], r["path"]) for r in api["derived"]["endpoints_table"]] == [("GET", "/users"), ("POST", "/users"), ("DELETE", "/users/{id}")]
    assert api["derived"]["endpoints_table"][1]["summary"] == "createUser"
    assert "\n" not in api["derived"]["endpoints_table"][2]["summary"]
    assert api["derived"]["endpoints_diagram"]["kind"] == "flowchart"
    assert api["derived"]["er_diagram"]["kind"] == "er" and len(api["derived"]["er_diagram"]["entities"]) == 2
    assert {r["schema"] for r in api["derived"]["schemas_table"]} == {"User", "Pet"}
    assert any(f["id"] == "api-data-spec" for f in api["detected_forms"])
    endpoints_only = digest_json_item({"endpoints": [{"method": "get", "path": "/health", "summary": "Health"}]})
    assert endpoints_only["kind"] == "api_schema" and endpoints_only["derived"]["endpoints_table"][0]["method"] == "GET"

    arch = digest_json_item({"components": [{"name": "api"}, {"name": "db"}], "connections": [{"from": "api", "to": "db"}]})
    assert arch["kind"] == "architecture"
    assert arch["summary"]["counts"]["components"] == 2

    assert digest_json_item({"foo": "bar"})["kind"] == "custom"
    assert digest_json_item(42)["kind"] == "custom"
    assert digest_json_item({"a": 1}, hint_kind="benchmark")["kind"] == "benchmark"
    assert digest_json_item({"a": 1}, hint_kind="weird")["kind"] == "custom"
    assert kpis and math.isfinite(kpis["accuracy"])
