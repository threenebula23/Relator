# relator

Relator собирает Markdown и HTML из спецификаций и данных JSON. В терминале доступны те же команды через `relator` и `python -m relator`.

```bash
relator spec new payment --title "Оплата" --with-context
relator spec validate payment --strict
relator spec build specs/payment.md -o payment.md
relator form list
```

Команды `spec init` и `spec new` сохраняют существующие файлы. Укажите `--force` только для намеренной замены. При ошибке JSON в соседнем файле данных обычная сборка выдаёт предупреждение, строгая завершается с ошибкой.

<details>
<summary>Relator</summary>

```
 ______________________  
|______________________| 
   |________________|    
 .-'                '-.  
(26)================(05) 
  |  ||  ||  ||  ||  |   
  |  ||  ||  ||  ||  |      111111111       1111111111    111            33333333       33333333333      00000000      00000000
  |  ||  ||  ||  ||  |      11       11     1        1    1 1           33       3      3         3     00      00     00      00
  |  ||  ||  ||  ||  |      11 1111   1     1  1111111    1 1           3  3333  3      3333   3333     0  0000  0     00 0000  0
  |  ||  ||  ||  ||  |      11 1  1   1     1  1          1 1           3  3   3  3        3   3        0  0  0  0     00 0  0  0
  |  ||  ||  ||  ||  |      11 1111   1     1  11111      1 1           3  3333   3        3   3        0  0  0  0     00 0000  0
  |  ||  ||  ||  ||  |      11       11     1      1      1 1           3         3        3   3        0  0  0  0     00      00
  |  ||  ||  ||  ||  |      11 111 11       1  11111      1 1           3   3333  3        3   3        0  0  0  0     00 000 00
  |  ||  ||  ||  ||  |      11 1 11  1      1  1          1 1           3  3   3  3        3   3        0  0  0  0     00  0 00  0
  |  ||  ||  ||  ||  |      11 1   1  1     1  1111111    1 1111111     3  3   3  3        3   3        0  0000  0     00  0   0  0
  |  ||  ||  ||  ||  |      11 1     1      1        1    1 1     1     3  3   3  3        3   3        00      00     00  0     0 
  |  ||  ||  ||  ||  |      1111     1111   1111111111    111111111     3333   3333        33333         00000000      00000     0000
   |________________|    
  |__________________|   
 |____________________|  
|______________________| 
| |||||||||||||||||||| |     --------------------------------------------------------------------------------------
|______________________| 
                                                   TEMPLATES      ▪      DATA      ▪      REPORTS
```

</details>


Шаблоны Markdown/HTML для отчётов: таблицы, списки, циклы `%%len=%%`, секции `%%render%%`, дерево `[[TREE]]`, JSON `[[JSON]]`, слоты `@@...@@`, медиа (Pillow, matplotlib), сохранение контекста при `compile` и `inject`, опционально Pydantic и SQLAlchemy.

В **v1.4.0** добавлены UML/Mermaid-диаграммы (`[[UML.*]]`, `[[MERMAID.*]]`), авто-UML из Pydantic и SQLAlchemy, расширенное медиа (сырые `bytes`, dict-дескрипторы, `alt`/`caption`/`width`) и универсальный формат спецификаций `relator-spec/v1` с командной оболочкой `relator spec` (инициализация workspace, создание/валидация/статус/архив/миграция OpenSpec, конфиги AI-агентов).

## Установка

```bash
pip install relator
pip install "relator[integrations]"
```

## Импорт

```python
from relator import Template

t = Template("template.md", assets_dir="assets")
t.data(["title", "Заголовок"])
t.compile("out.md")
```

## Спецификации `relator-spec/v1`

