from __future__ import annotations

from typing import Optional

import pytest
from pydantic import BaseModel
from sqlalchemy import Column, ForeignKey, Integer, MetaData, String, Table
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from relator import TemplateError, render_state_matrix, render_uml
from relator.engine import render_template
from relator.template_manifest import build_template_manifest


def test_uml_raw_mermaid_modes() -> None:
    src = "sequenceDiagram\n    A->>B: ping"
    assert render_uml(src) == f"```mermaid\n{src}\n```"
    assert render_uml(src, mode="RAW") == src
    html = render_uml(src, template_kind="html")
    assert '<pre class="mermaid">' in html and "A-&gt;&gt;B: ping" in html
    summary = render_uml(src, mode="SUMMARY")
    assert "sequence" in summary
    with pytest.raises(TemplateError):
        render_uml("   ")
    with pytest.raises(TemplateError):
        render_uml(src, mode="MATRIX")


def test_uml_sequence_with_fragments_and_actors() -> None:
    spec = {
        "kind": "sequence",
        "autonumber": True,
        "actors": [{"id": "u", "label": "Пользователь"}],
        "participants": [{"id": "api", "label": "API"}, "DB"],
        "messages": [
            {"from": "u", "to": "api", "label": "POST /pay", "type": "sync", "activate": True},
            {
                "fragment": "alt",
                "label": "Валидно",
                "steps": [{"from": "api", "to": "DB", "label": "save()", "type": "async"}],
                "else_label": "Ошибка",
                "else_steps": [{"from": "api", "to": "u", "label": "422", "type": "error"}],
            },
            {"note": "Идемпотентный ключ", "over": "api"},
            {"from": "api", "to": "u", "label": "200 OK", "type": "return", "deactivate": True},
        ],
    }
    out = render_uml(spec, mode="RAW")
    assert "sequenceDiagram" in out
    assert "autonumber" in out
    assert "actor u as Пользователь" in out
    assert "u->>+api: POST /pay" in out
    assert "alt Валидно" in out and "else Ошибка" in out and "end" in out
    assert "api-)DB: save()" in out
    assert "api-xu: 422" in out
    assert "Note right of api: Идемпотентный ключ" in out
    assert "api-->>-u: 200 OK" in out


def test_uml_class_relations_and_multiplicities() -> None:
    spec = {
        "kind": "class",
        "classes": [
            {"name": "IDetector", "stereotype": "interface", "methods": [{"name": "process", "params": ["frame: Frame"], "type": "Alert"}]},
            {"name": "Zone", "attributes": [{"visibility": "private", "name": "points", "type": "list[Point]"}]},
            "Point",
        ],
        "relations": [
            {"from": "Zone", "to": "Point", "type": "composition", "from_mult": "1", "to_mult": "3..*", "label": "contains"},
            {"from": "IDetector", "to": "Zone", "type": "dependency", "label": "checks"},
            {"from": "Zone", "to": "Point", "type": "aggregation"},
            {"from": "Zone", "to": "Point", "type": "inheritance"},
            {"from": "IDetector", "to": "Zone", "type": "realization"},
            {"from": "Zone", "to": "Point", "type": "association"},
        ],
        "notes": [{"for": "Zone", "text": "Минимум 3 точки"}],
    }
    out = render_uml(spec, mode="RAW")
    assert "classDiagram" in out
    assert "<<interface>>" in out
    assert "+process(frame: Frame) Alert" in out
    assert "-points: list[Point]" in out
    assert 'Zone "1" *-- "3..*" Point : contains' in out
    assert "<.." in out and "o--" in out and "<|--" in out and "<|.." in out and " -- " in out
    assert 'note for Zone "Минимум 3 точки"' in out


