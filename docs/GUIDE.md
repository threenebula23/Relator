# Руководство по relator

Библиотека на PyPI называется **relator**, импорт в Python: `relator` (не имя пакета из каталога репозитория).

## Установка

```bash
pip install relator
pip install "relator[integrations]"
```

Разработка из клона: каталог с `pyproject.toml`, затем `pip install -e .` или `PYTHONPATH=src` при запуске скриптов.

## Схема работы

1. Файл шаблона `.md` или `.html`.
2. `Template(path, assets_dir=..., sql_dialect=...)` читает файл.
3. `data(["имя", значение])` и при необходимости `slot("имя", "текст")` задают контекст.
4. `render()`, `print()` или `compile(path, save_context=...)` формируют результат; при необходимости `inject(путь_к_отчёту_или_json)` подгружает сохранённый контекст.

Суффикс шаблона задаёт режим медиа: для `.html` вывод картинок ближе к HTML, для `.md` — Markdown-вставки.

## Плейсхолдеры `[[...]]`

Имена служебных пространств пишутся **заглавными** (`TABLE`, `LIST`, …).

| Запись | Назначение |
|--------|------------|
| `[[имя]]` | Значение из контекста; путь `[[a.b]]` — вложенный ключ или атрибут, если первый сегмент не совпал с правилами ниже |
| `[[TABLE.var]]` | Таблица Markdown по списку словарей `var` |
| `[[TABLE.var.NUMBERED]]` | Та же таблица с колонкой `#` 1…N |
| `[[TABLE.var.INDEX0]]` | Колонка `#` с индексами 0…N-1 |
| `[[TABLE.var.HTML]]` | HTML `<table>` |
| `[[LIST.var]]` | Маркированный список |
| `[[ENUM.var]]` | Нумерованный список |
| `[[MEDIA.var]]` | Картинка (PIL, matplotlib Figure, путь к файлу); файлы пишутся в `assets_dir` |
| `[[MEDIA.var.PATH]]` | Путь к сохранённому файлу |
| `[[MEDIA.var.HTML]]` / `[[MEDIA.var.MD]]` | Явный формат вставки |
| `[[SQL.var]]` | SQL из строки или объекта с текстом запроса (см. исходники при сложных типах) |
| `[[ORM.var.TABLE]]`, `[[ORM.var.NAME]]`, `[[ORM.var.DDL]]` | Таблица SQLAlchemy; нужен `relator[sqlalchemy]`, для DDL полезен `sql_dialect` в конструкторе |
| `[[PYDANTIC.M.TABLE]]`, `[[PYDANTIC.M.JSON_SCHEMA]]`, `[[PYDANTIC.M.EXAMPLE]]`, `[[PYDANTIC.M.UML]]` | Pydantic-модель, список моделей или класс; `UML` строит Mermaid `classDiagram` (`UML_RAW` без ограждения) |
| `[[ORM.var.TABLE]]`, `[[ORM.var.NAME]]`, `[[ORM.var.DDL]]`, `[[ORM.var.UML]]` | Таблица SQLAlchemy, список таблиц или `MetaData`; `UML` строит Mermaid `erDiagram` (`UML_RAW` без ограждения) |
| `[[UML.var]]`, `[[MERMAID.var]]` | Mermaid-диаграмма из сырой строки или словаря (`kind`: `sequence`, `class`, `state`, `er`, `flowchart`, `activity`, `dfd`, `usecase`, `component`, `deployment`, `c4`). Суффиксы: `RAW` (без ограждения), `MATRIX` (для `state` — Markdown-таблица «состояние × событие» с подсветкой пробелов), `SUMMARY` (текстовая сводка) |
| `[[TREE.var]]` | ASCII-дерево каталогов из вложенного `dict`: ключ — имя файла или папки; **непустой** вложенный `dict` — папка с детьми; `None` или пустой `{}` — файл без потомков. Один корневой ключ даёт строку `имя/` и детей внутри; несколько ключей на верхнем уровне — корень `./`. Суффиксы: `COMPACT` (без декоративной строки `│` после корня), `DIRS_FIRST` (сначала подкаталоги, затем файлы, внутри групп по имени) |
| `[[JSON.var]]` | Значение в JSON в блоке кода Markdown. Суффиксы: `RAW` (только текст JSON без ограждения), `INLINE` (одна строка, без отступов) |
| `[[CELL.INDEX]]`, `[[CELL.ONE]]`, `[[CELL.COUNT]]` | Только внутри цикла `%%len=%%` |
| `[[ITEM]]` | Текущий элемент цикла как краткая строка |

Двухсегментные пути вида `[[seq.KEYS]]`, `[[seq.DIVIDER]]`, `[[seq.VALUES]]` относятся к **той же** переменной `seq`, что и цикл `%%len=seq%%`: `VALUES` подставляет строку таблицы для текущей итерации.