Гибридный формат: один `.md` с лёгким YAML frontmatter (`spec_format: relator-spec/v1`). Обычный Markdown с ```` ```mermaid ```` и картинками открывается в Obsidian, GitHub и IDE как есть; плейсхолдеры Relator (`[[UML.*]]`, `[[TABLE.*]]`, `%%len=...%%`, `@@slot@@`) и JSON-контекст (`relator_context` или sidecar `<stem>.relator-context.json`) компилируются в готовый документ. Код в обратных кавычках и ограждённых блоках сохраняется буквально. Например, в строке ``Шаблон `[[title]]` даёт [[title]]`` Relator подставит заголовок только во втором случае. Узлы Mermaid вида `A[[SubProcess]]` внутри блока диаграммы тоже сохраняются.

- **8 шаблонов:** `feature`, `oop`, `process`, `agent`, `rup`, `v_model`, `ui`, `adr` — `list_spec_templates()`, `get_spec_template(id, title=..., purpose=..., extra_frontmatter=...)`.
- **Пространство UML/Mermaid:** `[[UML.var]]` / `[[MERMAID.var]]` принимают сырую строку Mermaid или словарь с `kind`: `sequence`, `class`, `state`, `er`, `flowchart`, `activity`, `dfd`, `usecase`, `component`, `deployment`, `c4`. Режимы: `MERMAID` (fenced ```` ```mermaid ```` или `<pre class="mermaid">`), `RAW` (чистый Mermaid DSL), `MATRIX` (для `state` — Markdown-таблица «Состояние × Событие» с `— (не задано)` и числом пробелов), `SUMMARY` (краткая сводка).
- **Авто-UML из кода:** `[[PYDANTIC.Model.UML]]` / `UML_RAW` — `classDiagram` из Pydantic-модели или списка моделей (опциональность `?`, композиции `*--` / `*-- "0..*"`); `[[ORM.Model.UML]]` / `UML_RAW` — `erDiagram` из `Table`, mapped-класса, списка таблиц или `MetaData` (`PK`/`FK`, связи `}o--||` / `}o--o|`).
- **Медиа:** `[[MEDIA.var]]` — `str`/`Path`, `PIL.Image`, `matplotlib.Figure`, сырые `bytes` (PNG/JPG/GIF/WebP/SVG по сигнатурам) и dict-дескриптор `{"path"|"bytes"|"base64"|"svg"|"image"|"figure", "alt"?, "caption"?, "width"?}`. Файлы пишутся в `assets_dir`; в Markdown подпись выводится как `*caption*`, в HTML — `<figure><img ...><figcaption>...</figcaption></figure>`.
- **Гибридный режим:** `compile_spec(source, context=None, *, assets_dir=None, template_kind="md", strict=False, sql_dialect=None) -> CompiledSpec`. При `strict=False` нерешённые `[[...]]`, `%%len=...%%` и `@@...@@` не бросают исключение, а остаются в тексте и попадают в `warnings`; при `strict=True` — `TemplateError`.
- **Разбор документа:** `parse_spec_document()` -> `ParsedSpec` (`frontmatter`, `title`, `purpose`, `question`, `audience`, `scope`, `out_of_scope`, `paradigm`, `lifecycle`, сценарии RU/EN `Дано/Когда/Тогда` / `Given/When/Then`, вопросы, инварианты, диаграммы, изображения, плейсхолдеры, диагностика). `parse_frontmatter()` / `dump_frontmatter()` работают без PyYAML.

```python
from relator import compile_spec, get_spec_template

# Готовый шаблон: Markdown с диаграммами Mermaid и сценариями
text = get_spec_template("oop", title="Потоки камер", purpose="Как живёт зона наблюдения?")

# Свой документ с плейсхолдерами компилируется с контекстом
result = compile_spec("# Метрики\n\n[[TABLE.metrics]]\n", context={"metrics": [{"name": "p95", "target": "< 250 ms"}]})
print(result.rendered_markdown, result.warnings)
```

Подробнее — в [docs/GUIDE.md](docs/GUIDE.md), раздел «Универсальный формат спецификаций (`relator.spec`)».

## Рабочая область спецификаций: `relator spec`

`relator spec` ведёт каталог спек целиком (замена OpenSpec): `specs/*.md`, `archive/`, `assets/`, `*.relator-context.json`, `spec.config.json`.

