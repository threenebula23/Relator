from __future__ import annotations
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from .builtins import resolve_cell, resolve_item, resolve_json_namespace, resolve_list_namespace, resolve_media_namespace, resolve_table_namespace, resolve_tree_namespace, resolve_var_special
from .errors import TemplateError
from .parser import LenBlock, RenderBlock, find_first_struct_block
from .resolver import LoopInfo, resolve_basic_path, resolve_context_path
PLACEHOLDER_RE = re.compile('\\[\\[([A-Za-z0-9_.]+)\\]\\]')
_UML_MODES = {'MERMAID', 'RAW', 'MATRIX', 'SUMMARY'}
_SPECIAL_TOKENS = {'KEYS', 'DIVIDER', 'VALUES', 'TABLE'}

def _pydantic_mode_from_parts(parts: list[str]) -> str:
    if len(parts) <= 2:
        return ''
    return '_'.join(parts[2:]).upper()

def _orm_mode_from_parts(parts: list[str]) -> str:
    if len(parts) <= 2:
        return ''
    return '_'.join(parts[2:]).upper()

def detect_template_kind(template_path: Path) -> str:
    return 'html' if template_path.suffix.lower() == '.html' else 'md'

def resolve_placeholder(placeholder: str, context_stack: list[Mapping[str, Any]], loop_stack: list[LoopInfo], root_context: Mapping[str, Any], assets_dir: Path, template_kind: str, sql_dialect: str | None=None) -> str:
    parts = placeholder.split('.')
    first = parts[0]
    first_upper = first.upper()
    if first_upper == 'CELL':
        return resolve_cell(parts[1:], loop_stack)
    if first_upper == 'ITEM':
        return resolve_item(loop_stack, parts[1:])
    if first_upper == 'TABLE':
        return resolve_table_namespace(parts[1:], root_context)
    if first_upper in {'LIST', 'ENUM'}:
        return resolve_list_namespace(first_upper, parts[1:], root_context)
    if first_upper == 'MEDIA':
        return resolve_media_namespace(parts[1:], root_context, assets_dir, template_kind)
    if first_upper == 'TREE':
        return resolve_tree_namespace(parts[1:], root_context)
    if first_upper == 'JSON':
        return resolve_json_namespace(parts[1:], root_context)
    if first_upper in {'UML', 'MERMAID'}:
        from .uml import render_uml
        if len(parts) < 2:
            raise TemplateError(f'{first_upper} requires a variable name, e.g. [[{first_upper}.flow]].')
        try:
            uml_value, mode_parts = resolve_context_path(parts[1:], root_context, _UML_MODES)
        except TemplateError as exc:
            raise TemplateError(f"[[{placeholder}]]: {exc}") from exc
        mode = '_'.join(mode_parts).upper()
        return render_uml(uml_value, mode=mode, template_kind=template_kind)
    if first_upper in {'PYDANTIC', 'SCHEMA'}:
        from .pydantic_render import render_pydantic_fragment
        if len(parts) < 2:
            raise TemplateError(f'{first_upper} requires a variable name, e.g. [[{first_upper}.MyModel]].')
        var_name = parts[1]
        if var_name not in root_context:
            raise TemplateError(f"Unknown variable '{var_name}' for [[{placeholder}]].")
        mode = _pydantic_mode_from_parts(parts)
        return render_pydantic_fragment(root_context[var_name], mode, template_kind)
    if first_upper == 'SQL':
        from .sql_orm import render_sql_fragment
        if len(parts) < 2:
            raise TemplateError('SQL requires a variable name, e.g. [[SQL.query]].')
        var_name = parts[1]
        if var_name not in root_context:
            raise TemplateError(f"Unknown variable '{var_name}' for [[{placeholder}]].")
        return render_sql_fragment(root_context[var_name], template_kind, sql_dialect)
    if first_upper == 'ORM':
        from .sql_orm import render_orm_fragment
        if len(parts) < 2:
            raise TemplateError('ORM requires a variable name, e.g. [[ORM.users.TABLE]].')
        var_name = parts[1]
        if var_name not in root_context:
            raise TemplateError(f"Unknown variable '{var_name}' for [[{placeholder}]].")
        mode = _orm_mode_from_parts(parts)
        return render_orm_fragment(root_context[var_name], mode, template_kind, sql_dialect)
    if len(parts) >= 2:
        special = resolve_var_special(first, parts[1], loop_stack, root_context)
        if special is not None:
            if len(parts) == 2:
                return special
            if parts[1].upper() == 'TABLE':
                return resolve_table_namespace([first, *parts[2:]], root_context)
        # Dotted-переменные: [[training.epochs.KEYS]], [[training.epochs.VALUES]], [[training.epochs.TABLE.NUMBERED]]
        for idx in range(len(parts) - 1, 1, -1):
            token = parts[idx].upper()
            if token not in _SPECIAL_TOKENS:
                continue
            var_name = '.'.join(parts[:idx])
            special = resolve_var_special(var_name, token, loop_stack, root_context)
            if special is None:
                continue
            if idx == len(parts) - 1:
                return special
            if token == 'TABLE':
                return resolve_table_namespace([var_name, *parts[idx + 1:]], root_context)
    value = resolve_basic_path(placeholder, context_stack, loop_stack)
    return str(value)

