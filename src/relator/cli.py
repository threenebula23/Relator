from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path
from typing import Any
from .errors import TemplateError
from .spec import compile_spec, get_spec_template, list_spec_templates, parse_spec_document
from .spec_workspace import (
    archive_spec_file,
    discover_local_specs,
    find_spec_dir,
    init_spec_workspace,
    migrate_openspec_dir,
    resolve_spec_target_path,
    validate_spec_file,
    validate_workspace,
)
from .template import Template
from .template_manifest import build_template_manifest

def _rich_table_print(rows: list[dict[str, Any]], *, title: str = 'Relator Specs', detailed: bool = False) -> None:
    if not sys.stdout.isatty():
        if not rows:
            sys.stdout.write('(no specs)\n')
            return
        for r in rows:
            line = f"{r['slug']:<28} {r['status']:<10} sc:{r['scenarios_count']} q:{r['questions_count']} uml:{r['diagrams_count']}"
            if detailed:
                halvo_ref = r.get('halvo_spec') or '-'
                version = r.get('version')
                synced = r.get('synced_sha') or '-'
                line += f" err:{r.get('errors_count', 0)} halvo:{halvo_ref} v:{version if version is not None else '-'} synced:{synced}"
            sys.stdout.write(f"{line}  {r['title']}\n")
        return
    from rich import box
    from rich.console import Console
    from rich.markup import escape
    from rich.table import Table
    c = Console(highlight=False)
    if not rows:
        c.print('[dim]Спецификаций пока нет.[/dim]')
        return
    tbl = Table(title=title, box=box.SIMPLE_HEAVY, header_style='bold')
    tbl.add_column('Slug', style='bold cyan')
    tbl.add_column('Статус')
    tbl.add_column('Название')
    tbl.add_column('Сц/Вопр/UML', justify='right', style='dim')
    tbl.add_column('Предупр.', justify='right')
    if detailed:
        tbl.add_column('Halvo', style='dim')
        tbl.add_column('Версия', justify='right', style='dim')
        tbl.add_column('Synced SHA', style='dim')
    for r in rows:
        warn_n = len(r.get('warnings') or [])
        err_n = int(r.get('errors_count') or 0)
        diag = f'[bold red]err:{err_n}[/bold red]' if err_n else (f'[yellow]warn:{warn_n}[/yellow]' if warn_n else '[green]ok[/green]')
        row = [
            escape(str(r['slug'])),
            escape(str(r['status'])),
            escape(str(r['title'])),
            f"{r['scenarios_count']}/{r['questions_count']}/{r['diagrams_count']}",
            diag,
        ]
        if detailed:
            version = r.get('version')
            row.extend([
                escape(str(r.get('halvo_spec') or '-')),
                escape(str(version)) if version is not None else '-',
                escape(str(r.get('synced_sha') or '-')),
            ])
        tbl.add_row(*row)
    c.print(tbl)

