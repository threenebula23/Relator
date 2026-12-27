from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from typing import Any

from .errors import TemplateError

_ID_SANITIZE_RE = re.compile(r"[^A-Za-z0-9_]+")
_MERMAID_HEADER_RE = re.compile(
    r"^\s*(?:"
    r"sequenceDiagram|classDiagram|stateDiagram(?:-v2)?|erDiagram|"
    r"flowchart\b|graph\b|C4(?:Context|Container|Component|Dynamic|Deployment)\b|"
    r"gantt\b|mindmap\b|timeline\b|gitGraph\b|journey\b|pie\b|quadrantChart\b|"
    r"requirementDiagram\b|block-beta\b|xychart-beta\b|zenuml\b|sankey-beta\b"
    r")",
    re.MULTILINE,
)

_CLASS_REL_ARROWS: dict[str, str] = {
    "association": "--",
    "directed": "-->",
    "aggregation": "o--",
    "composition": "*--",
    "inheritance": "<|--",
    "generalization": "<|--",
    "realization": "<|..",
    "implements": "<|..",
    "dependency": "<..",
}

_STATE_EVENTS_MISSING_LABEL = "— (не задано)"
_SUPPORTED_MODES = ("", "MERMAID", "RAW", "MATRIX", "SUMMARY")


def _safe_id(raw: Any, fallback: str = "n") -> str:
    text = str(raw or "").strip()
    cleaned = _ID_SANITIZE_RE.sub("_", text).strip("_")
    if not cleaned:
        return fallback
    if cleaned[0].isdigit():
        cleaned = f"n_{cleaned}"
    return cleaned


def _esc_label(raw: Any) -> str:
    return str(raw if raw is not None else "").replace('"', "'").replace("\n", "<br/>").strip()


def _esc_cell(raw: Any) -> str:
    return str(raw if raw is not None else "").replace("|", "\\|").replace("\n", " ").strip()


def _as_list(val: Any) -> list[Any]:
    if val is None:
        return []
    if isinstance(val, (str, bytes)):
        return [val]
    if isinstance(val, Sequence):
        return list(val)
    return [val]


def _wrap_mermaid(dsl: str, mode: str, template_kind: str) -> str:
    body = dsl.strip()
    mode_u = (mode or "").upper()
    if mode_u == "RAW":
        return body
    if template_kind == "html":
        escaped = body.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        return f'<pre class="mermaid">{escaped}</pre>\n'
    return f"```mermaid\n{body}\n```"


def _render_sequence_steps(steps: list[Any], indent: str = "    ") -> list[str]:
    lines: list[str] = []
    for step in steps:
        if not isinstance(step, Mapping):
            continue
        if "fragment" in step or step.get("type") in ("alt", "opt", "loop", "par", "critical", "break"):
            frag = str(step.get("fragment") or step.get("type") or "opt").lower()
            label = str(step.get("label") or "").strip()
            branches = step.get("branches")
            if isinstance(branches, list) and branches:
                for idx, branch in enumerate(branches):
                    if not isinstance(branch, Mapping):
                        continue
                    b_label = str(branch.get("label") or "").strip()
                    kw = frag if idx == 0 else ("and" if frag == "par" else "else")
                    lines.append(f"{indent}{kw} {b_label}".rstrip())
                    lines.extend(_render_sequence_steps(_as_list(branch.get("steps")), indent + "    "))
                lines.append(f"{indent}end")
                continue
            lines.append(f"{indent}{frag} {label}".rstrip())
            lines.extend(_render_sequence_steps(_as_list(step.get("steps")), indent + "    "))
            else_steps = step.get("else_steps")
            if else_steps:
                else_label = str(step.get("else_label") or "").strip()
                kw = "and" if frag == "par" else "else"
                lines.append(f"{indent}{kw} {else_label}".rstrip())
                lines.extend(_render_sequence_steps(_as_list(else_steps), indent + "    "))
            lines.append(f"{indent}end")
            continue
        if "note" in step:
            over = step.get("over") or step.get("participant") or ""
            pos = step.get("position") or ("over" if "," in str(over) else "right of")
            lines.append(f"{indent}Note {pos} {over}: {step['note']}")
            continue
        src = _safe_id(step.get("from"), "A")
        dst = _safe_id(step.get("to"), "B")
        msg = str(step.get("label") or step.get("message") or "").strip()
        mtype = str(step.get("type") or "sync").lower()
        if mtype == "async":
            arrow = "-)"
        elif mtype in ("return", "reply"):
            arrow = "-->>"
        elif mtype in ("error", "fail"):
            arrow = "-x"
        elif mtype == "async_return":
            arrow = "--)"
        else:
            arrow = "->>"
        activate = bool(step.get("activate"))
        deactivate = bool(step.get("deactivate"))
        suffix = "+" if activate else ("-" if deactivate else "")
        lines.append(f"{indent}{src}{arrow}{suffix}{dst}: {msg}")
    return lines


