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
from assistant_core import UpcomingOptions, create_assistant_core

core = create_assistant_core()
task = core.tasks.create("Купить молоко")
```

Фабрика без аргументов использует хранилище задач в памяти. Свой адаптер задач можно передать как `create_assistant_core(task_repository=repository)`. Для событий передайте аргумент `event_repository`. После этого `core.events.schedule(start, end)` возвращает расписание за включительный диапазон дат, а `core.events.upcoming(UpcomingOptions(now=...))` возвращает готовый список предстоящих событий. В `now` передаётся местное время без смещения часового пояса.

Адаптер реализует `EventScheduleRepository.load_schedule(start, end)` и возвращает один согласованный `EventSchedule` с отдельными событиями, сегментами серий и исключениями. Интерфейс репозитория задач находится в `assistant_core.ports.task_repository`. Клиенты импортируют модели и `EventsApi` из `assistant_core`, а правила для операций записи находятся в `assistant_core.domain.event_changes` и `assistant_core.domain.categories`.

## Версии и сборка

Версия хранится в `pyproject.toml`. Используйте SemVer. Пока пакет в серии `0.x`, PATCH предназначен для совместимых исправлений, MINOR для расширений API. Если несовместимое изменение неизбежно, выделите его отдельным MINOR с инструкцией перехода. После стабилизации API несовместимые изменения требуют MAJOR.

Подготовленная версия `0.2.0` добавляет API событий и переносит общие модели и правила категорий и изменения серий в ядро. После проверки коммита соберите wheel командой `python -m pip wheel --no-deps --wheel-dir dist .`. Она создаёт артефакт пакета в `dist/`. После отдельного разрешения на выпуск поставьте тег `v0.2.0` на этот коммит и опубликуйте wheel вместе с контрольной суммой SHA-256. Клиенты могут закрепить версию wheel и связать её с коммитом через тег.