def build_spec_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog='relator spec', description='Создание, проверка и сборка спецификаций Relator.')
    sub = parser.add_subparsers(dest='spec_cmd', required=True)
    p_tpl = sub.add_parser('templates', help='Доступные шаблоны.')
    p_tpl.add_argument('--json', action='store_true', help='Output JSON.')
    p_init = sub.add_parser('init', help='Создать документ по заданному пути.')
    p_init.add_argument('--force', action='store_true', help='Перезаписать существующий файл.')
    p_init.add_argument('path', help='Output Markdown file path.')
    p_init.add_argument('--template', default='feature', help='Template ID (feature, oop, process, agent, rup, v_model, ui, adr).')
    p_init.add_argument('--title', default=None, help='Spec title.')
    p_init.add_argument('--purpose', default=None, help='Short purpose / model question.')
    p_init_repo = sub.add_parser('init-repo', help='Подготовить каталог specs/ и инструкции для агентов.')
    p_init_repo.add_argument('root', nargs='?', default='.', help='Project root directory.')
    p_init_repo.add_argument('--spec-dir', '--dir', dest='spec_dir', default='specs', help='Relative spec directory (default: specs).')
    p_init_repo.add_argument('--agents', default='all', help='Comma-separated agent integrations (all,claude,opencode,codex,cursor,lorne,dsh).')
    p_init_repo.add_argument('--default-template', default='feature', help='Default spec template ID.')
    p_init_repo.add_argument('--halvo-mode', action='store_true', help='Generate halvo spec commands and sync instructions.')
    p_init_repo.add_argument('--force', action='store_true', help='Overwrite existing template config/command files.')
    p_init_repo.add_argument('--json', action='store_true', help='Output JSON.')
    p_new = sub.add_parser('new', help='Создать документ в specs/ по имени или пути.')
    p_new.add_argument('target', help='Spec slug (stored in specs/<slug>.md) or path.')
    p_new.add_argument('--template', default='feature', help='Template ID.')
    p_new.add_argument('--title', default=None, help='Spec title.')
    p_new.add_argument('--purpose', default=None, help='Short purpose / model question.')
    p_new.add_argument('--paradigm', default=None, help='Override frontmatter paradigm.')
    p_new.add_argument('--lifecycle', default=None, help='Override frontmatter lifecycle.')
    p_new.add_argument('--spec-dir', '--dir', dest='spec_dir', default=None, help='Override spec directory.')
    p_new.add_argument('--with-context', action='store_true', help='Also create <stem>.relator-context.json.')
    p_new.add_argument('--force', action='store_true', help='Overwrite existing file.')
    p_new.add_argument('--json', action='store_true', help='Output JSON.')
    for cname, chelp in (('list', 'Список спецификаций.'), ('status', 'Статусы и результаты проверки.')):
        p_ls = sub.add_parser(cname, help=chelp)
        p_ls.add_argument('--dir', '--spec-dir', dest='spec_dir', default=None, help='Spec directory (default: auto-detect specs/ from cwd).')
        p_ls.add_argument('--archived', action='store_true', help='Include archived specs.')
        p_ls.add_argument('--json', action='store_true', help='Output JSON.')
    p_val = sub.add_parser('validate', help='Проверить документ или весь проект.')
    p_val.add_argument('path', nargs='?', default=None, help='Spec file or slug.')
    p_val.add_argument('--all', action='store_true', help='Validate all specs in workspace.')
    p_val.add_argument('--spec-dir', '--dir', dest='spec_dir', default=None, help='Override spec directory.')
    p_val.add_argument('--strict', action='store_true', help='Treat warnings/unresolved tokens as errors.')
    p_val.add_argument('--json', action='store_true', help='Output JSON.')
    p_view = sub.add_parser('view', help='Показать исходник или собранный документ.')
    p_view.add_argument('target', nargs='?', default=None, help='Spec slug or file path (omit to list active specs).')
    p_view.add_argument('--context', default=None, help='Optional JSON context file.')
    p_view.add_argument('--compiled', action='store_true', help='Compile spec (with sidecar context) before printing.')
    p_view.add_argument('--spec-dir', '--dir', dest='spec_dir', default=None, help='Override spec directory.')
    p_view.add_argument('--json', action='store_true', help='Output JSON.')
    p_arch = sub.add_parser('archive', help='Перенести документ и его данные в архив.')
    p_arch.add_argument('target', help='Spec slug or file path.')
    p_arch.add_argument('--spec-dir', '--dir', dest='spec_dir', default=None, help='Override spec directory.')
    p_arch.add_argument('--json', action='store_true', help='Output JSON.')
    p_mig = sub.add_parser('migrate-openspec', help='Импортировать документы из OpenSpec.')
    p_mig.add_argument('openspec_dir', nargs='?', default='openspec', help='Path to openspec/ directory (default: openspec).')
    p_mig.add_argument('--out', default='specs', help='Target output directory (default: specs).')
    p_mig.add_argument('--dry-run', action='store_true', help='Preview without writing files.')
    p_mig.add_argument('--force', action='store_true', help='Overwrite existing target spec files.')
    p_mig.add_argument('--json', action='store_true', help='Output JSON.')
    p_build = sub.add_parser('build', help='Собрать Markdown с подстановкой данных.')
    p_build.add_argument('path', help='Input spec Markdown file.')
    p_build.add_argument('--context', default=None, help='Optional JSON context file.')
    p_build.add_argument('--output', '-o', default=None, help='Output Markdown path (defaults to stdout).')
    p_build.add_argument('--assets-dir', default=None, help='Directory for generated media assets.')
    p_build.add_argument('--strict', action='store_true', help='Fail on missing placeholders/slots.')
    p_ins = sub.add_parser('inspect', help='Показать структуру документа в JSON.')
    p_ins.add_argument('path', help='Input spec Markdown file.')
    return parser