def _gen_sequence(spec: Mapping[str, Any]) -> str:
    lines: list[str] = ["sequenceDiagram"]
    if spec.get("autonumber"):
        lines.append("    autonumber")
    for actor in _as_list(spec.get("actors")):
        if isinstance(actor, Mapping):
            aid = _safe_id(actor.get("id") or actor.get("name"))
            label = str(actor.get("label") or actor.get("name") or aid)
            lines.append(f"    actor {aid} as {_esc_label(label)}")
        else:
            aid = _safe_id(actor)
            lines.append(f"    actor {aid} as {_esc_label(actor)}")
    for part in _as_list(spec.get("participants")):
        if isinstance(part, Mapping):
            pid = _safe_id(part.get("id") or part.get("name"))
            label = str(part.get("label") or part.get("name") or pid)
            kind = str(part.get("kind") or "participant").lower()
            kw = "actor" if kind == "actor" else "participant"
            lines.append(f"    {kw} {pid} as {_esc_label(label)}")
        else:
            pid = _safe_id(part)
            lines.append(f"    participant {pid} as {_esc_label(part)}")
    messages = _as_list(spec.get("messages"))
    if messages:
        lines.extend(_render_sequence_steps(messages))
    for frag in _as_list(spec.get("fragments")):
        if isinstance(frag, Mapping):
            item = dict(frag)
            if "fragment" not in item and "type" not in item:
                item["fragment"] = "alt"
            lines.extend(_render_sequence_steps([item]))
    return "\n".join(lines)


def _format_class_member(member: Any) -> str:
    if isinstance(member, Mapping):
        vis = str(member.get("visibility") or "+").strip()
        if vis in ("public", "+"):
            prefix = "+"
        elif vis in ("private", "-"):
            prefix = "-"
        elif vis in ("protected", "#"):
            prefix = "#"
        elif vis in ("package", "~"):
            prefix = "~"
        else:
            prefix = vis
        name = str(member.get("name") or "").strip()
        mtype = str(member.get("type") or "").strip()
        if "params" in member or member.get("kind") == "method":
            params = member.get("params") or ""
            if isinstance(params, list):
                params = ", ".join(str(p) for p in params)
            ret = f" {mtype}" if mtype else ""
            return f"{prefix}{name}({params}){ret}"
        return f"{prefix}{name}: {mtype}" if mtype else f"{prefix}{name}"
    return str(member).strip()


def _gen_class(spec: Mapping[str, Any]) -> str:
    lines: list[str] = ["classDiagram"]
    if spec.get("direction"):
        lines.append(f"    direction {spec['direction']}")
    for cls in _as_list(spec.get("classes")):
        if isinstance(cls, str):
            lines.append(f"    class {_safe_id(cls)}")
            continue
        if not isinstance(cls, Mapping):
            continue
        cid = _safe_id(cls.get("name") or cls.get("id"))
        stereotype = str(cls.get("stereotype") or "").strip()
        attrs = _as_list(cls.get("attributes") or cls.get("fields"))
        methods = _as_list(cls.get("methods") or cls.get("operations"))
        if not stereotype and not attrs and not methods:
            lines.append(f"    class {cid}")
            continue
        lines.append(f"    class {cid} {{")
        if stereotype:
            lines.append(f"        <<{stereotype}>>")
        for attr in attrs:
            lines.append(f"        {_format_class_member(attr)}")
        for method in methods:
            text = _format_class_member(method)
            if "(" not in text:
                text = f"{text}()"
            lines.append(f"        {text}")
        lines.append("    }")
    for rel in _as_list(spec.get("relations")):
        if not isinstance(rel, Mapping):
            continue
        src = _safe_id(rel.get("from"))
        dst = _safe_id(rel.get("to"))
        rtype = str(rel.get("type") or "association").lower()
        arrow = _CLASS_REL_ARROWS.get(rtype, "--")
        from_mult = str(rel.get("from_mult") or "").strip()
        to_mult = str(rel.get("to_mult") or "").strip()
        label = str(rel.get("label") or "").strip()
        # For inheritance/realization/dependency Mermaid draws arrow head on left (`Parent <|-- Child`)
        # when using `<|--`, so accept user writing `from: Parent, to: Child` OR invert for `extends`/`implements`.
        left_mult = f' "{_esc_label(from_mult)}"' if from_mult else ""
        right_mult = f' "{_esc_label(to_mult)}"' if to_mult else ""
        suffix = f" : {label}" if label else ""
        lines.append(f"    {src}{left_mult} {arrow}{right_mult} {dst}{suffix}")
    for note in _as_list(spec.get("notes")):
        if isinstance(note, Mapping):
            target = note.get("for") or note.get("class")
            text = _esc_label(note.get("text"))
            if target:
                lines.append(f'    note for {_safe_id(target)} "{text}"')
            else:
                lines.append(f'    note "{text}"')
        else:
            lines.append(f'    note "{_esc_label(note)}"')
    return "\n".join(lines)