| Команда | Флаги | Назначение |
| --- | --- | --- |
| `relator spec init-repo [root]` | `--dir specs` (он же `--spec-dir`), `--agents all\|claude,opencode,codex,cursor,lorne,dsh`, `--default-template feature`, `--halvo-mode`, `--force`, `--json` | Создаёт `specs/` (`archive/`, `assets/`, `spec.config.json`, `README.md`), идемпотентный блок `<!-- relator-spec:start -->…<!-- relator-spec:end -->` в `AGENTS.md`/`CLAUDE.md` и конфиги выбранных агентов. |
| `relator spec new <target>` | `--template`, `--title`, `--purpose`, `--paradigm`, `--lifecycle`, `--with-context`, `--dir`, `--force`, `--json` | Создаёт спеку по явному пути или по голому `<slug>` в `<spec_dir>/<slug>.md`. |
| `relator spec list` | `--dir`, `--archived`, `--json` | Список локальных спек (`discover_local_specs`). |
| `relator spec status` | `--dir`, `--archived`, `--json` | Сводка: сценарии, вопросы, диаграммы, ошибки/предупреждения, привязка `halvo_spec`/`version`/`synced_sha`. |
| `relator spec validate [target]` | `--all`, `--dir`, `--strict`, `--json` | Проверка одной спеки/слага или всего workspace; exit `0`/`1`. |
| `relator spec view [target]` | `--dir`, `--compiled`, `--context`, `--json` | Сырой текст спеки или скомпилированный (`--compiled`, с sidecar-контекстом); без `target` — список активных спек. |
| `relator spec archive <target>` | `--dir`, `--json` | Перенос в `<spec_dir>/archive/YYYY-MM-DD-<slug>.md`: `status: archived`, `archived_at`, `./assets/` → `../assets/` в теле, перенос sidecar и кастомного `context_file`. |
| `relator spec migrate-openspec [openspec_dir]` | `--out specs`, `--dry-run`, `--force`, `--json` | Конвертирует `openspec/changes/*` и `openspec/specs/*` в `relator-spec/v1` (`Scenario:` → `### Сценарий:`, `GIVEN/WHEN/THEN` → `Дано/Когда/Тогда`). |

- `--dir` — это каталог спек: у `init-repo` по умолчанию `specs`, у остальных команд без `--dir` ищется `specs/spec.config.json` или `.halvo/specs.json` вверх до корня git, иначе берётся `<cwd>/specs`. Прежний `--spec-dir` работает как алиас `--dir`.
- `--json` печатает машиночитаемый JSON в stdout (без Rich/ANSI); человекочитаемый вывод — plain в non-TTY и Rich-таблица в TTY.
- Exit codes: `0` — успех; `1` — `validate` нашёл ошибки, `new` без `--force` по существующему файлу или с неизвестным шаблоном, `view`/`archive` не нашли спеку, `migrate-openspec` что-то пропустил (`skipped` непуст); `2` — ошибка аргументов argparse. При `--json` ошибки команд возвращаются как `{"ok": false, "error": "…"}`.
- **Проверка сценариев.** Для каждого сценария нужны непустые шаги «Дано», «Когда» и «Тогда» или их английские эквиваленты. В режиме черновика `validate` предупреждает о пропущенном шаге. С `--strict` команда возвращает код 1.
- **Синхронизация.** `content_sha256` учитывает канонический текст без поля `synced_sha`. Halvo включает в `local_sha` также JSON-контекст и содержимое локальных изображений, на которые ссылается документ. Для проверки используйте `halvo spec status`.
- **Архивация контекста.** Sidecar `<stem>.relator-context.json` и строковый `context_file` из frontmatter переносятся в `archive/<stamp>-<имя>`, ссылка `context_file` в архивной спеке обновляется. Кастомный файл вне каталога спеки, отсутствующий или symlink наружу не переносится (пишется предупреждение в `warnings`). Если `context_file` указывает на sidecar, файл переносится один раз.
- **Миграция.** Существующая цель без `--force` не перезаписывается и попадает в `skipped` с причиной `Target already exists: <path>`; `--dry-run` не создаёт каталог `--out` и не пишет файлы.
- **Конфиги агентов** при `--agents all`: `.claude/commands/spec-{new,validate,sync}.md`, `.opencode/commands/spec-{new,sync}.md`, `.codex/skills/relator-spec/SKILL.md`, `.cursor/rules/relator-spec.mdc`, `.lorne/rules/relator-spec.md`, `<spec_dir>/AGENT-GUIDE.md`. Существующие файлы перезаписываются только с `--force`; блоки в `AGENTS.md`/`CLAUDE.md` обновляются на месте, пользовательский текст вне блока сохраняется.

