# assistent-core

Самостоятельный Python-пакет `assistant-core` с импортом `assistant_core`. Требуется Python 3.11 или новее. Пакет содержит правила задач, заметок, событий, повторений, категорий и связей. Для работы ядра достаточно Python и Pydantic. Клиенты подключают своё хранилище и отвечают за интерфейс и доступ.

## Установка и разработка

Команды выполняются из корня этого репозитория.

1. `python -m venv .venv` создаёт окружение ядра. Активируйте его с помощью `.\.venv\Scripts\Activate.ps1` в PowerShell или `source .venv/bin/activate` в Linux.
2. `python -m pip install -c constraints-dev.txt -e ".[dev]"` устанавливает пакет в редактируемом режиме и добавляет закреплённые версии зависимостей для тестов.
3. `python -c "import assistant_core; print(assistant_core.__file__)"` показывает фактический источник импорта. При редактируемой установке он находится в `src/assistant_core/`.
4. `python -m pytest` запускает независимые тесты ядра. Тестам не нужны сайт, API-сервер или SQLite.

## Публичный Python API

```python
from datetime import date

from assistant_core import TaskDueFilter, TaskQuery, TaskSort, create_assistant_core

category_ids = {7}
core = create_assistant_core(category_exists=category_ids.__contains__)
task = core.tasks.create("Купить молоко", due_date=date(2026, 12, 23), category_id=7)
today = date(2026, 12, 24)
assert task.is_overdue(today)
overdue = core.tasks.list(TaskQuery(due=TaskDueFilter.OVERDUE, today=today, sort=TaskSort.DUE_ASC))
```

### Задачи

- `Task` и `TaskDTO` содержат необязательные `due_date` (`datetime.date`) и `category_id` (`int`). Их можно передать именованными аргументами в `tasks.create()` или изменить через `tasks.change_due_date(id, date)` и `tasks.change_category(id, category_id)`. Передайте `None`, чтобы снять срок или категорию. Изменения доступны для активных задач.
- `Task.is_overdue(today)` и `TaskDTO.is_overdue(today)` возвращают `True`, если задача активна и её срок раньше переданной даты. Завершение, отмена и повторное открытие сохраняют срок и категорию. Текущую календарную дату определяет клиент.
- `tasks.list(TaskQuery(...))` объединяет переданные фильтры по статусу, приоритету, категории и сроку. `category_ids=None` и `include_uncategorized=False` оставляют все категории. Передайте набор ID для отбора категорий. С `include_uncategorized=True` к этому набору добавляются задачи без категории. Если при этом набор ID опущен, выбираются только задачи без категории.
- `TaskSort` поддерживает `NEWEST` (по умолчанию), `OLDEST`, `PRIORITY` (высокие первыми), `TITLE` (без учёта регистра), `DUE_ASC` и `DUE_DESC`. В обеих сортировках по сроку пустые даты идут последними. При равных приоритетах, названиях или сроках первыми идут более новые задачи. При одинаковой дате создания порядок определяется по ID.

Фильтры срока выбирают активные задачи.

| `TaskDueFilter` | Условие |
|---|---|
| `TODAY` | Срок равен `today` |
| `UPCOMING` | Срок позже `today` |
| `OVERDUE` | Срок раньше `today` |
| `NO_DUE_DATE` | Срок отсутствует |

Для первых трёх фильтров передайте `today` типа `datetime.date`. Без фильтра по сроку можно запрашивать задачи любого статуса.

Фабрика без аргументов использует хранилище в памяти. Свой адаптер подключается через `create_assistant_core(task_repository=repository)`. Интерфейс `TaskRepository` и вызовы `create(title, description, priority)`, `get_all()` и `get_active()` совместимы с `0.2.0`. Старые записи можно загружать без новых полей, а для записи срока и категории постоянное хранилище должно сохранять оба поля.

Клиент передаёт `category_exists(id)` из того же справочника, который проверяет категории событий. Назначение требует существующей категории, а снятие доступно без проверки справочника. При удалении общей категории клиент в одной транзакции очищает её ссылки в задачах, событиях и исключениях событий. При такой очистке состояния задач, сроки и даты их изменения сохраняются.

### События