## Циклы

Открытие: строка с `%%len=ИМЯ` (допустима и запись `%%len=ИМЯ%%`). Закрытие: отдельная строка с `%%`. Тело повторяется для каждого элемента последовательности `ИМЯ` из корневого контекста.

## Секция `%%render%%`

Открытие: строка ровно `%%render%%`. Закрытие: строка с `%%`. Тело обрабатывается **один раз** (плейсхолдеры, вложенные `%%len=%%` и другие `%%render%%` внутри — как в обычном шаблоне). Если в файле и цикл, и `%%render%%`, сначала обрабатывается тот блок, чья открывающая строка встречается раньше.

## Сохранение контекста и `inject`

- `compile(path, save_context=True)` — рядом с `path` создаётся JSON `stem.relator-context.json` (для `out/report.md` это `out/report.relator-context.json`) с копией контекста, пригодной для `json`: скаляры, списки и словари; объекты вроде PIL/matplotlib в JSON не попадают — вместо них строка-заглушка `<non-serializable:ИмяТипа>`. Чтобы снова вставить графики, после `inject` передайте медиа через `data`/`render(extra=...)`.
- `compile(path, save_context=Path(".../ctx.json"))` — записать контекст в указанный файл.
- `inject(путь)` — если передан `.json`, читается он; если путь к `.md`/`.html`, читается соседний `stem.relator-context.json` (или явный второй аргумент `context_path=...`). Загруженные ключи **сливаются** в текущий контекст (`update`); при `replace=True` контекст перед слиянием очищается. Дальше можно снова вызывать `data([...])` и пересобирать отчёт.

## Слоты

В шаблоне: `@@имя@@`. В коде: `template.slot("имя", "...")` или при `compile_template` / `render(extra=...)` ключи `__slot__имя` в словаре.

## Функции без класса

- `compile_template(template_path, context_dict, output_path, ..., save_context=...)` — контекст одним словарём; слоты через `__slot__*`.
- `build_template_manifest(template)` — какие ключи и слоты ожидаются.
- `validate_template_context(template, context)` — проверка до рендера; бросает `TemplateError`.

Низкоуровневый `relator.engine.render_template(text, root_context, assets_dir, kind, ...)` полезен для коротких строк без файла.

## CLI

```bash
relator --template path.md --inspect
relator --template path.md --context ctx.json --output out.md

# Универсальные спецификации (под любые парадигмы и процессы)
relator spec templates
relator spec init docs/feature.md --template oop --title "Потоки камер"
relator spec build docs/feature.md --context docs/feature.relator-context.json -o dist/feature.md
relator spec inspect docs/feature.md

# Рабочая область спецификаций (замена OpenSpec)
relator spec init-repo --agents all
relator spec new auth-refresh --template feature --title "Обновление токенов"
relator spec list --dir specs
relator spec status --dir specs
relator spec validate --all
relator spec view auth-refresh --compiled
relator spec archive auth-refresh
relator spec migrate-openspec openspec --out specs --dry-run
```

## Универсальный формат спецификаций (`relator.spec`)

Гибридный `.md` с лёгким YAML frontmatter (`spec_format: relator-spec/v1`), совместимый с Obsidian, Git и любыми стилями разработки (`feature`, `oop`, `process`, `agent`, `rup`, `v_model`, `ui`, `adr`):

- Обратные кавычки любой парной длины и ограждённые блоки кода защищают примеры от подстановки. В строке ``Показать `[[title]]` и вывести [[title]]`` вычисляется только последнее выражение. Это правило распространяется на слоты, циклы, ссылки на изображения и узлы Mermaid вида `id[[Subroutine]]`.
- Шаги сценария «Дано», «Когда», «Тогда» должны содержать текст. Если шаг пуст или отсутствует, `relator spec validate` сообщает название сценария и пропущенный шаг, а `--strict` завершает проверку с кодом 1. Полные сценарии того же документа по-прежнему извлекаются.
- В нестрогом режиме (`strict=False`) нерешённые плейсхолдеры не падают, а остаются в тексте и попадают в `warnings`.
- `[[MEDIA.var]]` поддерживает `str`/`Path`, `PIL.Image`, `matplotlib.Figure`, сырые `bytes` (PNG/JPG/GIF/WebP/SVG) и dict-дескрипторы `{"path"|"bytes"|"base64"|"svg"|"image"|"figure", "alt", "caption", "width"}`.

## Рабочая область спецификаций (`relator spec`)

Команды ведут каталог спек в формате `relator-spec/v1`: `specs/*.md`, `specs/archive/`, `specs/assets/`, sidecar-контекст `<stem>.relator-context.json`, `specs/spec.config.json`.