## Dotted paths, циклы и графики

- **Dotted paths во всех пространствах:** `[[TABLE.training.epochs]]`, `[[TABLE.training.epochs.NUMBERED]]`, `[[LIST.training.tags]]`, `[[ENUM.tags]]`, `[[TREE.files.tree.COMPACT]]`, `[[JSON.cfg.model.RAW]]`, `[[UML.training.loss_chart]]`, `[[MERMAID.training.status_pie]]`, `[[MEDIA.logo.PATH]]`. Числовые сегменты индексируют списки: `[[training.epochs.0.loss]]`. Плоские ключи (`[[TABLE.rows]]`) работают как раньше.
- **Циклы по dotted path:** `%%len=training.epochs%% … %%` (закрытие — отдельная строка `%%`; `%%render%%` не изменился). Внутри цикла доступны `[[training.epochs.i.loss]]`, `[[training.epochs.loss]]`, `[[ITEM.loss]]` (в т.ч. вложенные `ITEM.a.b`), `[[training.epochs.KEYS]]`, `[[training.epochs.VALUES]]`, `[[CELL.INDEX/ONE/COUNT]]`. Текущий элемент кладётся в локальную область под полным именем переменной цикла, корневые объекты не перезаписываются.
- **Хелперы:** `resolve_basic_path(path, context_stack, loop_stack=None)`, `resolve_context_path(parts, root_context, known_modes) -> (value, modes)` — отделяет справа модификаторы (`NUMBERED`, `INDEX0`, `HTML`, `RAW`, `MERMAID`, `MATRIX`, `SUMMARY`, `COMPACT`, `DIRS_FIRST`, `INLINE`, `PATH`, `MD`) и идёт по `Mapping`/числовым индексам списков. Манифест шаблона хранит полный путь в `len_loop_vars` (`training.epochs`) и корневой ключ в `context_keys` (`training`).
- **Графики Mermaid:** словарь с `kind: "xychart"` → `xychart-beta` (`title?`, `x`/`labels`, `y_label?`, `y_min?`/`y_max?`, `series: [{name?, type?: "line"|"bar", values}]` либо `values` + `chart_type`); `kind: "pie"` → `pie showData` (`title?`, `items: [{label, value}]` или `data: {label: value}`). `NaN`, `Inf`, `None`, нечисловые строки и отрицательные значения pie безопасно отбрасываются; при отсутствии валидных данных возвращается пустая строка. Режимы `MERMAID`/`RAW`/`SUMMARY`, `detect_diagram_kind` возвращает `xychart`/`pie`.

```python
from relator import render_uml

chart = {"kind": "xychart", "title": "Loss", "x": ["e1", "e2"],
         "series": [{"name": "loss", "type": "line", "values": [0.9, 0.5]}]}
print(render_uml(chart, mode="RAW"))   # xychart-beta ...
print(render_uml({"kind": "pie", "items": [{"label": "passed", "value": 8}, {"label": "failed", "value": 2}]}, mode="RAW"))
```

## Композитор JSON: `relator.composer`

`compose_items(items, *, mix=None, form_mix=None) -> ComposedContext(context, digested, items_meta, warnings, detected_forms)` смешивает items `{alias, data, kind?, title?, item_id?, source?}`: сырые данные кладутся под нормализованный `alias`, метаданные — в `_items_meta`, digest каждого item — в `_digested.<alias>`. Сначала выполняются правила `form_mix`, затем пользовательский `mix` (можно переопределять результаты форм). Ошибка одного правила не роняет остальные, а попадает в `warnings`.