def _format_transition_label(tr: Mapping[str, Any]) -> str:
    event = str(tr.get("event") or "").strip()
    guard = str(tr.get("guard") or "").strip()
    action = str(tr.get("action") or "").strip()
    parts: list[str] = []
    if event:
        parts.append(event)
    if guard:
        parts.append(f"[{guard}]" if not guard.startswith("[") else guard)
    label = " ".join(parts)
    if action:
        label = f"{label} / {action}" if label else f"/ {action}"
    return label


def _emit_states(states: list[Any], indent: str = "    ") -> list[str]:
    lines: list[str] = []
    for st in states:
        if isinstance(st, str):
            sid = _safe_id(st)
            lines.append(f"{indent}{sid}")
            continue
        if not isinstance(st, Mapping):
            continue
        sid = _safe_id(st.get("id") or st.get("name"))
        label = str(st.get("label") or "").strip()
        if label and label != sid:
            lines.append(f'{indent}state "{_esc_label(label)}" as {sid}')
        composite = _as_list(st.get("composite") or st.get("states"))
        if composite:
            lines.append(f"{indent}state {sid} {{")
            if st.get("initial"):
                lines.append(f"{indent}    [*] --> {_safe_id(st['initial'])}")
            lines.extend(_emit_states(composite, indent + "    "))
            for sub_tr in _as_list(st.get("transitions")):
                if isinstance(sub_tr, Mapping):
                    s_from = "[*]" if sub_tr.get("from") in (None, "*", "[*]") else _safe_id(sub_tr.get("from"))
                    s_to = "[*]" if sub_tr.get("to") in (None, "*", "[*]") else _safe_id(sub_tr.get("to"))
                    lbl = _format_transition_label(sub_tr)
                    lines.append(f"{indent}    {s_from} --> {s_to}" + (f" : {lbl}" if lbl else ""))
            lines.append(f"{indent}}}")
        elif not label:
            lines.append(f"{indent}{sid}")
    return lines


def _gen_state(spec: Mapping[str, Any]) -> str:
    lines: list[str] = ["stateDiagram-v2"]
    initial = spec.get("initial")
    if initial:
        lines.append(f"    [*] --> {_safe_id(initial)}")
    lines.extend(_emit_states(_as_list(spec.get("states"))))
    for tr in _as_list(spec.get("transitions")):
        if not isinstance(tr, Mapping):
            continue
        src = "[*]" if tr.get("from") in (None, "*", "[*]") else _safe_id(tr.get("from"))
        dst = "[*]" if tr.get("to") in (None, "*", "[*]") else _safe_id(tr.get("to"))
        lbl = _format_transition_label(tr)
        lines.append(f"    {src} --> {dst}" + (f" : {lbl}" if lbl else ""))
    finals = spec.get("final")
    if finals:
        for fin in _as_list(finals):
            lines.append(f"    {_safe_id(fin)} --> [*]")
    return "\n".join(lines)


def _flatten_state_ids(states: list[Any]) -> list[str]:
    result: list[str] = []
    for st in states:
        if isinstance(st, str):
            sid = _safe_id(st)
            if sid not in result:
                result.append(sid)
        elif isinstance(st, Mapping):
            sid = _safe_id(st.get("id") or st.get("name"))
            composite = _as_list(st.get("composite") or st.get("states"))
            if composite:
                result.extend(s for s in _flatten_state_ids(composite) if s not in result)
            elif sid not in result:
                result.append(sid)
    return result


def render_state_matrix(spec: Mapping[str, Any]) -> str:
    if not isinstance(spec, Mapping) or str(spec.get("kind") or "").lower() != "state":
        raise TemplateError("UML MATRIX mode requires a dict with kind='state'.")
    transitions = [t for t in _as_list(spec.get("transitions")) if isinstance(t, Mapping)]
    states = _flatten_state_ids(_as_list(spec.get("states")))
    for tr in transitions:
        src = tr.get("from")
        if src not in (None, "*", "[*]"):
            sid = _safe_id(src)
            if sid not in states:
                states.append(sid)
    events: list[str] = []
    for ev in _as_list(spec.get("events")):
        ev_s = str(ev).strip()
        if ev_s and ev_s not in events:
            events.append(ev_s)
    for tr in transitions:
        ev_s = str(tr.get("event") or "").strip()
        if ev_s and ev_s not in events:
            events.append(ev_s)
    if not states or not events:
        raise TemplateError("State matrix requires at least one state and one event.")

    cell_map: dict[tuple[str, str], list[str]] = {}
    for tr in transitions:
        src = tr.get("from")
        ev = str(tr.get("event") or "").strip()
        if src in (None, "*", "[*]") or not ev:
            continue
        dst = "[*]" if tr.get("to") in (None, "*", "[*]") else _safe_id(tr.get("to"))
        guard = str(tr.get("guard") or "").strip()
        action = str(tr.get("action") or "").strip()
        desc = f"-> {dst}"
        if guard:
            desc += f" [{guard}]" if not guard.startswith("[") else f" {guard}"
        if action:
            desc += f" / {action}"
        cell_map.setdefault((_safe_id(src), ev), []).append(desc)

    header = ["Состояние \\ Событие", *[_esc_cell(e) for e in events]]
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join(["---"] * len(header)) + " |",
    ]
    missing_count = 0
    for st in states:
        row = [f"**{_esc_cell(st)}**"]
        for ev in events:
            entries = cell_map.get((st, ev))
            if not entries:
                missing_count += 1
                row.append(_STATE_EVENTS_MISSING_LABEL)
            else:
                row.append(_esc_cell("; ".join(entries)))
        lines.append("| " + " | ".join(row) + " |")
    if missing_count:
        lines.append("")
        lines.append(f"> Пробелы в матрице состояний: {missing_count} необработанных пар(ы) «состояние × событие».")
    return "\n".join(lines)


