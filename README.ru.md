<div align="center">

# otz-dbd-exporter

Экспорт билдов, тир-листа аддонов и данных о персонажах Dead by Daylight от Otzdarva в чистый Markdown или JSON.

[English](./README.md) | **Русский**

![Version](https://img.shields.io/badge/version-2.1.0-blue)
![License](https://img.shields.io/badge/license-MIT-green)
![Python](https://img.shields.io/badge/python-3.11+-blue)

</div>

Два инструмента с побайтово одинаковым Markdown:

- **Юзерскрипт** (`otz-export.user.js`): панель прямо на всех трёх сайтах.
- **Python CLI** (`otz_export.py`): кэш с условными HTTP-запросами (`ETag` / `Last-Modified`), проверка актуальности и схемы (`check`), универсальный `pack` и массовый экспорт.

## Источники данных

Только публичные `GET`-запросы без авторизации и ключей:

| Источник | Endpoint | Формат |
| --- | --- | --- |
| `builds` | `https://otzdarva-builds.com/data/{builds,profiles,scrape}.json` | Статические JSON (билды, альтернативы, заметки, тексты перков, патч) |
| `addons` | `https://otz-addon-tierlist.pages.dev/` | Статический HTML (`div.killerGroup`, `div.addon-back.<tier>`, `data-comment`) |
| `characters` | `https://otzdarva.com/dbd/character-info/__data.json` | SvelteKit devalue (статы, приоритет открытия, score перков, мнение Otz) |

## Установка

### Юзерскрипт (Tampermonkey / Violentmonkey)

- Установка в один клик:
  `https://raw.githubusercontent.com/IffyChan/otz-dbd-exporter/main/otz-export.user.js`

Открой любой из трёх сайтов: внизу справа появится панель (`Alt+E` сворачивает/разворачивает, `Alt+Shift+C` копирует выбранную запись).

- Фильтр по имени или алиасу (`billy`, `nurse`, `animatronic`, `skull`)
- Режимы **Compact** и **Full + texts**
- Копирование и скачивание в **Markdown** или **JSON**
- Экспорт всего источника одним файлом (`otz-builds-all.md`, `otz-addons-all.md`, `otz-characters-all.md`)
- Справочник перков на `otzdarva-builds.com`

### Python CLI

Только стандартная библиотека (Python 3.11+):

```powershell
# Проверка доступности, актуальности кэша (304) и схемы всех источников
python otz_export.py check
python otz_export.py check --offline --json

# Универсальный пакет по персонажу (работает для киллеров и выживших)
python otz_export.py pack animatronic -o animatronic.md
python otz_export.py pack The Judgment -o judgement.md
python otz_export.py pack dwight
python otz_export.py pack judgement --format json -o judgement.json

# Отдельные источники
python otz_export.py list --source builds
python otz_export.py list --source addons
python otz_export.py list --source characters --side survivors

python otz_export.py build trapper --style full --copy
python otz_export.py addons trapper --tier S,A --style full
python otz_export.py characters "skull merchant" --style full
python otz_export.py perks --query hex -o perks-hex.md
python otz_export.py search "anti-loop"

# Массовый экспорт и бандлы
python otz_export.py bundle --include all -o all.md
python otz_export.py export --out export --what all --json
```

Имена из нескольких слов можно писать без кавычек (`pack skull merchant`). Поиск имени идёт в три шага: точное совпадение -> подстрока -> нечёткое совпадение (`difflib`, порог `0.82`), чтобы сгладить расхождения вроде `The Judgment` vs `Judgement`.

На Windows `otz.cmd` пробрасывает аргументы напрямую в `otz_export.py`.

## Кэш и TLS

- Кэш: папка `.cache/` рядом со скриптом (TTL 6 часов).
- Метаданные `*.meta.json` хранят `ETag`, `Last-Modified`, `sha256` и `fetched_at`. При `--refresh` или `check` неизменённые файлы отвечают HTTP `304 Not Modified` без повторной загрузки.
- В офлайне используется сохранённый кэш с предупреждением.
- Если на Windows возникает `CERTIFICATE_VERIFY_FAILED` (устаревший встроенный `certifi`), установи `truststore`:
  `python -m pip install truststore`

## Примечания по данным

- **Альтернативы в билдах**: бейджи вроде `+2` на сайте показывают длину массива `alts[]`. В экспорте выводятся все альтернативы строкой (`alt: ...`).
- **Perk score** в `character-info` (например, `THWACK! (444)`): внутренний рейтинг сайта (`1-999`, больше значит выше в порядке Otz).

## Проверка

Совпадение вывода Python и JS проверяется 15 parity-тестами и jsdom smoke-тестами интерфейса:

```powershell
ruff check .
npm install
npm test
```

## Лицензия

[MIT](./LICENSE)