- **Лимиты:** `<= 20` items, `<= 40` mix-правил суммарно, `<= 2000` строк JSON-результата одного правила, `<= 1 MiB` на JSON-item (`MAX_ITEMS`, `MAX_RULES`, `MAX_RESULT_LINES`, `MAX_JSON_ITEM_BYTES`). `alias` нормализуется в `[A-Za-z_][A-Za-z0-9_]*` (`normalize_alias`); имена `_items_meta`, `_digested`, `_relator_sources` и любые с ведущим `_` запрещены. Никаких `eval`/`exec`.
- **10 операций (`MIX_OPS`):** `dict_to_table`, `diff_metrics` (эвристика «меньше = лучше» для `loss`, `error`, `latency`, `wer`, `cer`, `mae`, `mse`, `rmse`, `perplexity`, `failed`; колонки `Метрика`, `left_label`, `right_label`, `Δ`, `Δ%`, `Итог`), `diff_dicts`, `series_chart`, `confusion_table`, `merge_lists`, `join_lists`, `merge_objects`, `query_list`, `aggregate`. Параметры `source`/`left`/`right`/`x`/`y` понимают dotted paths (`training.epochs`, `baseline.metrics`) и ссылки на alias; `source` может быть списком альтернативных путей. Флаг правила `optional: true` превращает отсутствие источника/ошибку в пустой результат без warning (используется опциональными секциями форм).
- **Digest:** `digest_json_item(data, *, hint_kind=None, custom_forms=None)` → `{kind, summary, derived, detected_forms}`. `kind`: `ml_training` | `benchmark` | `test_report` | `api_schema` | `architecture` | `custom`. `summary` — `{text, kind, kpis: [{label, value}], counts}`; `derived` — присутствующие `metrics_table`, `hyperparams_table`, `epochs_chart`, `confusion_table`, `status_pie`, а для `api_schema` ещё `endpoints_table`, `schemas_table`, `endpoints_diagram`, `er_diagram`.

```python
from relator import compose_items

res = compose_items(
    [{"alias": "training", "data": training}, {"alias": "baseline", "data": baseline}],
    mix=[
        {"op": "diff_metrics", "as": "metrics_diff", "left": "baseline.metrics", "right": "training.metrics"},
        {"op": "series_chart", "as": "epochs_chart", "source": "training.epochs", "x": "epoch", "y": ["loss", "accuracy"], "title": "Эпохи"},
        {"op": "dict_to_table", "as": "hyperparams_table", "source": "training.hyperparams"},
    ],
)
print(res.context["metrics_diff"], res.warnings)
```

## Формы: `relator.forms`

`FormInputSlot(alias, label, required=False, accepted_kinds=(), description="")`, `FormDefinition(id, name, doc_kind, description, inputs, detect_rules, transforms, template_markdown, source="builtin")`, `GeneratedDocument(form_id, doc_kind, title, purpose, source_markdown, rendered_markdown, relator_context, composed_context, warnings, …)`.

- `list_forms(custom_forms=None) -> list[FormDefinition]`, `get_form(form_id, custom_forms=None)`, `detect_forms(items, custom_forms=None) -> [{id, name, score, reason, source}]`, `load_workspace_forms(spec_dir)` (читает `<spec_dir>/forms/*.form.md`), `parse_form_markdown(text, default_id=...)` / `parse_form_file(path)`.
- `generate_document_from_form(form_id, items, *, mix=None, title=None, purpose=None, custom_forms=None, compile_now=True) -> GeneratedDocument`. `source_markdown` — Relator Markdown с frontmatter `spec_format: relator-spec/v1`, `title`, `purpose`, `doc_kind`, `form` и плейсхолдерами формы; `rendered_markdown` — результат `compile_spec(source_markdown, context=relator_context)`. `relator_context` содержит сырые alias, `_items_meta`, `_digested`, результаты form transforms + пользовательского mix и `_relator_sources: {form_id, items, mix, form_mix}`. При `compile_now=False` `rendered_markdown == source_markdown`; ошибка компиляции не роняет генерацию, а добавляет warning.
- **Встроенные формы:** `ml-training-report` (report; `training` обяз., `baseline`, `eval` опц.), `model-comparison` (report; `baseline`+`candidate` обяз., `extra` опц.), `qa-benchmark-report` (report; `results` обяз., `previous` опц.), `api-data-spec` (spec; `schema` обяз., `examples`, `architecture` опц.), `universal-json-doc` (doc; 1..N любых JSON — динамический шаблон по реальным ключам: скаляры, таблицы, списки, деревья, UML/графики, JSON-блоки и авто `diff_metrics` при общих числовых метриках).
- Трансформы формы — те же декларативные mix-правила; выполняются через `compose_items(form_mix=form.transforms)`, шаблон ссылается на их результаты `[[TABLE.<as>]]`, `[[UML.<as>]]` и т.п. `detect_rules`: `kinds`, `require_keys`, `any_keys`, `min_items`, `max_items`, `aliases`, `prefer_aliases`, `keywords`, `any_items`, `base_score`, `boost`; `inputs_schema`/`inputs`: `[{alias, label, required, accepted_kinds, description}]`.