| Команда | Аргументы и флаги | Поведение и JSON |
| --- | --- | --- |
| `relator spec init-repo` | `[root]`, `--dir specs` (`--spec-dir`), `--agents all\|claude,opencode,codex,cursor,lorne,dsh`, `--default-template feature`, `--halvo-mode`, `--force`, `--json` | Создаёт `specs/`, `archive/`, `assets/`, `spec.config.json`, `README.md`, идемпотентный управляемый блок в `AGENTS.md`/`CLAUDE.md` и конфиги выбранных агентов. JSON: `root`, `spec_dir`, `config_path`, `created`, `updated`, `agents`, `halvo_mode`. |
| `relator spec new` | `<target>`, `--template`, `--title`, `--purpose`, `--paradigm`, `--lifecycle`, `--with-context`, `--dir`, `--force`, `--json` | Создаёт `.md` по явному пути или `<spec_dir>/<slug>.md`. Без `--force` существующий файл не перезаписывается (exit `1`). JSON: `ok`, `slug`, `path`, `template`, `created`, `context_path`. |
| `relator spec list` | `--dir`, `--archived`, `--json` | Список из `discover_local_specs`. JSON: `{"items": [...]}`. |
| `relator spec status` | `--dir`, `--archived`, `--json` | Та же выборка + в таблице ошибки/предупреждения и `halvo_spec`/`version`/`synced_sha`; JSON — те же поля в `items`. |
| `relator spec validate` | `[target]`, `--all`, `--dir`, `--strict`, `--json` | Проверяет один файл/слаг или весь workspace (frontmatter, H1/title, битые картинки, пустой/неизвестный Mermaid, предупреждения Relator, матрица состояний). JSON: `ok`, `total`, `failed`, `warnings_total`, `results`. Exit `0`/`1`. |
| `relator spec view` | `[target]`, `--dir`, `--compiled`, `--context`, `--json` | Без `--compiled` печатает сырой текст спеки, с `--compiled` — скомпилированный (sidecar-контекст подхватывается автоматически); без `target` — список активных спек. JSON: `ok`, `slug`, `path`, `compiled`, `content` (+ `title`, `warnings` для скомпилированной). |
| `relator spec archive` | `<target>`, `--dir`, `--json` | Переносит спеку в `<spec_dir>/archive/YYYY-MM-DD-<slug>.md`, ставит `status: archived` и `archived_at`, переписывает `./assets/` → `../assets/` вне fenced-блоков. JSON: `ok`, `slug`, `from`, `to`, `context_to`, `context_files`, `warnings`. |
| `relator spec migrate-openspec` | `[openspec_dir]` (по умолчанию `openspec`), `--out specs`, `--dry-run`, `--force`, `--json` | Конвертирует `openspec/changes/*` и `openspec/specs/*` в `relator-spec/v1`: `Scenario:` → `### Сценарий:`, `GIVEN/WHEN/THEN/AND` → `Дано/Когда/Тогда`/`И`. JSON: `migrated`, `skipped`, `dry_run`, `force`, `out_dir`. |

### JSON и exit codes

- `--json` пишет в stdout только JSON (без Rich/ANSI, с отступами `indent=2`), поэтому `jq`/`json.loads` применимы ко всем `--json`-ответам; обычный вывод в non-TTY — plain-строки, в TTY — Rich-таблицы/панель.
- `0` — успех (в т.ч. `validate`, когда ошибок нет, и `migrate-openspec --dry-run` без `skipped`).
- `1` — `validate` нашёл ошибки; `new` без `--force` по существующему файлу или с неизвестным шаблоном; `view`/`archive` не нашли спеку; `migrate-openspec` что-то пропустил (`skipped` непуст: цель существует без `--force` или нет исходных markdown-файлов).
- `2` — ошибка аргументов argparse (неизвестный флаг, нет обязательного аргумента).
- Ошибки команд (`new`, `view`, `archive`) при `--json` печатаются в stdout как `{"ok": false, "error": "…"}`; без `--json` — `error: …` в stderr.
- `--dir` — каталог спек (не корень проекта): `--dir specs` эквивалентен `--spec-dir specs`. Без него `find_spec_dir` ищет `specs/spec.config.json` или `.halvo/specs.json` вверх до корня git, иначе берёт `<cwd>/specs`. У `list`/`status` раньше `--dir` означал корень проекта — теперь это каталог спек, как в контракте.

### Генерируемые конфиги агентов (`--agents`)

`--agents all` (или без флага) включает `claude`, `opencode`, `codex`, `cursor`, `lorne`, `dsh`. Для частичного набора перечислите через запятую: `--agents claude,dsh`.