def test_uml_state_and_matrix() -> None:
    spec = {
        "kind": "state",
        "initial": "Connecting",
        "final": ["Failed"],
        "states": [
            {"id": "Connecting", "label": "Подключение"},
            {"id": "Active", "composite": [{"id": "Streaming"}]},
            "Failed",
        ],
        "events": ["frames", "timeout"],
        "transitions": [
            {"from": "Connecting", "to": "Active", "event": "frames", "action": "notify()"},
            {"from": "Connecting", "to": "Connecting", "event": "timeout", "guard": "attempts < 3", "action": "attempts++"},
            {"from": "Connecting", "to": "Failed", "event": "timeout", "guard": "attempts >= 3"},
            {"from": "Active", "to": "Failed", "event": "timeout"},
        ],
    }
    dsl = render_uml(spec, mode="RAW")
    assert "stateDiagram-v2" in dsl
    assert "[*] --> Connecting" in dsl
    assert "state Active {" in dsl
    assert "Connecting --> Active : frames / notify()" in dsl
    assert "Connecting --> Connecting : timeout [attempts < 3] / attempts++" in dsl

    matrix = render_state_matrix(spec)
    assert "| Состояние \\ Событие | frames | timeout |" in matrix
    assert "-> Active / notify()" in matrix
    assert "— (не задано)" in matrix
    assert "Пробелы в матрице состояний" in matrix


@pytest.mark.parametrize(
    ("spec", "expected_snippet"),
    [
        (
            {
                "kind": "er",
                "entities": [{"name": "ORDER", "fields": [{"name": "id", "type": "uuid", "pk": True}]}],
                "relations": [{"from": "ORDER", "to": "ITEM", "cardinality": "||--o{", "label": "has"}],
            },
            "erDiagram",
        ),
        (
            {
                "kind": "activity",
                "swimlanes": [{"id": "op", "label": "Оператор", "nodes": [{"id": "s", "label": "Старт", "shape": "start"}]}],
                "nodes": [{"id": "d", "label": "Ок?", "shape": "decision"}],
                "edges": [{"from": "s", "to": "d", "label": "проверка"}],
            },
            "subgraph op",
        ),
        (
            {
                "kind": "dfd",
                "externals": ["Camera"],
                "processes": ["Detect"],
                "stores": ["Archive"],
                "flows": [{"from": "Camera", "to": "Detect", "label": "frame"}],
            },
            "classDef store",
        ),
        (
            {
                "kind": "usecase",
                "system": "Perimeter",
                "actors": ["Operator"],
                "usecases": ["Review", "Play"],
                "links": [{"from": "Operator", "to": "Review"}],
                "includes": [{"from": "Review", "to": "Play"}],
            },
            "«include»",
        ),
        (
            {
                "kind": "component",
                "components": [{"id": "core", "label": "Core", "provides": ["IAlert"], "requires": ["IArchive"]}],
                "links": [{"from": "ui", "to": "core", "interface": "IAlert"}],
            },
            "provides: IAlert",
        ),
        (
            {
                "kind": "deployment",
                "nodes": [{"id": "srv", "label": "Server", "env": "Linux", "artifacts": ["core.exe"], "spof": True}],
                "links": [{"from": "arm", "to": "srv", "protocol": "gRPC/TLS"}],
            },
            "classDef spof",
        ),
        (
            {
                "kind": "c4",
                "level": "container",
                "boundary": "Halvo",
                "elements": [
                    {"id": "dev", "label": "Developer", "kind": "person"},
                    {"id": "api", "label": "API", "kind": "container", "tech": "FastAPI"},
                    {"id": "db", "label": "DB", "kind": "db", "tech": "PostgreSQL"},
                ],
                "relations": [{"from": "dev", "to": "api", "label": "Uses", "tech": "HTTPS"}],
            },
            "classDef c4db",
        ),
    ],
)
def test_uml_all_diagram_kinds(spec: dict, expected_snippet: str) -> None:
    out = render_uml(spec, mode="RAW")
    assert expected_snippet in out


def test_engine_and_manifest_uml_namespace(tmp_path) -> None:
    tpl = "[[UML.flow]]\n\n[[UML.fsm.MATRIX]]\n\n[[MERMAID.raw.RAW]]"
    manifest = build_template_manifest(tpl)
    assert manifest["context_keys"] == ["flow", "fsm", "raw"]
    ctx = {
        "flow": {"kind": "flowchart", "nodes": [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}], "edges": [{"from": "a", "to": "b"}]},
        "fsm": {"kind": "state", "states": ["S1", "S2"], "transitions": [{"from": "S1", "to": "S2", "event": "go"}]},
        "raw": "graph LR\n  X-->Y",
    }
    rendered = render_template(tpl, ctx, tmp_path, "md")
    assert "```mermaid\nflowchart TD" in rendered
    assert "| Состояние \\ Событие | go |" in rendered
    assert "graph LR\n  X-->Y" in rendered


