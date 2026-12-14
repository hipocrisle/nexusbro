# Session recovery verification

`cargo test --manifest-path tests/session_recovery_harness/Cargo.toml`

This small harness imports the real session, route intent and window recovery storage modules. It does not build CEF/Tauri. Unrelated command-payload `password_cef::Secret` and private-ID predicate have minimal stubs.

Checks actual filesystem writes, validated previous-snapshot fallback after truncation, refusal to promote uncommitted temporary files, failed-publication cleanup, ordinary route intent/lazy restore, privacy sanitization of both primary and backup, independent window sessions and explicit-close empty snapshots.

This is not native application acceptance. The final build must test abrupt process termination and real window/tab/route restoration on Windows and Linux. Additional-window storage is inactive until the parent integrates `mod window_recovery;` and the lifecycle hooks. The store itself never starts an engine.

Integration contract:

- `window_recovery::save(root, Vec<WindowSession>)` saves the complete current set. Capture active `Okno.sessiya` and `Okno.others` as `SuperSession`s. Exclude private windows AND definitions marked private (legacy IDs need not have a private prefix).
- Serialize saves from a consistent current window-map snapshot; keep pending restore entries until their shell/CEF views have attached. Explicit close removes that window from the saved collection. App-wide exit must retain open windows.
- `window_recovery::load(root)` returns sanitized, lazy sessions with no native handles/runtime route ACKs. Validate every referenced Super against current definitions before using it.
- Seed the new ordinary window's session and cached views before creating its WebView, so its initial `okno_gotovo` cannot replace restored tabs with a fresh blank session. A fresh runtime label may differ from the persisted key.
- Restore only after vault unlock. Preserve independent window sessions and effective route choices; do not call ordinary Super creation or copy cookies/auth between profiles.

## Обслуживание вкладок CEF

`cargo test --manifest-path tests/session_recovery_harness/Cargo.toml tab_rows_tests -- --nocapture`

Тесты вызывают рабочий код сессии и обслуживания строк. Вместо объектов браузера используются числовые идентификаторы. Проверяются отказ открытия с повторным использованием ID, фоновое открытие с ожиданием маршрута, завершение прохода, сон и пробуждение строки.

`saved_pages_before_after` воспроизводит два участка алгоритма v0.2.42 на 1000 строках, из которых 24 имеют активный объект браузера. За 100 проходов, включая первый, тест считает обращения к таблице браузеров при синхронизации строк. Для одного открытия он отдельно считает суммарный размер существующих URL, заголовков и условных иконок по 1024 байта, для которых заново выделена память. Метрики описывают только эти операции. Потребление RAM и нагрузку CPU всего дерева процессов нужно измерять в нативном тесте.

## Сон супервкладки до первой загрузки

`cargo test --manifest-path tests/session_recovery_harness/Cargo.toml deferred_super_tests`

После выбора восстановленной супервкладки все страницы могут оставаться отложенными. До исправления пустая таблица браузеров исключала сон даже после истечения обычного срока бездействия. Теперь для этого случая движок дважды проверяет, что ещё не запрашивал контекст профиля. При подготовке и завершении сна действуют обычные подтверждения родительского процесса. Отдельная зашифрованная метка позволяет при пробуждении восстановить строки без открытия хранилища cookies. Тесты различают эту метку и настоящий пустой набор cookies, проверяют ключ и отклоняют неподходящие строки.

В группе `routes-sleep` тест `tests/gui/super_hibernation_native.py` использует ускоренный таймер изолированной среды CI. Он выбирает восстановленную супервкладку, оставляет её без загруженных страниц, переключается на соседнюю и проверяет штатное завершение дерева процессов. После пробуждения тест проверяет, что первый запрос к сайту происходит только после клика по кнопке загрузки. Строка лога `NEXUSBRO_UNOPENED_TREE` и поле `unopened_tree` в `results.json` содержат число процессов и приватную память только этого движка до и после сна. Для Windows используется Private Commit, для Linux — USS. Сравнение не измеряет суммарную память приложения.