Для событий передайте аргумент `event_repository`. После этого `core.events.schedule(start, end)` возвращает расписание за включительный диапазон дат, а `core.events.upcoming(UpcomingOptions(now=...))` возвращает готовый список предстоящих событий. В `now` передаётся местное время без смещения часового пояса.

Адаптер реализует `EventScheduleRepository.load_schedule(start, end)` и возвращает один согласованный `EventSchedule` с отдельными событиями, сегментами серий и исключениями. Интерфейс репозитория задач находится в `assistant_core.ports.task_repository`. Клиенты импортируют модели и `EventsApi` из `assistant_core`, а правила для операций записи находятся в `assistant_core.domain.event_changes` и `assistant_core.domain.categories`.

### Заметки

`create_assistant_core()` предоставляет `NotesApi` как `core.notes`. По умолчанию фабрика создаёт отдельный `MemoryNoteRepository` для каждого экземпляра. Постоянное хранилище передаётся параметром `note_repository` и реализует публичный порт `NoteRepository`.

```python
from assistant_core import NoteQuery, NoteSort, create_assistant_core

notes = create_assistant_core(category_exists={7}.__contains__).notes
draft = notes.create()
saved = notes.update(draft.id, title="Планы", body="# Сегодня\n\n- Прочитать главу\n",
                     expected_revision=draft.revision)
assigned = notes.change_category(saved.id, 7, expected_revision=saved.revision)
pinned = notes.set_pinned(assigned.id, True, expected_revision=assigned.revision)
found = notes.list(NoteQuery(text="главу", category_ids={7}, sort=NoteSort.TITLE))
```

- `Note` представляет неизменяемый снимок с UUID, заголовком, Markdown-текстом в `body`, необязательной категорией, признаком закрепления, датами создания и изменения и ревизией. Ревизия начинается с `1`. Пустые заголовок и текст допустимы. Markdown сохраняется как исходная строка, включая пробелы и переводы строк.
- `notes.get(id)` читает заметку. `notes.update(id, expected_revision=..., title=..., body=...)` обновляет переданные поля. `None` сохраняет прежнее значение, пустая строка очищает поле. `notes.delete(id, expected_revision=...)` удаляет одну заметку и возвращает её последний снимок.
- `notes.list(NoteQuery(...))` ищет подстроку без учёта регистра в заголовке и исходном тексте. `category_ids` задаёт набор категорий, `include_uncategorized=True` добавляет заметки без категории. Если набор опущен при `include_uncategorized=True`, выбираются только заметки без категории. По умолчанию все заметки сортируются по дате изменения от новых к старым. Доступны сортировки по дате создания, изменения и названию. Закреплённые заметки всегда идут первыми. Равные ключи упорядочиваются по ID.
- `change_category(id, None, expected_revision=...)` снимает назначение, а `set_pinned(id, False, expected_revision=...)` открепляет заметку. Назначение категории использует тот же `category_exists(id)`, что и задачи. При удалении записи общего справочника клиент вызывает `notes.clear_category(category_id)` в своей транзакции. Метод снимает назначения, обновляет даты изменения и увеличивает ревизии связанных заметок, сохраняя их текст и закрепление.

Клиент передаёт ревизию прочитанного снимка при каждом изменении или удалении отдельной заметки. При сохранении порт атомарно сравнивает ожидаемую ревизию с текущей, записывает новую версию с увеличенной ревизией и возвращает сохранённый снимок. При несовпадении возникает `NoteRevisionConflictError` с полями `note_id`, `expected_revision` и `actual_revision`. При отсутствующей записи возникает `NoteNotFoundError`. Клиент может сохранить локальный черновик, прочитать актуальную заметку и предложить пользователю разрешить конфликт.

### Связи

`ObjectRef(scope_id, kind, object_id)` — неизменяемая ссылка. Идентификаторы области и объекта передаются непустыми строками. Типы `ObjectKind.TASK`, `NOTE`, `EVENT` и `EVENT_SERIES` обозначают задачу, заметку, разовое событие и серию. Клиент выдаёт серии стабильный идентификатор, независимый от ID её сегментов, и сохраняет его при разбиении или правке той же серии. Один и тот же ID в разных областях или у разных типов даёт разные ссылки. В версии 0.5.0 цель `EVENT_SERIES` представляет всю серию.