def replace_placeholders(text: str, context_stack: list[Mapping[str, Any]], loop_stack: list[LoopInfo], root_context: Mapping[str, Any], assets_dir: Path, template_kind: str, sql_dialect: str | None=None) -> str:

    def _sub(match: re.Match[str]) -> str:
        return resolve_placeholder(placeholder=match.group(1), context_stack=context_stack, loop_stack=loop_stack, root_context=root_context, assets_dir=assets_dir, template_kind=template_kind, sql_dialect=sql_dialect)
    return PLACEHOLDER_RE.sub(_sub, text)

def _join_without_linebreaks(lines: list[str]) -> str:
    return ''.join(lines)

def render_template(template: str, root_context: Mapping[str, Any], assets_dir: Path, template_kind: str, context_stack: list[Mapping[str, Any]] | None=None, loop_stack: list[LoopInfo] | None=None, sql_dialect: str | None=None) -> str:
    ctx_stack = context_stack or [root_context]
    loops = loop_stack or []
    first = find_first_struct_block(template)
    if first is None:
        return replace_placeholders(template, ctx_stack, loops, root_context, assets_dir, template_kind, sql_dialect)
    kind, block = first
    lines = template.splitlines(keepends=True)
    if kind == 'render':
        assert isinstance(block, RenderBlock)
        rb = block
        prefix = _join_without_linebreaks(lines[:rb.start_line])
        suffix = _join_without_linebreaks(lines[rb.end_line + 1:])
        rendered_body = render_template(template=rb.body, root_context=root_context, assets_dir=assets_dir, template_kind=template_kind, context_stack=ctx_stack, loop_stack=loops, sql_dialect=sql_dialect)
        merged = prefix + rendered_body + suffix
        return render_template(merged, root_context, assets_dir, template_kind, ctx_stack, loops, sql_dialect)
    assert isinstance(block, LenBlock)
    len_block = block
    prefix = _join_without_linebreaks(lines[:len_block.start_line])
    suffix = _join_without_linebreaks(lines[len_block.end_line + 1:])
    if '.' in len_block.var_name:
        try:
            seq_raw, _unused = resolve_context_path(len_block.var_name.split('.'), root_context, set())
        except TemplateError as exc:
            if len_block.var_name in root_context:
                seq_raw = root_context[len_block.var_name]
            else:
                raise TemplateError(f"Unknown loop variable '{len_block.var_name}' in %%len=...%% block: {exc}") from exc
    else:
        if len_block.var_name not in root_context:
            raise TemplateError(f"Unknown loop variable '{len_block.var_name}' in %%len=...%% block.")
        seq_raw = root_context[len_block.var_name]
    if isinstance(seq_raw, (str, bytes)) or not hasattr(seq_raw, '__len__'):
        raise TemplateError(f"Loop variable '{len_block.var_name}' must be sequence-like.")
    seq = list(seq_raw)
    rendered_body_parts: list[str] = []
    for index, item in enumerate(seq):
        local_scope = {len_block.var_name: item}
        loop = LoopInfo(var_name=len_block.var_name, seq=seq, index=index)
        rendered_piece = render_template(template=len_block.body, root_context=root_context, assets_dir=assets_dir, template_kind=template_kind, context_stack=[local_scope, *ctx_stack], loop_stack=[*loops, loop], sql_dialect=sql_dialect)
        rendered_body_parts.append(rendered_piece)
    merged = prefix + ''.join(rendered_body_parts) + suffix
    return render_template(merged, root_context, assets_dir, template_kind, ctx_stack, loops, sql_dialect)