def _gen_er(spec: Mapping[str, Any]) -> str:
    lines: list[str] = ["erDiagram"]
    for ent in _as_list(spec.get("entities")):
        if isinstance(ent, str):
            lines.append(f"    {_safe_id(ent)} {{")
            lines.append("    }")
            continue
        if not isinstance(ent, Mapping):
            continue
        eid = _safe_id(ent.get("name") or ent.get("id"))
        lines.append(f"    {eid} {{")
        for fld in _as_list(ent.get("fields") or ent.get("columns")):
            if not isinstance(fld, Mapping):
                lines.append(f"        string {_safe_id(fld)}")
                continue
            ftype = str(fld.get("type") or "string").replace(" ", "_")
            fname = _safe_id(fld.get("name"))
            markers: list[str] = []
            if fld.get("pk") or fld.get("primary_key"):
                markers.append("PK")
            if fld.get("fk") or fld.get("foreign_key"):
                markers.append("FK")
            if fld.get("uk") or fld.get("unique"):
                markers.append("UK")
            parts = [ftype, fname]
            if markers:
                parts.append(",".join(markers))
            comment = str(fld.get("comment") or "").strip()
            if comment:
                parts.append(f'"{_esc_label(comment)}"')
            lines.append("        " + " ".join(parts))
        lines.append("    }")
    for rel in _as_list(spec.get("relations")):
        if not isinstance(rel, Mapping):
            continue
        src = _safe_id(rel.get("from"))
        dst = _safe_id(rel.get("to"))
        card = str(rel.get("cardinality") or "||--o{").strip()
        label = _esc_label(rel.get("label") or "rel")
        lines.append(f'    {src} {card} {dst} : "{label}"')
    return "\n".join(lines)


def _node_shape(nid: str, label: str, shape: str) -> str:
    esc = _esc_label(label or nid)
    sh = shape.lower()
    if sh == "start":
        return f'{nid}(["{esc or "Старт"}"])'
    if sh == "end":
        return f'{nid}((("{esc or "Конец"}")))'
    if sh == "decision":
        return f'{nid}{{"{esc}"}}'
    if sh in ("fork", "join"):
        return f'{nid}["═ {esc or sh.upper()} ═"]'
    if sh == "data":
        return f'{nid}[/"{esc}"/]'
    if sh == "store":
        return f'{nid}[("{esc}")]'
    if sh == "subroutine":
        return f'{nid}[["{esc}"]]'
    return f'{nid}["{esc}"]'


def _gen_flowchart(spec: Mapping[str, Any]) -> str:
    direction = str(spec.get("direction") or "TD").upper()
    lines: list[str] = [f"flowchart {direction}"]
    swimlanes = _as_list(spec.get("swimlanes"))
    node_map: dict[str, Mapping[str, Any]] = {}
    for n in _as_list(spec.get("nodes")):
        if isinstance(n, Mapping):
            node_map[_safe_id(n.get("id") or n.get("name"))] = n
    placed: set[str] = set()
    for lane in swimlanes:
        if not isinstance(lane, Mapping):
            continue
        lid = _safe_id(lane.get("id") or lane.get("label"), "lane")
        llabel = _esc_label(lane.get("label") or lid)
        lines.append(f'    subgraph {lid}["{llabel}"]')
        for item in _as_list(lane.get("nodes")):
            if isinstance(item, Mapping):
                nid = _safe_id(item.get("id") or item.get("name"))
                lbl = str(item.get("label") or item.get("name") or nid)
                sh = str(item.get("shape") or "action")
            else:
                nid = _safe_id(item)
                meta = node_map.get(nid, {})
                lbl = str(meta.get("label") or item)
                sh = str(meta.get("shape") or "action")
            placed.add(nid)
            lines.append(f"        {_node_shape(nid, lbl, sh)}")
        lines.append("    end")
    for n in _as_list(spec.get("nodes")):
        if isinstance(n, str):
            nid = _safe_id(n)
            if nid not in placed:
                lines.append(f"    {_node_shape(nid, n, 'action')}")
            continue
        if not isinstance(n, Mapping):
            continue
        nid = _safe_id(n.get("id") or n.get("name"))
        if nid in placed:
            continue
        lines.append(f"    {_node_shape(nid, str(n.get('label') or n.get('name') or nid), str(n.get('shape') or 'action'))}")
    for edge in _as_list(spec.get("edges")):
        if not isinstance(edge, Mapping):
            continue
        src = _safe_id(edge.get("from"))
        dst = _safe_id(edge.get("to"))
        style = str(edge.get("style") or "solid").lower()
        lbl = str(edge.get("label") or edge.get("guard") or "").strip()
        arrow = "-.->" if style == "dashed" else "-->"
        if lbl:
            lines.append(f'    {src} {arrow}|"{_esc_label(lbl)}"| {dst}')
        else:
            lines.append(f"    {src} {arrow} {dst}")
    return "\n".join(lines)


