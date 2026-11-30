# Локальные инструменты

Запускайте команды из корня репозитория. На Windows с Python Launcher используйте `py -3 -X utf8` вместо `python3`.

| Задача | Команда | Результат |
| --- | --- | --- |
| Проверить формальные дефекты текста | `python3 .agents/skills/schoolsmart-artifact-checker/scripts/preflight.py text examples/email-demo/brief.md` | Список мест для ручной проверки. Для двух текстов есть режим `compare` с путями к эталону и наблюдаемому тексту. |
| Сверить сборку с принятым касанием | `python3 .agents/skills/schoolsmart-process-auditor/scripts/check_release.py examples/email-demo/release-check.json` | Расхождения по версии, времени, адресу и меткам. Код 0 означает совпадение, 1 означает расхождения, 2 означает ошибку входных данных. |
| Посчитать доли отправки по известным парам | `python3 .agents/skills/schoolsmart-getcourse/scripts/mailing_rates.py examples/email-demo/rates.tsv` | Доли по каждой отправке и общая доля по известным числителям и знаменателям. При пустом счётчике виден охват расчёта. |
| Подготовить план изменений отчёта | `python3 .agents/skills/schoolsmart-crm-analyst/scripts/plan_metrics.py examples/email-demo/metrics.json` | Список предлагаемых изменений и контрольные суммы. Пример предлагает изменить B2 с 2 до 3. |

Для локальной расшифровки Архивариус может использовать `.agents/skills/schoolsmart-archivist/scripts/transcribe_zoom.py`. Укажите путь к записи и `--engine-dir` с вашей копией `faster_whisper` в папке `packages/` и подготовленной моделью в `model/`. Скрипт читает локальные файлы и печатает строки JSON с таймкодами. Движок и модель устанавливаются отдельно.

## Контент-анализ ВКонтакте

Укажите ссылку на открытое сообщество, даты и новый локальный каталог. Парсер сохранит посты, доступные счётчики, паспорт покрытия и по запросу комментарии с ответами. Для живого сбора на Mac настройте сервисный ключ через Связку ключей. [Установка и вызов из Codex](../tools/vk-wall/README.md) · [Учебный пример без ключа](../examples/vk-demo/README.md)
