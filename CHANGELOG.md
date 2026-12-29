# Что нового

## 3.2.1 — 29 декабря 2026

- Добавлена тихая проверка актуальности версии навыка (`scripts/update_check.py`,
  0 зависимостей, общий кэш 24ч в `~/.cache/krisco-skills/update-cache.json`,
  таймаут 3с / 5с при `--force`, без телеметрии, офлайн-безопасно и отключается
  через `KRISCO_NO_UPDATE_CHECK=1`).
- В `status.py` добавлена команда `status.py check-update [--force] [--json]` и
  фоновая проверка при `init` и `phase 0`.
- В `SKILL.md` и `phases/0-preflight.md` добавлен режим `/son-of-orchestrator
  update` и правило единичного ненавязчивого показа уведомления без блокировки
  задачи и без запроса обхода sandbox.

## 3.2 — 27 декабря 2026

- В состав репозитория и установщиков (`install.sh`, `install.ps1`) добавлены
  два опциональных навыка-компаньона (адаптация из `google-gemini/demolab`,
  Apache-2.0, **без** `GEMINI_API_KEY`): **`/deep-research`**
  (`skills/deep-research/`) и **`/research-visuals`**
  (`skills/research-visuals/`).
- На Фазе 1.5 (`phases/1.5-research.md`) на Уровне A подключён 5-шаговый
  протокол `deep-research` (ориентация, параллельный сбор, первичные источники
  с точными цитатами и защита от зависания потока) плюс опциональный блок
  `research-visuals` (локальный HTML + inline SVG в 2x PNG или встроенный
  `image-generator`; пропускается в офлайне Уровня C и при text-only запросах).
- В `phases/0-preflight.md` и `SKILL.md` добавлены упоминания опциональных
  `deep-research` и `research-visuals` без изменения контрактов, `status.py` и
  маркеров `PLACEHOLDER: VERIFY_*`.

## 3.1 — 16 декабря 2026

- В состав репозитория и установщиков (`install.sh`, `install.ps1`) включён
  самостоятельный глобальный навык **`/code-review`** (`skills/code-review/`) с
  профильными чеклистами (`Shell/CLI`, `Web/HTML/JS`, `Backend/API/DB`) и
  детерминированным статическим чекером `scripts/precheck.py` (Python 3.9+, 0
  зависимостей: `bash -n`, `shellcheck`, Python AST включая heredoc, UTF-8 BOM
  для `.ps1`, детектор `BASH_SOURCE[0]` под `set -u`, сканер утечек секретов).
- В Фазу 6 (`phases/6-finish.md`) добавлен обязательный **Code & Security Gate**
  (`/code-review`), который работает на **каждом** проекте, включая CLI, ботов и
  бэкенд без UI (раньше дизайн-гейт на проектах без UI пропускался, и код не
  проходил независимый аудит).
- В Фазу 5 (`phases/5-build.md`) добавлен опциональный микро-гейт `precheck.py`
  для критичных security/CLI тикетов до коммита слияния.
- В `SKILL.md` добавлен режим `/son-of-orchestrator review` для внепланового
  инженерного и security-ревью текущего диффа.

## 3.0 — 11 декабря 2026

- Кросс-LLM и кросс-харнес стандарт: Contract Box и Exit Gate во всех фазах,
  универсальная таблица возможностей (`<SCRIPTS>`, `ASK_CHOICE`,
  `SHOW_AND_ASK_TEXT`, `SPAWN_AGENT`), работа в Claude Code, Antigravity, Codex,
  Cursor и Gemini CLI на любых моделях.
- Полная очистка от привязки к флагам усилия одного CLI (`effort`).
- 3-ступенчатый резолв `<SCRIPTS>` с локальным зеркалом `.orchestrator/_scripts/`,
  сверкой `VERSION` и автоматическим `.orchestrator/.gitignore` для sandbox-сред.
- Авто-рендер `dashboard.html` на каждом вызове `status.py`, команды `init` и
  `sync`, переключатель светлой и тёмной темы дашборда.
- Честный учёт активного времени (`pause`, `resume`, `ping`, `--mins`),
  автоотсечка простоя > 30 мин и подсчёт времени по union-интервалам волн.
- Опциональная Фаза 1.5 «Ресерч перед спекой» (5 бинарных триггеров, 3 уровня
  деградации, маркеры `PLACEHOLDER: VERIFY_*` при отсутствии сети).
- 3-уровневый визуальный дизайн-гейт на Фазе 3, опциональная интеграция с
  `/taste-me` (`check-taste.mjs`) и жёсткий запрет модалок поверх визуала.
- Пауза согласования с партнёром или заказчиком (`status.py hold` / `unhold`) и
  стандарт короткого Telegram-питча (до 1 200 знаков, до 5 вопросов `А / Б`).

Полная история версий ведётся в [README, раздел «Версии»](README.md#версии).