def _gen_dfd(spec: Mapping[str, Any]) -> str:
    direction = str(spec.get("direction") or "LR").upper()
    lines: list[str] = [f"flowchart {direction}"]
    for ext in _as_list(spec.get("externals")):
        if isinstance(ext, Mapping):
            eid = _safe_id(ext.get("id") or ext.get("label"))
            lbl = _esc_label(ext.get("label") or eid)
        else:
            eid = _safe_id(ext)
            lbl = _esc_label(ext)
        lines.append(f'    {eid}["{lbl}"]:::external')
    for proc in _as_list(spec.get("processes")):
        if isinstance(proc, Mapping):
            pid = _safe_id(proc.get("id") or proc.get("label"))
            lbl = _esc_label(proc.get("label") or pid)
        else:
            pid = _safe_id(proc)
            lbl = _esc_label(proc)
        lines.append(f'    {pid}(("{lbl}")):::process')
    for st in _as_list(spec.get("stores")):
        if isinstance(st, Mapping):
            sid = _safe_id(st.get("id") or st.get("label"))
            lbl = _esc_label(st.get("label") or sid)
        else:
            sid = _safe_id(st)
            lbl = _esc_label(st)
        lines.append(f'    {sid}[("{lbl}")]:::store')
    for fl in _as_list(spec.get("flows")):
        if not isinstance(fl, Mapping):
            continue
        src = _safe_id(fl.get("from"))
        dst = _safe_id(fl.get("to"))
        lbl = _esc_label(fl.get("label") or "")
        if lbl:
            lines.append(f'    {src} -->|"{lbl}"| {dst}')
        else:
            lines.append(f"    {src} --> {dst}")
    lines.append("    classDef external fill:#1e293b,stroke:#94a3b8,color:#f8fafc")
    lines.append("    classDef process fill:#0f4c5c,stroke:#38bdf8,color:#f8fafc")
    lines.append("    classDef store fill:#312e81,stroke:#a5b4fc,color:#f8fafc")
    return "\n".join(lines)


def _gen_usecase(spec: Mapping[str, Any]) -> str:
    system = _esc_label(spec.get("system") or "Система")
    lines: list[str] = ["flowchart LR"]
    for actor in _as_list(spec.get("actors")):
        if isinstance(actor, Mapping):
            aid = _safe_id(actor.get("id") or actor.get("label"))
            lbl = _esc_label(actor.get("label") or aid)
        else:
            aid = _safe_id(actor)
            lbl = _esc_label(actor)
        lines.append(f'    {aid}(["{lbl}"]):::actor')
    lines.append(f'    subgraph SYS["{system}"]')
    for uc in _as_list(spec.get("usecases")):
        if isinstance(uc, Mapping):
            uid = _safe_id(uc.get("id") or uc.get("label"))
            lbl = _esc_label(uc.get("label") or uid)
        else:
            uid = _safe_id(uc)
            lbl = _esc_label(uc)
        lines.append(f'        {uid}(("{lbl}"))')
    lines.append("    end")
    for link in _as_list(spec.get("links")):
        if isinstance(link, Mapping):
            lines.append(f"    {_safe_id(link.get('from'))} --- {_safe_id(link.get('to'))}")
    for inc in _as_list(spec.get("includes")):
        if isinstance(inc, Mapping):
            lines.append(f'    {_safe_id(inc.get("from"))} -.->|"«include»"| {_safe_id(inc.get("to"))}')
    for ext in _as_list(spec.get("extends")):
        if isinstance(ext, Mapping):
            lines.append(f'    {_safe_id(ext.get("from"))} -.->|"«extend»"| {_safe_id(ext.get("to"))}')
    lines.append("    classDef actor fill:#1f2937,stroke:#cbd5e1,color:#f8fafc")
    return "\n".join(lines)