def _run_spec_cli(argv: list[str]) -> int:
    parser = build_spec_parser()
    args = parser.parse_args(argv)
    if args.spec_cmd == 'templates':
        items = list_spec_templates()
        if args.json:
            json.dump(items, sys.stdout, indent=2, ensure_ascii=False)
            sys.stdout.write('\n')
        else:
            for item in items:
                sys.stdout.write(f"{item['id']:<10} {item['name']} ({item['paradigm']} / {item['lifecycle']})\n  {item['summary']}\n")
        return 0
    if args.spec_cmd == 'init':
        out = Path(args.path)
        if out.exists() and not args.force:
            raise TemplateError(f'Файл {out} уже существует. Для замены укажите --force.')
        out.parent.mkdir(parents=True, exist_ok=True)
        content = get_spec_template(args.template, title=args.title, purpose=args.purpose)
        out.write_text(content, encoding='utf-8')
        sys.stdout.write(f'Created {out}\n')
        return 0
    if args.spec_cmd == 'init-repo':
        agent_list = [a.strip() for a in str(args.agents).split(',') if a.strip()]
        res = init_spec_workspace(
            Path(args.root),
            spec_dir=args.spec_dir,
            default_template=args.default_template,
            agents=agent_list or ['all'],
            halvo_mode=args.halvo_mode,
            force=args.force,
        )
        if args.json:
            json.dump(res, sys.stdout, indent=2, ensure_ascii=False)
            sys.stdout.write('\n')
        else:
            sys.stdout.write(f"Initialized Relator Spec workspace in {res['spec_dir']}\n")
            for p in res['created']:
                sys.stdout.write(f'  + {p}\n')
            for p in res['updated']:
                sys.stdout.write(f'  ~ {p}\n')
        return 0
    if args.spec_cmd == 'new':
        out = resolve_spec_target_path(args.target, root=Path.cwd(), spec_dir=args.spec_dir, for_new=True)
        if out.exists() and not args.force:
            msg = f'file already exists: {out} (use --force to overwrite)'
            if args.json:
                json.dump({'ok': False, 'error': msg, 'path': str(out)}, sys.stdout, ensure_ascii=False)
                sys.stdout.write('\n')
            else:
                sys.stderr.write(f'error: {msg}\n')
            return 1
        ctx_path = out.with_name(f'{out.stem}.relator-context.json') if args.with_context else None
        if ctx_path and ctx_path.exists() and not args.force:
            raise TemplateError(f'Контекст {ctx_path} уже существует. Для замены укажите --force.')
        extra_fm: dict[str, Any] = {}
        if args.paradigm:
            extra_fm['paradigm'] = args.paradigm
        if args.lifecycle:
            extra_fm['lifecycle'] = args.lifecycle
        try:
            content = get_spec_template(args.template, title=args.title, purpose=args.purpose, extra_frontmatter=extra_fm or None)
        except TemplateError as exc:
            if args.json:
                json.dump({'ok': False, 'error': str(exc)}, sys.stdout, ensure_ascii=False)
                sys.stdout.write('\n')
            else:
                sys.stderr.write(f'error: {exc}\n')
            return 1
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(content, encoding='utf-8')
        if ctx_path:
            tpl_meta = next((t for t in list_spec_templates() if t['id'] == args.template), {})
            ctx_path.write_text(json.dumps(tpl_meta.get('sample_context') or {}, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        if args.json:
            json.dump(
                {
                    'ok': True,
                    'slug': out.stem,
                    'path': str(out),
                    'template': args.template,
                    'created': True,
                    'context_path': str(ctx_path) if ctx_path else None,
                },
                sys.stdout,
                indent=2,
                ensure_ascii=False,
            )
            sys.stdout.write('\n')
        else:
            sys.stdout.write(f'Created {out}\n')
            if ctx_path:
                sys.stdout.write(f'Created {ctx_path}\n')
        return 0
    if args.spec_cmd in ('list', 'status'):
        items = discover_local_specs(Path.cwd(), spec_dir=args.spec_dir, include_archived=args.archived)
        if args.json:
            json.dump({'items': items}, sys.stdout, indent=2, ensure_ascii=False)
            sys.stdout.write('\n')
        else:
            _rich_table_print(
                items,
                title='Relator Specs Status' if args.spec_cmd == 'status' else 'Relator Specs',
                detailed=args.spec_cmd == 'status',
            )
        return 0
    if args.spec_cmd == 'validate':
        if args.all or not args.path:
            summary = validate_workspace(Path.cwd(), spec_dir=args.spec_dir, strict=args.strict)
            results = summary['results']
            ok = summary['ok']
        else:
            target = resolve_spec_target_path(args.path, root=Path.cwd(), spec_dir=args.spec_dir, for_new=False)
            res = validate_spec_file(target, strict=args.strict)
            results = [res]
            summary = {
                'ok': res['ok'],
                'total': 1,
                'failed': 0 if res['ok'] else 1,
                'warnings_total': len(res['warnings']),
                'results': results,
            }
            ok = res['ok']
        if args.json:
            json.dump(summary, sys.stdout, indent=2, ensure_ascii=False)
            sys.stdout.write('\n')
        else:
            for r in results:
                mark = 'OK' if r['ok'] else 'FAIL'
                sys.stdout.write(f"[{mark}] {r['slug']} ({r['path']})\n")
                for e in r['errors']:
                    sys.stdout.write(f'  ERROR: {e}\n')
                for w in r['warnings']:
                    sys.stdout.write(f'  WARN:  {w}\n')
        return 0 if ok else 1
    if args.spec_cmd == 'view':
        if not args.target:
            items = discover_local_specs(Path.cwd(), spec_dir=args.spec_dir, include_archived=False)
            if args.json:
                json.dump({'items': items}, sys.stdout, indent=2, ensure_ascii=False)
                sys.stdout.write('\n')
            else:
                _rich_table_print(items, title='Relator Specs')
            return 0
        target = resolve_spec_target_path(args.target, root=Path.cwd(), spec_dir=args.spec_dir, for_new=False)
        if not target.is_file():
            msg = f'Спецификация не найдена: {args.target}'
            if args.json:
                json.dump({'ok': False, 'error': msg}, sys.stdout, ensure_ascii=False)
                sys.stdout.write('\n')
            else:
                sys.stderr.write(f'error: {msg}\n')
            return 1
        if args.compiled:
            ctx = _read_context(args.context) if args.context else None
            compiled = compile_spec(target, context=ctx, strict=False)
            content = compiled.rendered_markdown
            title = compiled.parsed.title or target.stem
            if args.json:
                json.dump(
                    {
                        'ok': True,
                        'slug': target.stem,
                        'path': str(target.resolve()),
                        'compiled': True,
                        'title': title,
                        'content': content,
                        'warnings': list(compiled.warnings),
                    },
                    sys.stdout,
                    indent=2,
                    ensure_ascii=False,
                )
                sys.stdout.write('\n')
            elif sys.stdout.isatty():
                from rich import box
                from rich.console import Console
                from rich.markup import escape
                from rich.markdown import Markdown
                from rich.panel import Panel
                Console(highlight=False).print(Panel(Markdown(content), title=escape(title), border_style='cyan', box=box.ROUNDED))
            else:
                sys.stdout.write(content)
        else:
            content = target.read_text(encoding='utf-8')
            if args.json:
                json.dump(
                    {
                        'ok': True,
                        'slug': target.stem,
                        'path': str(target.resolve()),
                        'compiled': False,
                        'content': content,
                    },
                    sys.stdout,
                    indent=2,
                    ensure_ascii=False,
                )
                sys.stdout.write('\n')
            else:
                sys.stdout.write(content)
        return 0
    if args.spec_cmd == 'archive':
        sdir = find_spec_dir(Path.cwd(), args.spec_dir)
        target = resolve_spec_target_path(args.target, root=Path.cwd(), spec_dir=args.spec_dir, for_new=False)
        try:
            res = archive_spec_file(target, spec_dir=sdir)
        except FileNotFoundError as exc:
            if args.json:
                json.dump({'ok': False, 'error': str(exc)}, sys.stdout, ensure_ascii=False)
                sys.stdout.write('\n')
            else:
                sys.stderr.write(f'error: {exc}\n')
            return 1
        if args.json:
            json.dump(res, sys.stdout, indent=2, ensure_ascii=False)
            sys.stdout.write('\n')
        else:
            sys.stdout.write(f"Archived {res['from']} -> {res['to']}\n")
            if res.get('context_to'):
                sys.stdout.write(f"  context -> {res['context_to']}\n")
            for w in res.get('warnings') or []:
                sys.stderr.write(f'warning: {w}\n')
        return 0
    if args.spec_cmd == 'migrate-openspec':
        res = migrate_openspec_dir(Path(args.openspec_dir), out_dir=Path(args.out), dry_run=args.dry_run, force=args.force)
        if args.json:
            json.dump(res, sys.stdout, indent=2, ensure_ascii=False)
            sys.stdout.write('\n')
        else:
            for item in res['migrated']:
                prefix = '[dry-run] ' if args.dry_run else ''
                sys.stdout.write(f"{prefix}Migrated {item['slug']} -> {item['output_path']} ({item['scenarios_count']} scenarios)\n")
            for sk in res['skipped']:
                sys.stdout.write(f"Skipped {sk['path']}: {sk['reason']}\n")
        # Ненулевой код, если что-то пропущено (существующие цели без --force или нет исходников).
        return 1 if res['skipped'] else 0
    if args.spec_cmd == 'build':
        ctx = None
        if args.context:
            ctx = _read_context(args.context)
        compiled = compile_spec(Path(args.path), context=ctx, assets_dir=args.assets_dir, strict=args.strict)
        if compiled.warnings:
            for w in compiled.warnings:
                sys.stderr.write(f'warning: {w}\n')
        if args.output:
            out = Path(args.output)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(compiled.rendered_markdown, encoding='utf-8')
        else:
            sys.stdout.write(compiled.rendered_markdown)
        return 0
    if args.spec_cmd == 'inspect':
        path = Path(args.path)
        parsed = parse_spec_document(path.read_text(encoding='utf-8'), base_dir=path.parent)
        json.dump(parsed.to_dict(), sys.stdout, indent=2, ensure_ascii=False)
        sys.stdout.write('\n')
        return 0
    return 1

def _form_to_dict(form: Any) -> dict[str, Any]:
    return {
        "id": form.id,
        "name": form.name,
        "doc_kind": form.doc_kind,
        "description": form.description,
        "source": form.source,
        "inputs": [
            {
                "alias": slot.alias,
                "label": slot.label,
                "required": slot.required,
                "accepted_kinds": list(slot.accepted_kinds),
                "description": slot.description,
            }
            for slot in form.inputs
        ],
        "detect_rules": dict(form.detect_rules),
        "transforms": [dict(rule) for rule in form.transforms],
        "template_markdown": form.template_markdown,
    }


def build_form_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog='relator form', description='Relator Forms: встроенные и проектные формы *.form.md.')
    sub = parser.add_subparsers(dest='form_cmd', required=True)
    p_list = sub.add_parser('list', help='Список форм: встроенные + проектные из <dir>/forms/*.form.md.')
    p_list.add_argument('--dir', '--spec-dir', dest='spec_dir', default='specs', help='Каталог спецификаций с подкаталогом forms/ (по умолчанию specs).')
    p_list.add_argument('--json', action='store_true', help='Вывод JSON.')
    p_detect = sub.add_parser('detect', help='Определить kind и рекомендованные формы для JSON-файлов.')
    p_detect.add_argument('files', nargs='+', help='Пути к JSON-файлам.')
    p_detect.add_argument('--json', action='store_true', help='Вывод JSON.')
    p_gen = sub.add_parser('generate', help='Сгенерировать документ по форме из JSON-файлов.')
    p_gen.add_argument('form_id', help='ID формы (например ml-training-report).')
    p_gen.add_argument('--item', action='append', default=[], dest='items', metavar='ALIAS=PATH', help='Источник: alias=path.json (можно несколько раз).')
    p_gen.add_argument('--mix', default=None, help='JSON-файл с пользовательскими mix-правилами (список или {"mix": [...]}).')
    p_gen.add_argument('-o', '--output', default=None, help='Путь для сохранения Markdown.')
    p_gen.add_argument('--compiled', action='store_true', help='Вывести скомпилированный (rendered) Markdown; без флага — исходный Relator Markdown с плейсхолдерами.')
    p_gen.add_argument('--write-context', action='store_true', dest='write_context', help='Записать relator-context JSON рядом с -o (<stem>.relator-context.json).')
    p_gen.add_argument('--title', default=None, help='Заголовок документа.')
    p_gen.add_argument('--purpose', default=None, help='Назначение документа.')
    p_gen.add_argument('--dir', '--spec-dir', dest='spec_dir', default='specs', help='Каталог спецификаций с forms/*.form.md (по умолчанию specs).')
    p_gen.add_argument('--json', action='store_true', help='Вывод JSON.')
    return parser


def _find_item_separator(spec: str) -> int:
    idx = spec.find('=')
    return idx


def _run_form_cli(argv: list[str]) -> int:
    from .composer import digest_json_item, normalize_alias
    from .forms import detect_forms, generate_document_from_form, list_forms, load_workspace_forms

    parser = build_form_parser()
    args = parser.parse_args(argv)

    if args.form_cmd == 'list':
        custom = load_workspace_forms(Path(args.spec_dir))
        forms = list_forms(custom)
        if args.json:
            json.dump({'items': [_form_to_dict(form) for form in forms]}, sys.stdout, indent=2, ensure_ascii=False)
            sys.stdout.write('\n')
        else:
            for form in forms:
                sys.stdout.write(f"{form.id:<24} {form.doc_kind:<8} {form.source:<10} {form.name}\n")
                if form.description:
                    sys.stdout.write(f"  {form.description}\n")
                if form.inputs:
                    slot_parts = [slot.alias + ('*' if slot.required else '') for slot in form.inputs]
                    sys.stdout.write(f"  входы: {', '.join(slot_parts)}\n")
        return 0

    if args.form_cmd == 'detect':
        items: list[dict[str, Any]] = []
        described: list[dict[str, Any]] = []
        for raw_path in args.files:
            path = Path(raw_path)
            try:
                data = json.loads(path.read_text(encoding='utf-8'))
            except FileNotFoundError:
                msg = f'Файл не найден: {path}'
                if args.json:
                    json.dump({'ok': False, 'error': msg}, sys.stdout, ensure_ascii=False)
                    sys.stdout.write('\n')
                else:
                    sys.stderr.write(f'error: {msg}\n')
                return 1
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                msg = f'Не удалось прочитать JSON {path}: {exc}'
                if args.json:
                    json.dump({'ok': False, 'error': msg}, sys.stdout, ensure_ascii=False)
                    sys.stdout.write('\n')
                else:
                    sys.stderr.write(f'error: {msg}\n')
                return 1
            try:
                alias = normalize_alias(path.stem)
            except TemplateError:
                alias = 'item'
            base_alias = alias
            counter = 2
            while alias in {entry['alias'] for entry in items}:
                alias = f'{base_alias}_{counter}'
                counter += 1
            item = {'alias': alias, 'data': data, 'title': path.stem, 'source': str(path)}
            items.append(item)
            digest = digest_json_item(data)
            described.append({'alias': alias, 'path': str(path), 'kind': digest['kind'], 'summary': digest['summary'].get('text', '')})
        detected = detect_forms(items)
        if args.json:
            json.dump({'items': described, 'detected_forms': detected, 'forms': detected}, sys.stdout, indent=2, ensure_ascii=False)
            sys.stdout.write('\n')
        else:
            for entry in described:
                sys.stdout.write(f"{entry['alias']}: kind={entry['kind']} — {entry['summary']}\n")
            for form in detected:
                sys.stdout.write(f"  recommended: {form['id']} (score={form.get('score')}) — {form.get('reason', '')}\n")
        return 0

    if args.form_cmd == 'generate':
        items_list: list[dict[str, Any]] = []
        for spec in args.items or []:
            raw_spec = str(spec)
            idx = _find_item_separator(raw_spec)
            if idx > 0:
                alias_raw, path_raw = raw_spec[:idx], raw_spec[idx + 1:]
            else:
                path_raw = raw_spec
                alias_raw = Path(path_raw).stem
            path = Path(path_raw)
            try:
                data = json.loads(path.read_text(encoding='utf-8'))
            except FileNotFoundError:
                msg = f'Файл item не найден: {path}'
                if args.json:
                    json.dump({'ok': False, 'error': msg}, sys.stdout, ensure_ascii=False)
                    sys.stdout.write('\n')
                else:
                    sys.stderr.write(f'error: {msg}\n')
                return 1
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                msg = f'Не удалось прочитать JSON item {path}: {exc}'
                if args.json:
                    json.dump({'ok': False, 'error': msg}, sys.stdout, ensure_ascii=False)
                    sys.stdout.write('\n')
                else:
                    sys.stderr.write(f'error: {msg}\n')
                return 1
            items_list.append({'alias': alias_raw, 'data': data, 'source': str(path), 'title': path.stem})
        mix_rules: list[dict[str, Any]] | None = None
        if args.mix:
            try:
                raw_mix = json.loads(Path(args.mix).read_text(encoding='utf-8'))
                if isinstance(raw_mix, dict) and isinstance(raw_mix.get('mix'), list):
                    raw_mix = raw_mix['mix']
                if not isinstance(raw_mix, list):
                    raise TemplateError('mix JSON должен быть списком правил или {"mix": [...]}.')
                mix_rules = raw_mix
            except (OSError, UnicodeDecodeError, json.JSONDecodeError, TemplateError) as exc:
                msg = f'Не удалось прочитать mix {args.mix}: {exc}'
                if args.json:
                    json.dump({'ok': False, 'error': msg}, sys.stdout, ensure_ascii=False)
                    sys.stdout.write('\n')
                else:
                    sys.stderr.write(f'error: {msg}\n')
                return 1
        custom = load_workspace_forms(Path(args.spec_dir)) if args.spec_dir else []
        try:
            doc = generate_document_from_form(
                args.form_id,
                items_list,
                mix=mix_rules,
                title=args.title,
                purpose=args.purpose,
                custom_forms=custom,
                compile_now=True,
            )
        except TemplateError as exc:
            if args.json:
                json.dump({'ok': False, 'error': str(exc)}, sys.stdout, ensure_ascii=False)
                sys.stdout.write('\n')
            else:
                sys.stderr.write(f'error: {exc}\n')
            return 1
        content = doc.rendered_markdown if args.compiled else doc.source_markdown
        context_path: Path | None = None
        if args.write_context:
            if args.output:
                out_path = Path(args.output)
                context_path = out_path.with_name(out_path.stem + '.relator-context.json')
            else:
                context_path = Path(f'{doc.form_id}.relator-context.json')
            context_path.parent.mkdir(parents=True, exist_ok=True)
            context_path.write_text(json.dumps(doc.relator_context, ensure_ascii=False, indent=2, default=str), encoding='utf-8')
        if args.output:
            out_path = Path(args.output)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(content, encoding='utf-8')
        if args.json:
            payload = {
                'ok': True,
                'form_id': doc.form_id,
                'doc_kind': doc.doc_kind,
                'title': doc.title,
                'purpose': doc.purpose,
                'source_markdown': doc.source_markdown,
                'rendered_markdown': doc.rendered_markdown,
                'content': content,
                'relator_context': doc.relator_context,
                'warnings': list(doc.warnings),
                'detected_forms': doc.detected_forms,
                'output': str(args.output) if args.output else None,
                'context_path': str(context_path) if context_path else None,
            }
            json.dump(payload, sys.stdout, indent=2, ensure_ascii=False, default=str)
            sys.stdout.write('\n')
            for warning in doc.warnings:
                sys.stderr.write(f'warning: {warning}\n')
        else:
            if not args.output:
                sys.stdout.write(content)
            else:
                sys.stdout.write(f'Wrote {args.output}\n')
                if context_path:
                    sys.stdout.write(f'Wrote {context_path}\n')
            for warning in doc.warnings:
                sys.stderr.write(f'warning: {warning}\n')
        return 0
    return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='relator',
        description='Спецификации, формы из JSON и сборка отчётов в Markdown и HTML.',
        usage='%(prog)s spec КОМАНДА … | form КОМАНДА … | --template ФАЙЛ [параметры]',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Спецификации
  relator spec new payment --title "Оплата"
  relator spec list
  relator spec validate payment --strict
  relator spec build specs/payment.md -o payment.md
  relator spec --help

Формы
  relator form list
  relator form generate --help

Отчёты
  relator --template report.md --context data.json --print""",
    )
    parser.add_argument('--template', required=True, help='Файл шаблона отчёта.')
    parser.add_argument('--context', help='JSON-объект с данными отчёта.')
    parser.add_argument('--output', help='Куда записать отчёт.')
    parser.add_argument('--print', dest='print_only', action='store_true', help='Показать отчёт в терминале.')
    parser.add_argument('--assets-dir', help='Каталог для изображений.')
    parser.add_argument('--inspect', action='store_true', help='Показать структуру шаблона в JSON без сборки.')
    return parser


def _read_context(path: str) -> dict[str, Any]:
    try:
        context = json.loads(Path(path).read_text(encoding='utf-8'))
    except json.JSONDecodeError as exc:
        raise TemplateError(f'Некорректный JSON в {path} (строка {exc.lineno}, столбец {exc.colno}).') from exc
    if not isinstance(context, dict):
        raise TemplateError(f'В файле {path} ожидается JSON-объект с именованными полями.')
    return context


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        return _run(args)
    except (OSError, UnicodeError, TemplateError) as exc:
        if isinstance(exc, FileNotFoundError) and exc.filename:
            message = f'Файл не найден — {exc.filename}'
        elif isinstance(exc, UnicodeError):
            message = 'Проверьте кодировку файла. Ожидается UTF-8.'
        else:
            message = str(exc)
        if '--json' in args:
            print(json.dumps({'ok': False, 'error': message}, ensure_ascii=False))
        else:
            print(f'relator: {message}', file=sys.stderr)
        return 1


def _run(raw_argv: list[str]) -> int:
    if raw_argv and raw_argv[0] == 'spec':
        return _run_spec_cli(raw_argv[1:])
    if raw_argv and raw_argv[0] == 'form':
        return _run_form_cli(raw_argv[1:])
    parser = build_parser()
    args = parser.parse_args(raw_argv)
    if args.inspect:
        manifest = build_template_manifest(Path(args.template))
        json.dump(manifest, sys.stdout, indent=2, ensure_ascii=False)
        sys.stdout.write('\n')
        return 0
    if not args.context:
        parser.error('Для сборки укажите --context. Для просмотра структуры используйте --inspect.')
    context = _read_context(args.context)
    template = Template(args.template, assets_dir=args.assets_dir)
    prefix = '__slot__'
    merged_extra: dict[str, Any] = {}
    for name, value in context.items():
        if isinstance(name, str) and name.startswith(prefix) and (len(name) > len(prefix)):
            merged_extra[name] = value
        else:
            template.data([name, value])
    extra = merged_extra if merged_extra else None
    if args.print_only:
        template.print(extra=extra)
    if args.output:
        template.compile(args.output, extra=extra)
    if not args.print_only and (not args.output):
        parser.error('Укажите --output для записи отчёта или --print для вывода в терминал.')
    return 0
