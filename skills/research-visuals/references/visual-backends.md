# Локальные и встроенные движки визуализации (без `GEMINI_API_KEY`)

Заменяет оригинальный `scripts/nb3.py` и `curl`-вызовы к Gemini Interactions API
из `google-gemini/demolab`. **Никакого `GEMINI_API_KEY`, `@google/genai` или
платных CLI здесь не требуется.**

---

## Порядок выбора движка

Используй первый доступный вариант для конкретной задачи:

1. **HTML + inline SVG → 2x PNG** (главный детерминированный движок — **100%
   локально, без API-ключей**). Обязателен для графиков, юнит-экономики,
   сравнений чисел, таймлайнов, архитектурных схем и блок-схем.
2. **Встроенный субагент `image-generator`** (Antigravity Nano Banana, без
   ручного `GEMINI_API_KEY`). Используй для cutaway-иллюстраций, научных и
   редакционных метафор, карт, физических сцен и референс-эскизов композиции.
   - **Честное ограничение:** в отличие от прямого API v1beta с
     `"background": "transparent"`, встроенный `image-generator` может вернуть
     непрозрачный PNG/JPG. В таком случае проси **чистый плоский фон `#FFFFFF`**
     (совпадающий с фоном отчёта) либо, если нужен реальный альфа-канал под
     выносные HTML-подписи, прогоняй локальную постобработку/обрезку в `sharp`
     или ставь HTML-выноски на белых полях вокруг объекта.
3. **Запасной путь — `code` (HTML/SVG)**. Если в текущем харнесе (например,
   CLI без image-генератора) `image-generator` недоступен — рисуй все визуалы
   в чистом HTML/SVG и честно укажи в отчёте, что растровый движок пропущен.

---

## Рендер HTML/SVG в 2x PNG на macOS / Linux

### Вариант 1: установленный Google Chrome (macOS, без `node_modules`)

На macOS в этой среде бинарник установлен по пути
`/Applications/Google Chrome.app/Contents/MacOS/Google Chrome`:

```bash
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
  --headless=new \
  --disable-gpu \
  --no-sandbox \
  --force-device-scale-factor=2 \
  --window-size=960,640 \
  --hide-scrollbars \
  --screenshot="/abs/path/visuals/01_<slug>.png" \
  "file:///abs/path/visuals/01_<slug>.html"
```

### Вариант 2: Linux (`google-chrome` / `chromium` в `PATH`)

```bash
google-chrome \
  --headless=new \
  --disable-gpu \
  --no-sandbox \
  --force-device-scale-factor=2 \
  --window-size=960,640 \
  --hide-scrollbars \
  --screenshot="/abs/path/visuals/01_<slug>.png" \
  "file:///abs/path/visuals/01_<slug>.html"
```

### Вариант 3: Playwright (если уже установлен в проекте или в `~/.agents/skills/taste-me/scripts/parallax/`)

```js
import { chromium } from 'playwright';

const browser = await chromium.launch({ headless: true });
const page = await browser.newPage({
  viewport: { width: 960, height: 640 },
  deviceScaleFactor: 2,
});
await page.goto('file:///abs/path/visuals/01_<slug>.html', { waitUntil: 'load' });
await page.evaluate(() => document.fonts.ready);
await page.screenshot({ path: '/abs/path/visuals/01_<slug>.png' });
await browser.close();
```

---

## Минимальный каркас HTML-визуала (`960×640`, без внешних URL)

```html
<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8" />
  <style>
    * { box-sizing: border-box; margin: 0; padding: 0; }
    html, body {
      width: 960px;
      height: 640px;
      background: #FFFFFF;
      color: #111111;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "IBM Plex Sans", sans-serif;
      font-variant-numeric: tabular-nums;
      -webkit-font-smoothing: antialiased;
    }
    .canvas {
      width: 100%;
      height: 100%;
      padding: 44px 52px;
      display: flex;
      flex-direction: column;
      gap: 24px;
    }
    h1 {
      font-size: 24px;
      font-weight: 600;
      letter-spacing: -0.02em;
      line-height: 1.2;
      color: #111111;
    }
    svg { width: 100%; height: auto; flex: 1; display: block; }
  </style>
</head>
<body>
  <div class="canvas">
    <h1>Короткий заголовок-вывод в sentence case</h1>
    <svg viewBox="0 0 856 500" role="img" aria-label="Описание диаграммы">
      <!-- Чистый inline SVG без фильтров-теней, рамок и карточек -->
    </svg>
  </div>
</body>
</html>
```

## Полезные правила для кириллицы и точности

- Запрещены внешние `<link href="https://fonts.googleapis.com/...">` внутри
  визуала (в headless render с таймаутом или в офлайне шрифт сорвётся и сдвинет
  подписи). Используй системный sans-serif с гарантированной кириллицей либо
  локальный `@font-face` (`file://...woff2`).
- Для линий, пересекающихся с подписями, рисуй под текстом подложку цвета фона
  (`paint-order: stroke; stroke: #FFFFFF; stroke-width: 5px;`), чтобы штрих не
  резал буквы.
- Проверяй ширину текстовых подписей на готовом 2x PNG глазами: русские слова в
  среднем на **15–25% длиннее** английских — оставляй запас по `viewBox`.
- При сборке `report.html` встраивай PNG как `data:image/png;base64,...`, чтобы
  файл открывался автономно без поломанных ссылок.
