# assistent-core

Самостоятельный Python-пакет `assistant-core` с импортом `assistant_core`. Требуется Python 3.11 или новее. Пакет содержит правила задач, событий, повторений и категорий. Для работы ядра достаточно Python и Pydantic. Клиенты подключают своё хранилище и отвечают за интерфейс и доступ.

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

## Версии и сборка

Версия хранится в `pyproject.toml`. Используйте SemVer. Пока пакет в серии `0.x`, PATCH предназначен для совместимых исправлений, MINOR для расширений API. Если несовместимое изменение неизбежно, выделите его отдельным MINOR с инструкцией перехода. После стабилизации API несовместимые изменения требуют MAJOR.

Версия `0.3.0` добавляет сроки, категории и выборки задач. Для проверки установки соберите wheel командой `python -m pip wheel --no-deps --wheel-dir dist .` и установите его в чистое окружение. Команда сборки создаёт артефакт в `dist/`.