def test_pydantic_and_orm_auto_uml(tmp_path) -> None:
    class Address(BaseModel):
        city: str

    class User(BaseModel):
        name: str
        address: Address
        tags: list[str] = []

    md = render_template("[[PYDANTIC.User.UML]]", {"User": User}, tmp_path, "md")
    assert "```mermaid\nclassDiagram" in md
    assert "class User {" in md and "class Address {" in md
    assert "User *-- Address : address" in md

    meta = MetaData()
    orders = Table(
        "orders",
        meta,
        Column("id", Integer, primary_key=True),
        Column("customer_id", Integer, ForeignKey("customers.id"), nullable=False),
    )
    customers = Table(
        "customers",
        meta,
        Column("id", Integer, primary_key=True),
        Column("name", String(50)),
    )
    er = render_template("[[ORM.db.UML]]", {"db": meta}, tmp_path, "md")
    assert "```mermaid\nerDiagram" in er
    assert "orders {" in er and "customers {" in er
    assert 'orders }o--|| customers : "customer_id"' in er
    assert render_template("[[ORM.orders.UML_RAW]]", {"orders": orders, "customers": customers}, tmp_path, "md").startswith("erDiagram")


def test_uml_unknown_mode_rejected_and_mermaid_mode_alias() -> None:
    spec = {"kind": "state", "states": ["A", "B"], "transitions": [{"from": "A", "to": "B", "event": "go"}]}
    default = render_uml(spec)
    assert default == render_uml(spec, mode="MERMAID") == render_uml(spec, mode="mermaid")
    assert default.startswith("```mermaid\nstateDiagram-v2")
    html = render_uml(spec, mode="MERMAID", template_kind="html")
    assert html.startswith('<pre class="mermaid">stateDiagram-v2')
    assert "A --&gt; B : go" in html
    for bad_mode in ("BOGUS", "TABLE"):
        with pytest.raises(TemplateError):
            render_uml(spec, mode=bad_mode)
        with pytest.raises(TemplateError):
            render_uml("stateDiagram-v2\n    A --> B", mode=bad_mode)


def test_pydantic_and_orm_auto_uml_lists_optional_and_mapped_classes(tmp_path) -> None:
    class Address(BaseModel):
        city: str
        zip_code: Optional[str] = None

    class Tag(BaseModel):
        name: str

    class User(BaseModel):
        name: str
        address: Optional[Address] = None
        tags: list[Tag] = []
        addresses: list[Address] = []

    dsl = render_template("[[PYDANTIC.models.UML_RAW]]", {"models": [User, Tag]}, tmp_path, "md")
    assert dsl.startswith("classDiagram")
    assert "class User {" in dsl and "class Address {" in dsl and "class Tag {" in dsl
    assert "+address?: Address|null" in dsl
    assert "+zip_code?: string|null" in dsl
    assert "User *-- Address : address" in dsl
    assert 'User *-- "0..*" Tag : tags' in dsl
    assert 'User *-- "0..*" Address : addresses' in dsl

    class Base(DeclarativeBase):
        pass

    class Customer(Base):
        __tablename__ = "customers"
        id: Mapped[int] = mapped_column(primary_key=True)

    class Order(Base):
        __tablename__ = "orders"
        id: Mapped[int] = mapped_column(primary_key=True)
        customer_id: Mapped[Optional[int]] = mapped_column(ForeignKey("customers.id"), nullable=True)

    er = render_template("[[ORM.Order.UML_RAW]]", {"Order": Order}, tmp_path, "md")
    assert er.startswith("erDiagram")
    assert "orders {" in er and "orders }o--o| customers" in er
    er_list = render_template("[[ORM.tables.UML_RAW]]", {"tables": [Order, Customer]}, tmp_path, "md")
    assert er_list.startswith("erDiagram")
    assert "orders {" in er_list and "customers {" in er_list
    assert 'orders }o--o| customers : "customer_id"' in er_list