def _gen_component(spec: Mapping[str, Any]) -> str:
    direction = str(spec.get("direction") or "LR").upper()
    lines: list[str] = [f"flowchart {direction}"]
    for comp in _as_list(spec.get("components")):
        if isinstance(comp, str):
            cid = _safe_id(comp)
            lines.append(f'    {cid}["«component»<br/>{_esc_label(comp)}"]')
            continue
        if not isinstance(comp, Mapping):
            continue
        cid = _safe_id(comp.get("id") or comp.get("label"))
        lbl = _esc_label(comp.get("label") or cid)
        provides = _as_list(comp.get("provides"))
        requires = _as_list(comp.get("requires"))
        extra = ""
        if provides:
            extra += f"<br/>provides: {_esc_label(', '.join(str(x) for x in provides))}"
        if requires:
            extra += f"<br/>requires: {_esc_label(', '.join(str(x) for x in requires))}"
        lines.append(f'    {cid}["«component»<br/>{lbl}{extra}"]')
    for link in _as_list(spec.get("links")):
        if not isinstance(link, Mapping):
            continue
        src = _safe_id(link.get("from"))
        dst = _safe_id(link.get("to"))
        lbl = _esc_label(link.get("label") or link.get("interface") or "")
        if lbl:
            lines.append(f'    {src} -.->|"{lbl}"| {dst}')
        else:
            lines.append(f"    {src} --> {dst}")
    return "\n".join(lines)


def _gen_deployment(spec: Mapping[str, Any]) -> str:
    direction = str(spec.get("direction") or "LR").upper()
    lines: list[str] = [f"flowchart {direction}"]
    has_spof = False
    for node in _as_list(spec.get("nodes")):
        if isinstance(node, str):
            nid = _safe_id(node)
            lines.append(f'    {nid}["{_esc_label(node)}"]')
            continue
        if not isinstance(node, Mapping):
            continue
        nid = _safe_id(node.get("id") or node.get("label"))
        lbl = _esc_label(node.get("label") or nid)
        env = _esc_label(node.get("env") or "")
        artifacts = _as_list(node.get("artifacts"))
        spof = bool(node.get("spof"))
        if spof:
            has_spof = True
        head = f"{lbl} ({env})" if env else lbl
        if artifacts:
            lines.append(f'    subgraph {nid}["{head}"]')
            for idx, art in enumerate(artifacts):
                aid = f"{nid}_a{idx}"
                lines.append(f'        {aid}["«artifact» {_esc_label(art)}"]')
            lines.append("    end")
            if spof:
                lines.append(f"    class {nid} spof")
        else:
            suffix = ":::spof" if spof else ""
            lines.append(f'    {nid}["{head}"]{suffix}')
    for link in _as_list(spec.get("links")):
        if not isinstance(link, Mapping):
            continue
        src = _safe_id(link.get("from"))
        dst = _safe_id(link.get("to"))
        proto = _esc_label(link.get("protocol") or link.get("label") or "")
        if proto:
            lines.append(f'    {src} -->|"{proto}"| {dst}')
        else:
            lines.append(f"    {src} --- {dst}")
    if has_spof:
        lines.append("    classDef spof fill:#451a1a,stroke:#ef4444,stroke-width:2px,color:#fecaca")
    return "\n".join(lines)


def _gen_c4(spec: Mapping[str, Any]) -> str:
    level = str(spec.get("level") or "container").capitalize()
    boundary = _esc_label(spec.get("boundary") or f"C4 {level}")
    lines: list[str] = ["flowchart TB"]
    inside: list[str] = []
    outside: list[str] = []
    for el in _as_list(spec.get("elements")):
        if not isinstance(el, Mapping):
            continue
        eid = _safe_id(el.get("id") or el.get("label"))
        lbl = _esc_label(el.get("label") or eid)
        kind = str(el.get("kind") or "container").lower()
        tech = _esc_label(el.get("tech") or "")
        desc = _esc_label(el.get("desc") or "")
        body = f"<b>{lbl}</b>"
        if tech:
            body += f"<br/>[{tech}]"
        if desc:
            body += f"<br/>{desc}"
        if kind == "db":
            node_def = f'{eid}[("{body}")]:::c4db'
        elif kind == "person":
            node_def = f'{eid}(["{body}"]):::c4person'
        elif kind == "external":
            node_def = f'{eid}["{body}"]:::c4ext'
        else:
            node_def = f'{eid}["{body}"]:::c4core'
        if kind in ("person", "external"):
            outside.append(f"    {node_def}")
        else:
            inside.append(f"        {node_def}")
    lines.extend(outside)
    if inside:
        lines.append(f'    subgraph B["{boundary}"]')
        lines.extend(inside)
        lines.append("    end")
    for rel in _as_list(spec.get("relations")):
        if not isinstance(rel, Mapping):
            continue
        src = _safe_id(rel.get("from"))
        dst = _safe_id(rel.get("to"))
        label = _esc_label(rel.get("label") or "")
        tech = _esc_label(rel.get("tech") or "")
        full = f"{label} [{tech}]" if (label and tech) else (label or tech)
        if full:
            lines.append(f'    {src} -->|"{full}"| {dst}')
        else:
            lines.append(f"    {src} --> {dst}")
    lines.append("    classDef c4person fill:#1e3a5f,stroke:#60a5fa,color:#f8fafc")
    lines.append("    classDef c4core fill:#0f4c5c,stroke:#38bdf8,color:#f8fafc")
    lines.append("    classDef c4db fill:#312e81,stroke:#818cf8,color:#f8fafc")
    lines.append("    classDef c4ext fill:#334155,stroke:#94a3b8,stroke-dasharray: 4 3,color:#f8fafc")
    return "\n".join(lines)