Допустимы связи задачи с заметкой и задачи или заметки с разовым событием либо серией. `Link(left, right)` приводит концы к каноническому порядку. Повторное добавление пары, включая обратный порядок, даёт ту же связь. Содержимое объектов, даты изменения и ревизии при этом сохраняются.

```python
from assistant_core import (
    MemoryLinkRepository, MemoryObjectResolver, ObjectKind, ObjectRef, create_assistant_core,
)

task = ObjectRef("personal", ObjectKind.TASK, "task-1")
series = ObjectRef("personal", ObjectKind.EVENT_SERIES, "series-1")
repository = MemoryLinkRepository()
resolver = MemoryObjectResolver([task, series])
core = create_assistant_core(link_repository=repository, object_resolver=resolver)

link = core.links.add(task, series)
assert core.links.add(series, task) == link
assert core.links.list_for(series).items == (task,)
assert core.links.remove(task, series)
```

| Публичный интерфейс | Контракт |
|---|---|
| `LinksApi(repository, resolver)` | Самостоятельный API связей. Фабрика подключает его как `core.links`, если заданы оба новых порта. Старые вызовы фабрики сохраняются, `core.links` при этом равен `None` |
| `links.add(left, right)` | Проверяет доступность обеих целей, сохраняет пару и возвращает `Link` |
| `links.remove(left, right)` | Удаляет только связь. Для доступных концов возвращает `True` при удалении и `False` при повторном вызове |
| `links.list_for(ref, *, kind=None, limit=50, cursor=None)` | Возвращает `LinkPage` со ссылками `items` и `next_cursor`. Размер страницы от 1 до 100. `kind` фильтрует тип второго конца |
| `ObjectResolver.visible(refs)` | Пакетно возвращает подмножество существующих и доступных для чтения ссылок в контексте вызывающей стороны |
| `LinkRepository` | Хранит канонические пары в разрешённой коллекции. Вставка атомарна. `list_neighbors()` читает оба направления после заданной границы. `delete_for(ref)` очищает все связи с объектом в этой коллекции |

Недоступный и отсутствующий конец дают одинаковый `LinkTargetNotFoundError`. Некорректная ссылка, недопустимая пара и неверные параметры страницы дают `InvalidLinkOperationError`. Список содержит только доступных соседей в порядке `(scope_id, kind.value, object_id)`. Курсор равен последней видимой ссылке текущей страницы и выдаётся, только если есть ещё видимые результаты. Передавайте его с тем же исходным объектом и фильтром. Между страницами применяется актуальная видимость. Отдельного общего счётчика API не выдаёт.

Клиент выбирает разрешённую коллекцию репозитория и проверяет право изменять её. Например, приватная коллекция пользователя может содержать пару из личной и совместной областей, а репозиторий другого пользователя её не выдаёт. Проверка доступности концов через `ObjectResolver` применяется дополнительно. Клиент определяет транзакционную границу для проверки прав и записи. `MemoryLinkRepository` хранит один граф на экземпляр, а `MemoryObjectResolver` использует переданный набор видимых ссылок.

При удалении объекта клиент вызывает `LinkRepository.delete_for(ref)` в затронутых коллекциях либо обеспечивает эквивалентную каскадную очистку в хранилище. Локальную очистку выполняют в транзакции удаления объекта. Порт позволяет очищать связи после исчезновения цели и предназначен для доверенного кода клиента. Существующие порты задач, заметок и расписания сохраняют свои методы и контракты.

## Версии и сборка

Версия хранится в `pyproject.toml`. Используйте SemVer. Пока пакет в серии `0.x`, PATCH предназначен для совместимых исправлений, MINOR для расширений API. Если несовместимое изменение неизбежно, выделите его отдельным MINOR с инструкцией перехода. После стабилизации API несовместимые изменения требуют MAJOR.

Версия `0.5.0` добавляет связи с задачами, заметками, разовыми событиями и сериями, сохраняя публичный API `0.4.0`. Команда `python -m pip wheel --no-deps --wheel-dir dist .` создаёт wheel в `dist/`. Установите его в чистое окружение и выполните `python -m pip check`, чтобы проверить зависимости. После установки pytest команда `python -I -m pytest -o pythonpath= tests` проверяет установленный пакет без добавления `src/` в путь импорта.