def test_uml_xychart_modes_and_filtering() -> None:
    import math

    from relator.uml import detect_diagram_kind

    spec = {
        "kind": "xychart",
        "title": 'Loss "train"',
        "x": ["a", "b", "c", "d", "e", "f", "g"],
        "y_label": "loss",
        "y_min": 0,
        "series": [
            {"name": "loss", "type": "line", "values": [1, float("nan"), "2.5", float("inf"), None, "bad", 3]},
        ],
    }
    raw = render_uml(spec, mode="RAW")
    assert raw.startswith("xychart-beta")
    assert 'title "Loss \'train\'"' in raw
    assert "x-axis [a, c, g]" in raw
    assert 'y-axis "loss" 0 --> 3' in raw
    assert "line [1, 2.5, 3]" in raw
    assert "nan" not in raw.lower() and "inf" not in raw.lower() and "bad" not in raw
    fenced = render_uml(spec)
    assert fenced.startswith("```mermaid\nxychart-beta")
    html = render_uml(spec, template_kind="html")
    assert '<pre class="mermaid">xychart-beta' in html
    summary = render_uml(spec, mode="SUMMARY")
    assert "xychart" in summary and "series" in summary
    assert detect_diagram_kind(raw) == "xychart"


def test_uml_xychart_multi_series_and_missing_data() -> None:
    spec = {
        "kind": "xychart",
        "title": "Train",
        "labels": ["e1", "e2"],
        "series": [
            {"name": "loss", "type": "line", "values": [0.9, 0.5]},
            {"name": "accuracy", "type": "bar", "values": [0.6, 0.8]},
        ],
    }
    raw = render_uml(spec, mode="RAW")
    assert "xychart-beta" in raw
    assert "x-axis [e1, e2]" in raw
    assert "line [0.9, 0.5]" in raw and "bar [0.6, 0.8]" in raw
    assert "y-axis 0.5 --> 0.9" in raw
    single = render_uml({"kind": "xychart", "values": [1, 2, 3], "chart_type": "bar"}, mode="RAW")
    assert "bar [1, 2, 3]" in single and "x-axis [1, 2, 3]" in single
    empty = render_uml({"kind": "xychart", "title": "Пусто", "series": []}, mode="MERMAID")
    assert empty == ""
    all_bad = render_uml({"kind": "xychart", "values": [float("nan"), None, "x", float("-inf")]}, mode="RAW")
    assert all_bad == ""
    summary = render_uml({"kind": "xychart", "title": "Пусто", "series": []}, mode="SUMMARY")
    assert "xychart" in summary


def test_uml_pie_modes_items_and_data_filtering() -> None:
    from relator.uml import detect_diagram_kind

    spec = {
        "kind": "pie",
        "title": "Статусы",
        "items": [
            {"label": "passed", "value": 10},
            {"label": "failed", "value": 2},
            {"label": "negative", "value": -5},
            {"label": "nan", "value": float("nan")},
            {"label": "inf", "value": float("inf")},
            {"label": "none", "value": None},
            {"label": "text", "value": "abc"},
            {"label": "zero", "value": 0},
        ],
    }
    raw = render_uml(spec, mode="RAW")
    assert raw.startswith("pie showData")
    assert 'title "Статусы"' in raw
    assert '"passed" : 10' in raw and '"failed" : 2' in raw and '"zero" : 0' in raw
    for junk in ("negative", "nan", "inf", '"none"', "text", "-5"):
        assert junk not in raw
    assert render_uml(spec).startswith("```mermaid\npie showData")
    assert render_uml(spec, mode="SUMMARY").find("pie") >= 0
    assert detect_diagram_kind(raw) == "pie"
    from_data = render_uml({"kind": "pie", "data": {"A": 3, "B": "1.5", "C": -1, "D": "x"}}, mode="RAW")
    assert '"A" : 3' in from_data and '"B" : 1.5' in from_data
    assert '"C" :' not in from_data and '"D" :' not in from_data
    assert render_uml({"kind": "pie", "items": [{"label": "bad", "value": -1}]}, mode="RAW") == ""
    assert render_uml({"kind": "pie", "data": {}, "title": "empty"}, mode="SUMMARY").find("pie") >= 0