| Путь | Когда создаётся |
| --- | --- |
| `AGENTS.md`, `CLAUDE.md` | Управляемый блок `<!-- relator-spec:start -->` … `<!-- relator-spec:end -->`; `AGENTS.md` — всегда, `CLAUDE.md` — при выборе `claude` или если файл уже есть. Текст вне блока сохраняется, блок при повторе обновляется на месте без дублирования. |
| `.claude/commands/spec-new.md`, `spec-validate.md`, `spec-sync.md` | `claude` |
| `.opencode/commands/spec-new.md`, `spec-sync.md` | `opencode` |
| `.codex/skills/relator-spec/SKILL.md` | `codex` |
| `.cursor/rules/relator-spec.mdc` | `cursor` |
| `.lorne/rules/relator-spec.md` | `lorne` |
| `<spec_dir>/AGENT-GUIDE.md` | `dsh` |

Текст команд зависит от `--halvo-mode`: без него — `relator spec …`, с ним — `halvo spec …` и синхронизация с Halvo. Существующие файлы команд/правил/`README.md`/`spec.config.json` перезаписываются только с `--force`; без `--force` в `created`/`updated` попадают только реальные изменения, поэтому повторный `init-repo` возвращает пустые списки.

### `synced_sha` и `content_sha256`

- `normalize_spec_sha256(text)` — SHA-256 текста после приведения CRLF/CR к LF.
- `spec_content_sha256(raw_text)` вычисляет хэш текста с нормализованными переводами строк и каноническим frontmatter. Поля `halvo_spec` и `version` входят в расчёт. Поле `synced_sha` исключается.
- `discover_local_specs` возвращает `sha256` исходного текста и `content_sha256` канонического текста.
- `halvo spec status` сравнивает `local_sha` с сохранённым `synced_sha` и сверяет версии. Для автономного Markdown `local_sha` равен `content_sha256`. Если есть JSON-контекст или локальные изображения, Halvo дополнительно учитывает их содержимое. После обновления старые документы с такими файлами могут один раз получить статус `local-ahead`. Проверить план можно командой `halvo spec sync --dry-run`.

### Архивация контекста

- Sidecar `<stem>.relator-context.json` переносится в `archive/<stamp>-<stem>.relator-context.json`.
- Строковый `context_file` во frontmatter переносится в `archive/<stamp>-<имя файла>`, а в архивной спеке поле `context_file` переписывается на новое имя (относительно `archive/`), так что `compile_spec` находит контекст оттуда.
- Переносятся только существующие файлы внутри каталога спеки (`resolve` + `relative_to(src.parent)`). Файл вне каталога (`../…`), symlink наружу или отсутствующий файл не трогается: спека архивируется, причина попадает в `warnings`.
- Если `context_file` указывает на сам sidecar, файл переносится один раз как sidecar, а `context_file` обновляется на `<stamp>-<stem>.relator-context.json`.
- `context_to` — первый перенесённый файл контекста (или `None`), `context_files` — все перенесённые файлы.

### Миграция из OpenSpec

- `changes/<name>/` → `specs/<slug>.md` (proposal, design, вложенные `specs/*/spec.md`, tasks) и `specs/<name>/spec.md` → `specs/<slug>.md`; slug — `slugify_spec_name(name)`.
- Если целевой файл уже существует и не передан `--force`, он не перезаписывается: в `skipped` добавляется `{"path": "<исходный каталог>", "reason": "Target already exists: <целевой файл>"}`.
- `--dry-run` не создаёт `--out` и не пишет файлы, но показывает план в `migrated` и `skipped`.
- `--force` перезаписывает существующие цели. CLI возвращает exit `1`, если `skipped` непуст.

## Пример: шаблон и код

Шаблон `hello.md`:

```markdown
# [[title]]

@@note@@

[[TABLE.rows]]

%%len=rows
- [[CELL.ONE]]: [[ITEM]]
%%
```

Код:

```python
from pathlib import Path
from relator import Template

t = Template(Path("hello.md"), assets_dir=Path("assets"))
t.data(["title", "Отчёт"])
t.data(["rows", [{"k": 1}, {"k": 2}]])
t.slot("note", "Подпись.")
t.compile(Path("out.md"))
```

У `data` один аргумент — пара `[имя, значение]`.

## Пример: TREE, JSON, `%%render%%`, контекст и `inject`

Шаблон `report.md`:

```markdown
# [[title]]

[[TREE.fs]]

%%render%%
[[JSON.cfg]]
[[LIST.tags]]
%%
```

Шаблон `followup.md` (второй прогон после `inject`):

```markdown
Сводка: **[[title]]** / **[[version]]**
```

Код:

```python
from pathlib import Path
from relator import Template

assets = Path("assets")
t = Template(Path("report.md"), assets_dir=assets)
t.data(["title", "Мой отчёт"])
t.data(["version", "1.0"])
t.data(["fs", {"app": {"main.py": None}, "README.md": None}])
t.data(["cfg", {"env": "prod"}])
t.data(["tags", ["api", "docs"]])

out = Path("dist/report.md")
t.compile(out, save_context=True)
# рядом: dist/report.relator-context.json

t2 = Template(Path("followup.md"), assets_dir=assets)
t2.inject(out)
t2.compile(Path("dist/followup.md"))
```

Для графиков после `inject` снова передайте объекты в `data([...])` или пути к файлам в `assets` — в JSON они не сохраняются.

## Большой сквозной пример

Каталог [prototyping/example/99_full_reference](../prototyping/example/99_full_reference): длинный шаблон `template.md`, скрипт `build_report.py`, сгенерированный `dist/full_reference.md`.

## Dotted paths, циклы и графики

- Пути в `[[TABLE.*]]`, `[[LIST.*]]`, `[[ENUM.*]]`, `[[TREE.*]]`, `[[JSON.*]]`, `[[UML.*]]`, `[[MERMAID.*]]`, `[[MEDIA.*]]` могут быть вложенными: `[[TABLE.training.epochs]]`, `[[TABLE.training.epochs.NUMBERED]]`, `[[JSON.cfg.model.INLINE]]`, `[[UML.training.loss_chart.RAW]]`. Модификаторы отделяются справа; числовой сегмент индексирует список (`[[training.epochs.0.loss]]`). Плоские ключи (`[[TABLE.rows]]`) полностью совместимы.
- `resolve_context_path(parts, root_context, known_modes) -> (value, modes)` отделяет известные модификаторы (`NUMBERED`, `INDEX0`, `HTML`, `RAW`, `MERMAID`, `MATRIX`, `SUMMARY`, `COMPACT`, `DIRS_FIRST`, `INLINE`, `PATH`, `MD`), идёт по `Mapping`/числовым индексам списков и бросает `TemplateError` при отсутствии пути. `resolve_basic_path(path, context_stack, loop_stack=None)` понимает индексы списков и активный цикл.
- Цикл: открытие `%%len=ИМЯ` или `%%len=ИМЯ%%`, закрытие — отдельная строка `%%`. Имя может быть dotted: `%%len=training.epochs%%`. Внутри цикла текущий элемент доступен как `[[training.epochs.i.loss]]` / `[[training.epochs.loss]]` (и по последнему сегменту `[[epochs.loss]]`), как `[[ITEM.loss]]` / `[[ITEM.a.b]]`, через `[[ITEM]]`, `[[CELL.INDEX]]`, `[[CELL.ONE]]`, `[[CELL.COUNT]]`, а также `[[training.epochs.KEYS]]`, `[[training.epochs.VALUES]]`, `[[training.epochs.TABLE.NUMBERED]]`. Текущий элемент кладётся в локальную область под полным именем переменной цикла; корневые объекты контекста не изменяются.
- Манифест (`build_template_manifest`): `len_loop_vars` содержит полный путь (`training.epochs`), `context_keys` — корневой ключ (`training`); `placeholders_requiring_loop` включает `ITEM.*`, `CELL.*`, `.i.` и `.VALUES`.
- Графики — словарь с `kind`:
  - `"xychart"` → `xychart-beta`: `title?`, `x`/`labels`, `y_label?`, `y_min?`, `y_max?`, `series: [{name?, type?: "line"|"bar", values}]` или одиночный `values` + `chart_type`. Нечисловые/`NaN`/`Inf`/`None` значения отбрасываются вместе с соответствующими позициями оси X; при отсутствии валидных данных возвращается пустая строка.
  - `"pie"` → `pie showData`: `title?`, `items: [{label, value}]` или `data: {label: value}`. Принимаются только неотрицательные конечные числа (строки с числами приводятся), остальное отбрасывается.
  - Режимы: `MERMAID` (ограждение/`<pre class="mermaid">`), `RAW` (чистый DSL), `SUMMARY` (сводка). `detect_diagram_kind` распознаёт `xychart-beta` → `xychart`, `pie` → `pie`.

```python
from relator import render_uml
print(render_uml({"kind": "xychart", "title": "Loss", "x": [1, 2, 3],
                  "series": [{"name": "loss", "type": "line", "values": [0.9, 0.5, 0.4]}]}, mode="RAW"))
```

## Композитор JSON (`relator.composer`)

`compose_items(items, *, mix=None, form_mix=None, custom_forms=None) -> ComposedContext`:

- `items` — последовательность `{alias, data, kind?, title?, item_id?, source?}`; `ComposedContext` — dataclass с полями `context`, `digested`, `items_meta`, `warnings`, `detected_forms`.
- В `context`: сырой `data` под нормализованным `alias`, `_items_meta` (`alias → {alias, kind, title, item_id, source}`), `_digested` (`alias → digest_json_item(...)`), затем результаты правил. Сначала `form_mix`, потом `mix`.
- Лимиты: `MAX_ITEMS = 20`, `MAX_RULES = 40` (суммарно form_mix + mix), `MAX_RESULT_LINES = 2000` строк JSON-результата правила, `MAX_JSON_ITEM_BYTES = 1048576`. Превышение лимитов items/rules/размера — `TemplateError`; превышение строк результата или ошибка правила — warning и пропуск этого правила.
- `normalize_alias(raw)`: недопустимые символы → `_`, ведущая цифра → префикс `item_`, пустой/зарезервированный (`_items_meta`, `_digested`, `_relator_sources`, любой `_...`) → `TemplateError`.
- Никакого `eval`/`exec`: только 10 операций `MIX_OPS`:

| `op` | Ключевые параметры | Результат |
| --- | --- | --- |
| `dict_to_table` | `source`, `key_col="Параметр"`, `val_col="Значение"`, `flatten=True` | список строк таблицы; вложенные словари раскрываются через точку |
| `diff_metrics` | `left`, `right`, `left_label="Baseline"`, `right_label="Current"`, `lower_is_better?` (список метрик или `{метрика: bool}`) | колонки `Метрика`, `left_label`, `right_label`, `Δ`, `Δ%`, `Итог` (`лучше`/`хуже`/`без изменений`/`—`); по умолчанию меньше лучше для `loss`, `error`, `latency`, `wer`, `cer`, `mae`, `mse`, `rmse`, `perplexity`, `failed` |
| `diff_dicts` | `left`, `right`, `left_label`, `right_label`, `only_changed=True` | `Параметр`, `left_label`, `right_label`, `Изменение` (`добавлено`/`удалено`/`изменено`/числовая дельта/`без изменений`) |
| `series_chart` | `source`, `x?`, `y` (`str` или список), `title`, `y_label?`, `y_min?`, `y_max?`, `chart_type="line"\|"bar"`; альтернативно `labels` + `series: [{name?, type?, values}]` | словарь `{"kind": "xychart", ...}` для `[[UML.<as>]]` |
| `confusion_table` | `source`, `labels_source?` (путь в контексте или список) | строки таблицы: первый столбец `Истина \ Прогноз`; входы `{labels, matrix}`, `{labels, values}` (плоская матрица), `{labels: {...}}`, список записей `{actual, predicted, count}` |
| `merge_lists` | `sources: list[str]`, `tag_field="_source"` | объединённый список; в каждую запись добавляется тег источника |
| `join_lists` | `left`, `right`, `on` или `left_on`/`right_on`, `how="left"\|"inner"`, `right_prefix=""` | соединение списков словарей по ключу (можно dotted); правые колонки получают префикс |
| `merge_objects` | `sources: list[str]`, `strategy="override"\|"keep"` | глубокое слияние словарей |
| `query_list` | `source`, `where?: [{field, op: eq\|neq\|gt\|gte\|lt\|lte\|contains, value}]`, `sort_by?`, `desc?`, `limit?`, `pick?` | отфильтрованный/отсортированный/усечённый срез |
| `aggregate` | `source`, `group_by?` (строка/список), `metrics: [{field?, fn: count\|sum\|avg\|min\|max, as?}]` | строки `group_by` + агрегаты; `count` без `field` считает строки, с `field` — непустые значения |

- `source`/`left`/`right` — dotted path от корня контекста (`training.metrics`, `baseline.hyperparams`) или список альтернативных путей (`["results.cases", "results"]`). `x`/`y` для `series_chart`: если `source` — список строк, это поля строки; если словарь — путь внутри объекта (`epochs.loss`) или колонка-список (`metrics.accuracy`). Поле `optional: true` в правиле превращает `TemplateError`/отсутствие источника в пустой результат (`[]`, `{}` или пустой chart) без warning.
- `digest_json_item(data, *, hint_kind=None, custom_forms=None)` → `{"kind", "summary", "derived", "detected_forms"}`. `kind`: `ml_training` (есть `metrics`/`hyperparams`/`epochs`/`model`/`training`), `benchmark` (`cases`/`results`-список, `benchmark`/`scores`, список кейсов со `status`), `test_report` (`tests`/`test_results`/`passed`+`failed`), `api_schema` (`openapi`/`swagger`/`paths`/`endpoints`/`components.schemas`), `architecture` (`components`/`services`/`deployments`/`layers`/`modules`/`architecture`), иначе `custom`.
  - `summary`: `{text, kind, kpis: [{label, value}], counts}`; `text` — одна строка.
  - `derived`: `metrics_table`, `hyperparams_table`, `epochs_chart`, `confusion_table`, `status_pie` (по наличию; для benchmark/test_report `status_pie` присутствует всегда, при отсутствии статусов — с пустыми `items`); для `api_schema` — `endpoints_table` (`method`/`path`/`summary`), `endpoint_scenarios` (`summary` и отформатированный вызов `call`), `schemas_table` (`schema`/`fields`), `endpoints_diagram` (flowchart), `er_diagram` (erDiagram из `components.schemas`).
  - `detected_forms`: `[{id, name, score, reason, source}]` — рекомендации форм (включая `custom_forms`).

