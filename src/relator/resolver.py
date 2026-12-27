from __future__ import annotations
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from .errors import TemplateError


@dataclass
class LoopInfo:
    var_name: str
    seq: list[Any]
    index: int


def _is_indexable(value: Any) -> bool:
    return isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray))


def traverse_path(value: Any, parts: Sequence[str], display_path: str) -> Any:
    """Пройти по значению по сегментам пути.

    Поддерживает Mapping (ключи), списки/кортежи по числовому индексу и
    атрибуты объектов (для обратной совместимости с Pydantic и т.п.).
    """
    current = value
    for part in parts:
        if isinstance(current, Mapping):
            if part not in current:
                raise TemplateError(f"Missing key '{part}' in [[{display_path}]].")
            current = current[part]
        elif _is_indexable(current) and part.isdigit():
            index = int(part)
            if index >= len(current):
                raise TemplateError(f"Index {index} out of range in [[{display_path}]].")
            current = current[index]
        else:
            if not hasattr(current, part):
                raise TemplateError(f"Cannot access '{part}' in [[{display_path}]].")
            current = getattr(current, part)
    return current


def _current_loop_item(loop: LoopInfo) -> Any:
    if loop.index < 0 or loop.index >= len(loop.seq):
        raise TemplateError(f"Loop index {loop.index} out of range for '{loop.var_name}'.")
    return loop.seq[loop.index]


def _find_matching_loop(parts: list[str], loop_stack: Sequence[LoopInfo] | None) -> tuple[LoopInfo, list[str]] | None:
    """Найти активный цикл, к переменной которого относится путь.

    Путь может начинаться с полного имени переменной цикла (например
    ``training.epochs``) либо с её последнего сегмента (``epochs``).
    Возвращает цикл и остаток пути после имени переменной.
    """
    if not loop_stack:
        return None
    for loop in reversed(loop_stack):
        if not loop.var_name:
            continue
        var_parts = [p for p in str(loop.var_name).split('.') if p != '']
        if not var_parts:
            continue
        if len(parts) >= len(var_parts) and parts[: len(var_parts)] == var_parts:
            return loop, parts[len(var_parts):]
        if parts and parts[0] == var_parts[-1]:
            return loop, parts[1:]
    return None


def resolve_basic_path(
    path: str,
    context_stack: list[Mapping[str, Any]],
    loop_stack: Sequence[LoopInfo] | None = None,
) -> Any:
    parts = path.split('.')
    root_name = parts[0]

    matched = _find_matching_loop(parts, loop_stack)
    if matched is not None:
        loop, rest = matched
        if rest and rest[0] == 'i':
            rest = rest[1:]
        value = _current_loop_item(loop)
        if not rest:
            return value
        return traverse_path(value, rest, path)

    root = None
    found = False
    for scope in context_stack:
        if root_name in scope:
            root = scope[root_name]
            found = True
            break
    if not found:
        raise TemplateError(f"Unknown placeholder root '{root_name}' for [[{path}]].")
    return traverse_path(root, parts[1:], path)


def resolve_context_path(
    parts: list[str],
    root_context: Mapping[str, Any],
    known_modes: set[str],
) -> tuple[Any, list[str]]:
    """Разрешить dotted path в корневом контексте, отделив известные модификаторы справа.

    ``[[TABLE.training.epochs.NUMBERED]]`` -> значение ``training.epochs`` и режим ``NUMBERED``.
    При отсутствии пути поднимает ``TemplateError``.
    """
    path_parts = [str(p) for p in parts]
    modes: list[str] = []
    known_upper = {str(m).upper() for m in known_modes}
    while len(path_parts) > 1 and known_upper and path_parts[-1].upper() in known_upper:
        modes.insert(0, path_parts.pop())
    if not path_parts:
        raise TemplateError("Placeholder path is empty (only modes were given).")
    root_name = path_parts[0]
    if root_name not in root_context:
        raise TemplateError(f"Unknown variable '{root_name}' for path '{'.'.join(path_parts)}'.")
    value = root_context[root_name]
    display = '.'.join(path_parts)
    for part in path_parts[1:]:
        if isinstance(value, Mapping):
            if part not in value:
                raise TemplateError(f"Missing key '{part}' in path '{display}'.")
            value = value[part]
        elif _is_indexable(value) and part.isdigit():
            index = int(part)
            if index >= len(value):
                raise TemplateError(f"Index {index} out of range in path '{display}'.")
            value = value[index]
        else:
            raise TemplateError(f"Cannot access '{part}' in path '{display}'.")
    return value, modes


def get_loop_for_var(loop_stack: list[LoopInfo], var_name: str) -> LoopInfo | None:
    for loop in reversed(loop_stack):
        if loop.var_name == var_name:
            return loop
    return None