def _finite_number(value: Any) -> float | None:
    """Привести значение к конечному числу; NaN/Inf/None/мусор -> None."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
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


def _fmt_number(value: float) -> str:
    if value == 0:
        return "0"
    if float(value).is_integer() and abs(value) < 1e15:
        return str(int(value))
    return format(value, ".12g")


def _sanitize_axis_label(raw: Any) -> str:
    text = str(raw if raw is not None else "").replace("\r", " ").replace("\n", " ").replace(",", " ").replace("[", "(").replace("]", ")").replace('"', "'")
    text = " ".join(text.split()).strip()
    return text or "—"


def _sanitize_title(raw: Any) -> str:
    return str(raw if raw is not None else "").replace('"', "'").replace("\r", " ").replace("\n", " ").strip()


def _gen_xychart(spec: Mapping[str, Any]) -> str:
    title = _sanitize_title(spec.get("title"))
    raw_labels = spec.get("x")
    if raw_labels is None:
        raw_labels = spec.get("labels")
    labels_in: list[Any] = []
    if isinstance(raw_labels, Sequence) and not isinstance(raw_labels, (str, bytes)):
        labels_in = list(raw_labels)

    default_type = str(spec.get("chart_type") or spec.get("type") or "line").strip().lower()
    if default_type not in ("line", "bar"):
        default_type = "line"

    raw_series: list[tuple[str, list[Any]]] = []
    series_field = spec.get("series")
    if isinstance(series_field, Sequence) and not isinstance(series_field, (str, bytes)) and len(series_field) > 0:
        for idx, entry in enumerate(series_field):
            if not isinstance(entry, Mapping):
                continue
            stype = str(entry.get("type") or entry.get("chart_type") or default_type).strip().lower()
            if stype not in ("line", "bar"):
                stype = "line"
            vals = entry.get("values")
            if vals is None:
                vals = entry.get("data")
            if isinstance(vals, Sequence) and not isinstance(vals, (str, bytes)):
                raw_series.append((stype, list(vals)))
            elif vals is not None:
                raw_series.append((stype, [vals]))
    else:
        vals = spec.get("values")
        if vals is None:
            vals = spec.get("data")
        if isinstance(vals, Sequence) and not isinstance(vals, (str, bytes)):
            raw_series.append((default_type, list(vals)))
        elif vals is not None:
            raw_series.append((default_type, [vals]))

    if not raw_series:
        return ""

    converted: list[tuple[str, list[float | None]]] = [(stype, [_finite_number(v) for v in vals]) for stype, vals in raw_series]
    length = max(len(vals) for _stype, vals in converted)
    positions: list[int] = []
    for pos in range(length):
        ok = True
        for _stype, vals in converted:
            if pos >= len(vals) or vals[pos] is None:
                ok = False
                break
        if ok:
            positions.append(pos)
    if not positions:
        return ""

    labels = []
    for new_idx, pos in enumerate(positions):
        if pos < len(labels_in):
            labels.append(_sanitize_axis_label(labels_in[pos]))
        elif labels_in:
            labels.append(str(pos + 1))
        else:
            labels.append(str(new_idx + 1))
    plotted: list[tuple[str, list[float]]] = []
    all_values: list[float] = []
    for stype, vals in converted:
        clean = [float(vals[pos]) for pos in positions if vals[pos] is not None]
        if not clean:
            return ""
        plotted.append((stype, clean))
        all_values.extend(clean)

    data_min = min(all_values)
    data_max = max(all_values)
    user_min = _finite_number(spec.get("y_min"))
    user_max = _finite_number(spec.get("y_max"))
    lo = user_min if user_min is not None else (data_min if user_max is not None else data_min)
    hi = user_max if user_max is not None else (data_max if user_min is not None else data_max)
    if hi <= lo:
        hi = lo + (1.0 if lo == data_max or user_max is None else 0.0)
        if hi <= lo:
            lo = hi - 1.0
    if lo > hi:
        lo, hi = hi, lo

    lines = ["xychart-beta"]
    if title:
        lines.append(f'  title "{title}"')
    lines.append("  x-axis [" + ", ".join(labels) + "]")
    y_label = _sanitize_title(spec.get("y_label"))
    axis = "  y-axis"
    if y_label:
        axis += f' "{y_label}"'
    axis += f" {_fmt_number(lo)} --> {_fmt_number(hi)}"
    lines.append(axis)
    for stype, values in plotted:
        lines.append(f"  {stype} [" + ", ".join(_fmt_number(v) for v in values) + "]")
    return "\n".join(lines)


def _gen_pie(spec: Mapping[str, Any]) -> str:
    title = _sanitize_title(spec.get("title"))
    pairs: list[tuple[str, float]] = []
    raw_items = spec.get("items")
    if raw_items is None:
        raw_items = spec.get("data")
    if isinstance(raw_items, Mapping):
        entries = list(raw_items.items())
    elif isinstance(raw_items, Sequence) and not isinstance(raw_items, (str, bytes)):
        entries = []
        for entry in raw_items:
            if isinstance(entry, Mapping):
                entries.append((entry.get("label", entry.get("name")), entry.get("value")))
            elif isinstance(entry, Sequence) and not isinstance(entry, (str, bytes)) and len(entry) >= 2:
                entries.append((entry[0], entry[1]))
    else:
        entries = []
    for label_raw, value_raw in entries:
        number = _finite_number(value_raw)
        if number is None or number < 0:
            continue
        label = _sanitize_axis_label(label_raw)
        pairs.append((label, number))
    if not pairs:
        return ""
    lines = ["pie showData"]
    if title:
        lines.append(f'  title "{title}"')
    for label, value in pairs:
        lines.append(f'  "{label}" : {_fmt_number(value)}')
    return "\n".join(lines)


def _summary_of_spec(spec: Mapping[str, Any]) -> str:
    kind = str(spec.get("kind") or "diagram").lower()
    bullets = [f"- **Диаграмма:** `{kind}`"]
    for key in ("participants", "actors", "classes", "states", "entities", "nodes", "components", "elements", "usecases"):
        vals = _as_list(spec.get(key))
        if vals:
            names = [
                str(v.get("label") or v.get("name") or v.get("id")) if isinstance(v, Mapping) else str(v)
                for v in vals
            ]
            bullets.append(f"- **{key}:** {', '.join(names[:20])}")
    for key in ("messages", "relations", "transitions", "edges", "flows", "links"):
        vals = _as_list(spec.get(key))
        if vals:
            bullets.append(f"- **{key}:** {len(vals)}")
    if kind == "xychart":
        vals = _as_list(spec.get("series"))
        if vals:
            bullets.append(f"- **series:** {len(vals)}")
        else:
            bullets.append(f"- **значений:** {len(_as_list(spec.get('values')))}")
    if kind == "pie":
        raw_items = spec.get("items")
        if raw_items is None:
            raw_items = spec.get("data")
        if isinstance(raw_items, Mapping):
            count = len(raw_items)
        else:
            count = len(_as_list(raw_items))
        bullets.append(f"- **секторов:** {count}")
    return "\n".join(bullets)


def detect_diagram_kind(code: str) -> str:
    m = _MERMAID_HEADER_RE.search(code or "")
    if not m:
        return "diagram"
    head = m.group(0).strip().lower()
    if head.startswith("sequencediagram"):
        return "sequence"
    if head.startswith("classdiagram"):
        return "class"
    if head.startswith("statediagram"):
        return "state"
    if head.startswith("erdiagram"):
        return "er"
    if head.startswith("c4"):
        return "c4"
    if head.startswith("flowchart") or head.startswith("graph"):
        return "flowchart"
    if head.startswith("xychart"):
        return "xychart"
    if head.startswith("pie"):
        return "pie"
    return head


def render_uml(spec_or_code: Any, mode: str = "", template_kind: str = "md") -> str:
    mode_u = (mode or "").upper()
    if mode_u not in _SUPPORTED_MODES:
        raise TemplateError(f"Unsupported UML mode '{mode}'. Supported: MERMAID, RAW, MATRIX, SUMMARY.")
    if isinstance(spec_or_code, str):
        raw = spec_or_code.strip()
        if not raw:
            raise TemplateError("UML value cannot be an empty string.")
        if mode_u == "MATRIX":
            raise TemplateError("UML MATRIX mode requires a structured dict with kind='state'.")
        if mode_u == "SUMMARY":
            return f"- **Диаграмма:** `{detect_diagram_kind(raw)}` ({len(raw.splitlines())} строк)"
        return _wrap_mermaid(raw, mode_u, template_kind)

    if not isinstance(spec_or_code, Mapping):
        raise TemplateError(f"UML expects a Mermaid string or dict with 'kind', got {type(spec_or_code).__name__}.")

    kind = str(spec_or_code.get("kind") or "").strip().lower()
    if not kind:
        raise TemplateError("UML dict requires a 'kind' field (sequence, class, state, er, flowchart, activity, dfd, usecase, component, deployment, c4, xychart, pie).")

    if mode_u == "MATRIX":
        return render_state_matrix(spec_or_code)
    if mode_u == "SUMMARY":
        return _summary_of_spec(spec_or_code)

    generators = {
        "sequence": _gen_sequence,
        "class": _gen_class,
        "state": _gen_state,
        "er": _gen_er,
        "flowchart": _gen_flowchart,
        "activity": _gen_flowchart,
        "dfd": _gen_dfd,
        "usecase": _gen_usecase,
        "component": _gen_component,
        "deployment": _gen_deployment,
        "c4": _gen_c4,
        "xychart": _gen_xychart,
        "pie": _gen_pie,
    }
    gen = generators.get(kind)
    if gen is None:
        supported = ", ".join(sorted(generators))
        raise TemplateError(f"Unsupported UML kind '{kind}'. Supported: {supported}.")
    dsl = gen(spec_or_code)
    if not dsl.strip():
        return ""
    return _wrap_mermaid(dsl, mode_u, template_kind)