```python
from relator import compose_items, digest_json_item

digest = digest_json_item(training)
print(digest["kind"], digest["summary"]["text"], digest["summary"]["kpis"])
res = compose_items(
    [{"alias": "training", "data": training}, {"alias": "baseline", "data": baseline}],
    mix=[
        {"op": "diff_metrics", "as": "metrics_diff", "left": "baseline.metrics", "right": "training.metrics"},
        {"op": "query_list", "as": "top_loss", "source": "training.epochs", "sort_by": "loss", "limit": 1, "pick": ["epoch", "loss"]},
        {"op": "bad_op", "as": "ignored"},  # попадёт в warnings
    ],
)
print(res.warnings, res.context["metrics_diff"], res.context["_items_meta"])
```

## Формы (`relator.forms`)

Типы: `FormInputSlot(alias, label, required=False, accepted_kinds=(), description="")`, `FormDefinition(id, name, doc_kind, description, inputs, detect_rules, transforms, template_markdown, source="builtin")`, `GeneratedDocument(form_id, doc_kind, title, purpose, source_markdown, rendered_markdown, relator_context, composed_context, warnings, form_name, detected_forms)` с методом `to_dict()`.

API: `list_forms(custom_forms=None)`, `get_form(form_id, custom_forms=None)` (`TemplateError`, если формы нет), `detect_forms(items, custom_forms=None)`, `load_workspace_forms(spec_dir)`, `parse_form_markdown(text, default_id="form")`, `parse_form_text`, `parse_form_file(path)` / `load_form_file` / `read_form_file`, `generate_document_from_form(form_id, items, *, mix=None, title=None, purpose=None, custom_forms=None, compile_now=True) -> GeneratedDocument`.

- `items` для генерации — список `{alias, data, title?, item_id?, source?, kind?}` (или словарь `{alias: data}`). Обязательные входы формы проверяются: отсутствие обязательного alias → `TemplateError`. Для `universal-json-doc` обязателен хотя бы один item.
- `detect_forms`: входы слотов сопоставляются с items по точному `alias` (сильный признак) или по `accepted_kinds`; обязательные слоты должны совпасть. `detect_rules`: `kinds` (есть item такого kind), `require_keys` (в одном item есть все ключи), `any_keys` (хотя бы один ключ), `min_items`/`max_items`, `aliases` (обязательные alias), `keywords`, `prefer_aliases`, `any_items` (форма для любых items, например universal), `base_score`, `boost`. Оценка `score` в `[0, 1]`, сортировка по убыванию.
- Встроенные формы: `ml-training-report` (report: `training` обяз., `baseline`/`eval` опц.), `model-comparison` (report: `baseline`+`candidate` обяз., `extra` опц.), `qa-benchmark-report` (report: `results` обяз., `previous` опц.), `api-data-spec` (spec: `schema` обяз., `examples`/`architecture` опц.), `universal-json-doc` (doc: 1..N любых JSON). Канонические входы: training — `{model, hyperparams, metrics, epochs: [{epoch, loss, accuracy}], confusion_matrix: {labels, matrix}, top_errors: [{input, expected, predicted, score}]}`; baseline — `{model, hyperparams, metrics}`; results — `{cases: [{name, status: passed|failed|skipped, ...}], metrics}` или просто список кейсов; schema — OpenAPI-подобный `{openapi, info, paths, components.schemas}` или `{endpoints: [{method, path, summary}]}`.
- `source_markdown` = frontmatter `spec_format: relator-spec/v1`, `title`, `purpose`, `doc_kind`, `form` + шаблон формы, в котором `[[title]]`/`[[purpose]]` уже заменены реальными значениями, а плейсхолдеры данных (`[[TABLE.…]]`, `[[UML.…]]`, `[[JSON.…]]`, `%%len=…%%`) сохранены. `relator_context` — объединённый контекст: сырые alias, `_items_meta`, `_digested`, результаты `form_mix` и пользовательского `mix`, `_relator_sources: {form_id, items: [{alias, kind, title, item_id, source}], mix: [...], form_mix: [...]}`, а также `title`/`purpose` (если не заняты alias). `compile_now=True` компилирует `source_markdown` через `compile_spec(..., context=relator_context)`; предупреждения обеих стадий собираются в `warnings`. При `compile_now=False` `rendered_markdown == source_markdown`. Исключение компиляции не роняет генерацию: warning + `rendered_markdown = source_markdown`.
- `universal-json-doc` строит шаблон и `transforms` динамически: для каждого item — сводка digest, таблица полей (`dict_to_table`), вложенные таблицы (`query_list` + `TABLE`), списки (`ENUM`), словари (`JSON`, а при вложенных словарях ещё `TREE`), диаграммы/графики с полем `kind` (`UML`), авто `series_chart` по числовым колонкам таблиц, полный JSON-блок; для 2+ items с общими числовыми метриками (`metrics` или плоский числовой объект) добавляется `diff_metrics` относительно первого item.