```python
from relator import generate_document_from_form

doc = generate_document_from_form(
    "ml-training-report",
    [{"alias": "training", "data": training}, {"alias": "baseline", "data": baseline}],
    title="Отчёт обучения Detector",
)
print(doc.rendered_markdown)   # паспорт, таблицы, xychart-beta эпох, Δ-таблица с baseline
```

### Формат проектной формы `*.form.md`

Файл `<spec_dir>/forms/<id>.form.md` — YAML-подобный frontmatter (собственный парсер без PyYAML: вложенные block map/list, flow `{...}`/`[...]`, JSON-значения, кавычки, блочные строки `|`/`>`) и тело — шаблон Relator Markdown:

```markdown
---
id: custom-release
name: "Кастомный релиз"
doc_kind: report
description: "Проверка релиза по метрикам"
inputs_schema:
  - alias: training
    label: "Обучение"
    required: true
    accepted_kinds: [ml_training]
detect_rules:
  kinds: [ml_training]
  require_keys: [metrics]
  min_items: 1
transforms:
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

`[[title]]`/`[[purpose]]` подставляются из аргументов генерации до компиляции и дублируются в frontmatter. Проектная форма с тем же `id` заменяет встроенную.

## CLI `relator form`

```bash
relator form list [--dir specs] [--json]
relator form detect training.json [baseline.json ...] [--json]
relator form generate ml-training-report --item training=training.json --item baseline=baseline.json \
  [--mix mix.json] -o report.md [--compiled] [--write-context] [--json] [--title "..."] [--purpose "..."] [--dir specs]
```

`list` показывает встроенные и проектные формы (`--dir specs` → `specs/forms/*.form.md`). `detect` определяет kind и рекомендованные формы. `generate` без `--compiled` выводит исходный `source_markdown` с плейсхолдерами, с `--compiled` — готовый `rendered_markdown`; `--write-context` кладёт рядом с `-o` файл `<stem>.relator-context.json`. Ошибки: exit `1` и `{"ok": false, "error": "…"}` при `--json`.

## Документация

[docs/GUIDE.md](docs/GUIDE.md) — синтаксис, API, пример шаблон + код.

Остальные сценарии: [prototyping/example/README.md](prototyping/example/README.md).

## CLI

```bash
relator --template template.md --inspect
relator --template template.md --context ctx.json --output report.md

# Универсальные спецификации (relator-spec/v1)
relator spec templates
relator spec init spec.md --template oop --title "Потоки камер"
relator spec build spec.md --context ctx.json -o dist/spec.md
relator spec inspect spec.md

# Рабочая область спецификаций (замена OpenSpec)
relator spec init-repo --agents all
relator spec new auth-refresh --template feature --title "Обновление токенов"
relator spec validate --all
relator spec status
relator spec view auth-refresh --compiled
relator spec archive auth-refresh
relator spec migrate-openspec openspec --out specs --dry-run

# Relator Forms: встроенные и проектные формы (*.form.md)
relator form list --dir specs --json
relator form detect training.json baseline.json --json
relator form generate ml-training-report --item training=training.json --item baseline=baseline.json --compiled -o report.md --write-context
```

## Релиз на PyPI

```bash
python -m build
twine check dist/*
twine upload dist/*
```

Версию меняйте в `pyproject.toml`. Токен PyPI храните только в переменных окружения или в CI, не в репозитории.