### Формат `*.form.md` (проектные формы)

Файлы лежат в `<spec_dir>/forms/*.form.md`. Frontmatter разбирается встроенным YAML-подобным парсером (без PyYAML): поддерживаются вложенные block-map/list по отступам, flow-коллекции `{...}`/`[...]` (в т.ч. JSON), строки в кавычках, числа/bool/null, блочные строки `|`, `|-`, `>`, `>-`. Невалидные файлы при `load_workspace_forms` пропускаются.

```markdown
---
id: custom-release              # или slug; по умолчанию — имя файла без .form.md
name: "Кастомный релиз"
doc_kind: report                # report | spec | doc | ...
description: "Проверка релиза по метрикам"
inputs_schema:                  # синоним inputs; список или объект alias -> поля
  - alias: training
    label: "Обучение"
    required: true
    accepted_kinds: [ml_training]
  - alias: notes
    label: Заметки
    required: false
detect_rules:
  kinds: [ml_training]
  require_keys: [metrics]
  min_items: 1
  prefer_aliases: [training]
  base_score: 0.4
transforms:                     # те же mix-правила, что и у встроенных форм
  - op: dict_to_table
    as: custom_metrics
    source: training.metrics
    key_col: "Метрика"
    val_col: "Значение"
---
# [[title]]

> [[purpose]]

[[TABLE.custom_metrics]]
```

`FormDefinition.source` для проектной формы — `"workspace"`. Кастомная форма с тем же `id` заменяет встроенную (порядок `list_forms`: встроенные, затем новые проектные). Пользовательский `mix` в `generate_document_from_form` выполняется после `transforms` формы и может ссылаться на их результаты или переопределять их по тому же `as`.

## CLI `relator form`

| Команда | Флаги | Назначение |
| --- | --- | --- |
| `relator form list` | `--dir specs` (алиас `--spec-dir`), `--json` | Встроенные + проектные формы из `<dir>/forms/*.form.md`. `--json` → `{"items": [{id, name, doc_kind, description, source, inputs: [{alias, label, required, accepted_kinds, description}], detect_rules, transforms, template_markdown}]}` |
| `relator form detect <file.json> ...` | `--json` | Определяет kind/summary каждого файла (alias из имени файла, нормализуется) и рекомендованные формы. `--json` → `{"items": [{alias, path, kind, summary}], "detected_forms": [...], "forms": [...]}` |
| `relator form generate <form_id> --item alias=path.json ...` | `--mix mix.json`, `-o/--output out.md`, `--compiled`, `--write-context`, `--title`, `--purpose`, `--dir specs`, `--json` | Генерирует документ. Без `--compiled` в файл/stdout пишется `source_markdown`, с `--compiled` — `rendered_markdown`. `--write-context` пишет `<stem>.relator-context.json` рядом с `-o` (без `-o` — `<form_id>.relator-context.json`). `--mix` принимает JSON-список правил или `{"mix": [...]}`. `--json` → `{ok, form_id, doc_kind, title, purpose, source_markdown, rendered_markdown, content, relator_context, warnings, detected_forms, output, context_path}` |

Exit codes: `0` — успех; `1` — неизвестная форма, отсутствует обязательный вход, не удалось прочитать JSON/mix (при `--json`: `{"ok": false, "error": "…"}`); `2` — ошибка аргументов argparse. Предупреждения компиляции/mix печатаются в stderr (`warning: …`) и не меняют exit code.

```bash
relator form list --dir specs
relator form detect training.json baseline.json --json
relator form generate ml-training-report \
  --item training=training.json --item baseline=baseline.json \
  --mix mix.json -o out/report.md --compiled --write-context --json
relator form generate universal-json-doc --item training=training.json --item baseline=baseline.json --compiled
```

## Ошибки

Исключение `relator.errors.TemplateError` — нехватает ключа, неверный тип для таблицы/цикла, незаполненный слот и т.д.
