#!/usr/bin/env python3
"""Запись в status.json из окна тикета и основного окна — короткой командой, под блокировкой.

Окна тикетов идут параллельно и пишут в один status.json. Чтение, правка,
атомарная запись и перерисовка dashboard.html занимают миллисекунды и идут под
файлом-замком.

    python3 status.py init --project "…" --brief "…" [--title "…"] [--scripts "…"] [--force]
                                               создать .orchestrator/status.json и дашборд
    python3 status.py sync                     проверить status.json и перерисовать дашборд
    python3 status.py show T25                 тикет, его зависимости, проверка проекта
    python3 status.py start T25 [--agent]      в работу, новая сессия времени, номер попытки
    python3 status.py pause T25                пауза тикета (сессия закрыта, state=doing)
    python3 status.py ping T25                 отметить активность (обрезка сна >30 мин)
    python3 status.py resume [T25] [ответ]     снять тикет с паузы или снять hold проекта
    python3 status.py check T25 3 pass         пункт приёмки 3: pass | fail | pending
    python3 status.py done T25 [--commit hash] [--mins N]
                                               закрыть; откажет, если не все пункты pass
    python3 status.py fail T25 "причина"       упал, причина одной строкой
    python3 status.py wait T25 "вопрос" --option "А" --option "Б"
                                               ждёт решения человека, обратно в todo
    python3 status.py answer T25 "ответ"       человек ответил: вопрос снят
    python3 status.py hold --who "…" --what "…" [--file "…"] [--q "…"]
                                               пауза согласования проекта
    python3 status.py unhold [ответ]           снять паузу согласования проекта
    python3 status.py about [T25 …]            блок «что считать готовым, зачем, почему так»
    python3 status.py summary "текст"          описание проекта своими словами
    python3 status.py mode ask|run             фоном: спрашивать после волны | вести до конца
    python3 status.py wave "итог" [--stop]     итог волны; в режиме ask — ждать ответа
    python3 status.py go                       человек ответил на итог волны: можно дальше
    python3 status.py phase 0..6|1.5 [--force] фаза текущей итерации (1.5 — ресерч)
    python3 status.py check-update [--force] [--json]
                                               проверить наличие новой версии навыка

Путь к проекту — текущая папка или --root. Флаг --no-render или переменная
SOFO_NO_RENDER=1 отключают перерисовку dashboard.html.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import sys
import tempfile
import time
from datetime import datetime

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import state  # noqa: E402


def _now_dt() -> datetime:
    return datetime.now().astimezone()


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def now() -> str:
    return _iso(_now_dt())


class Lock:
    """Файл-замок рядом со status.json. Работает одинаково на macOS, Linux и Windows."""

    def __init__(self, path: pathlib.Path):
        self.path = path

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.time() + 15
        while True:
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, str(os.getpid()).encode())
                os.close(fd)
                return self
            except FileExistsError:
                # Окно упало, не сняв замок, — замок старше полуминуты считается брошенным.
                try:
                    if time.time() - self.path.stat().st_mtime > 30:
                        self.path.unlink()
                        continue
                except FileNotFoundError:
                    continue
                if time.time() > deadline:
                    sys.exit(f"status.json занят другим окном дольше 15 с: {self.path}")
                time.sleep(0.1)

    def __exit__(self, *exc):
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass


def write(path: pathlib.Path, data: dict, render: bool = True) -> None:
    data["updated"] = now()
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".status-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, path)  # атомарно: читатель видит или старый файл, или новый
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    if render and os.environ.get("SOFO_NO_RENDER") != "1":
        import dashboard
        dashboard.render_safe(path.parent.parent, data)


def find(data: dict, tid: str) -> dict:
    for t in data.get("tickets", []):
        if t.get("id") == tid:
            return t
    sys.exit(f"Тикета {tid} нет в status.json.")


# ── сессии времени ───────────────────────────────────────────────────────────

def _close_open_sessions(t: dict, now_dt: datetime) -> bool:
    """Закрывает открытые сессии тикета. Возвращает True, если был обрезан простой >30 мин."""
    trimmed = False
    ts = _iso(now_dt)
    for s in t.get("sessions") or []:
        if isinstance(s, dict) and s.get("end") is None:
            if state.close_stale_session(s, now_dt):
                trimmed = True
            else:
                s["last_ping"] = ts
                s["end"] = ts
    return trimmed


def _open_session(t: dict, now_dt: datetime) -> dict:
    """Закрывает старую открытую сессию (если была) и открывает новую с now_dt."""
    _close_open_sessions(t, now_dt)
    ts = _iso(now_dt)
    sess = {"start": ts, "last_ping": ts, "end": None, "trimmed": False}
    t.setdefault("sessions", []).append(sess)
    return sess


def _touch_session(t: dict, now_dt: datetime) -> bool:
    """Обновляет last_ping на открытой сессии; при простое >30 мин обрезает и открывает новую."""
    ts = _iso(now_dt)
    sessions = t.get("sessions")
    if not isinstance(sessions, list) or not sessions:
        if t.get("state") == "doing" and not t.get("paused"):
            st = t.get("started") or ts
            s = {"start": st, "last_ping": st, "end": None, "trimmed": False}
            t["sessions"] = [s]
            if state.close_stale_session(s, now_dt):
                t["sessions"].append({"start": ts, "last_ping": ts, "end": None, "trimmed": False})
                return True
            s["last_ping"] = ts
        return False
    open_sess = next((s for s in reversed(sessions) if isinstance(s, dict) and s.get("end") is None), None)
    if open_sess is None:
        return False
    if state.close_stale_session(open_sess, now_dt):
        sessions.append({"start": ts, "last_ping": ts, "end": None, "trimmed": False})
        return True
    open_sess["last_ping"] = ts
    return False


# ── блок о тикете ────────────────────────────────────────────────────────────

# «Что делать» — прежнее название первой строки (2.1): такие тикеты тоже читаются.
# «Усилие» из старых тикетов v2.x распознаётся как отдельная метка и тихо отбрасывается,
# чтобы не приклеиться хвостом к «Почему так».
ABOUT = (("what", "Что считать готовым"), ("why", "Зачем"), ("how", "Почему так"))
OLD = {"что делать": "what", "усилие": "_ignore"}
LABEL = re.compile(
    r"^\s*(?:[-*]\s+)?\**\s*(Что считать готовым|Что делать|Зачем|Почему так|Усилие)\s*\**\s*:\s*\**\s*(.*)$",
    re.I,
)


def read_about(path: pathlib.Path) -> dict:
    """Блок из начала файла тикета: три строки. Строка может переноситься:
    продолжение идёт до пустой строки, заголовка или следующей метки."""
    keys = {**{label.lower(): key for key, label in ABOUT}, **OLD}
    out, cur = {}, None
    for line in path.read_text(encoding="utf-8").splitlines():
        m = LABEL.match(line)
        if m:
            k = keys[m.group(1).lower()]
            if k == "_ignore":
                cur = None
            elif k not in out:
                cur = k
                out[cur] = m.group(2).strip()
            else:
                cur = None
        elif cur and line.strip() and not line.lstrip().startswith("#"):
            out[cur] += " " + line.strip()
        else:
            cur = None
            if out and line.startswith("## "):
                break  # блок кончился: ниже тело тикета
        if len(out) == 3 and cur is None:
            break
    return {k: v.strip(" *") for k, v in out.items() if v.strip(" *")}


def show(root: pathlib.Path, data: dict, tid: str) -> None:
    t = find(data, tid)
    every = {x["id"]: x for x in data.get("tickets", [])}
    it = state.it_of(t)
    title = state.titles(root, data).get(it)
    print(f"{tid} — {t.get('title', '')}")
    # Блок о тикете — первым: окно сначала понимает, что и зачем делает.
    about = t.get("about") or {}
    for key, label in ABOUT:
        if about.get(key):
            print(f"{label.lower()}: {about[key]}")
    if state.asking(t):
        print(f"ЖДЁТ РЕШЕНИЯ: {t['ask']['question']}")
        for i, o in enumerate(t["ask"].get("options") or [], 1):
            print(f"  {i}. {o}")
    appr = data.get("approval") or {}
    if appr.get("state") == "waiting":
        print(f"ПРОЕКТ НА ПАУЗЕ СОГЛАСОВАНИЯ: ждём {appr.get('who', '?')} — {appr.get('what', '')}")
    print(f"итерация {it}" + (f": {title}" if title else "")
          + (f" (текущая {state.current(data)})" if it != state.current(data) else ""))
    mins = state.active_minutes(t)
    st_line = f"состояние {t.get('state', 'todo')}"
    if t.get("paused"):
        st_line += " (на паузе)"
    st_line += f", попыток {t.get('attempts', 0)}"
    if mins is not None:
        st_line += f", активное время {mins} мин"
    print(st_line)
    f = state.ticket_file(root, tid)
    print(f"файл тикета: {f.relative_to(root) if f else 'не найден'}")
    deps = [d for d in (t.get("deps") or []) if d != state.ALL]
    if state.ALL in (t.get("deps") or []):
        deps += [x["id"] for x in data.get("tickets", [])
                 if state.it_of(x) == it and x["id"] != tid and state.ALL not in (x.get("deps") or [])]
    if deps:
        print("зависит от: " + ", ".join(
            f"{d} {every[d].get('state', '?') if d in every else 'НЕТ ТАКОГО'}" for d in dict.fromkeys(deps)))
    open_deps = [d for d in deps if d not in every or every[d].get("state") != "done"]
    if open_deps:
        print("НЕ ГОТОВ: не закрыты " + ", ".join(open_deps))
    print("файлы:")
    for p in t.get("files") or []:
        print(f"  {p}")
    doing = [x for x in data.get("tickets", []) if x.get("state") == "doing" and x["id"] != tid]
    for x in doing:
        common = state.overlap(t.get("files"), x.get("files"))
        if common:
            print(f"ЗАНЯТО: {x['id']} в работе и правит {', '.join(common)}")
    print("приёмка:")
    for i, c in enumerate(t.get("checks") or [], 1):
        print(f"  {i}. [{c.get('state', 'pending')}] {c.get('text', '')}")
    tools = data.get("tools") or {}
    if tools.get("check"):
        print(f"проверка проекта: {tools['check']}")
    if tools.get("shots"):
        print(f"снимки: {tools['shots']}")
    if tools.get("probe"):
        print(f"проверка поведения: {tools['probe']} <шаги>")


def _do_unhold(data: dict, answer_text: str) -> str:
    appr = data.get("approval")
    if not isinstance(appr, dict):
        appr = {}
        data["approval"] = appr
    appr["state"] = "resolved"
    appr["resolved_at"] = now()
    appr["answer"] = answer_text.strip()
    return "пауза согласования снята" + (f": {appr['answer']}" if appr["answer"] else "")


def _ensure_gitignore(orch_dir: pathlib.Path) -> None:
    gi = orch_dir / ".gitignore"
    existing = gi.read_text(encoding="utf-8").splitlines() if gi.exists() else []
    changed = False
    for entry in ("_scripts/", "*.lock"):
        if entry not in existing:
            existing.append(entry)
            changed = True
    if changed or not gi.exists():
        gi.write_text("\n".join(existing) + "\n", encoding="utf-8")


def main() -> None:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--no-render", action="store_true", default=argparse.SUPPRESS,
                        help="не перерисовывать dashboard.html")

    ap = argparse.ArgumentParser(description="Запись в status.json из окна тикета")
    ap.add_argument("--root", default=".", help="корень проекта")
    ap.add_argument("--no-render", action="store_true", default=False,
                    help="не перерисовывать dashboard.html")
    sub = ap.add_subparsers(dest="cmd", required=True)

    ini = sub.add_parser("init", parents=[common])
    ini.add_argument("--project", required=True, help="название проекта")
    ini.add_argument("--brief", required=True, help="исходный бриф")
    ini.add_argument("--title", help="название первой итерации")
    ini.add_argument("--scripts", help="путь к скриптам навыка")
    ini.add_argument("--force", action="store_true", help="перезаписать существующий status.json")

    sub.add_parser("sync", parents=[common])
    sub.add_parser("show", parents=[common]).add_argument("ticket")

    s = sub.add_parser("start", parents=[common])
    s.add_argument("ticket")
    s.add_argument("--agent", action="store_true", help="тикет запущен фоновым агентом")

    sub.add_parser("pause", parents=[common]).add_argument("ticket")
    sub.add_parser("ping", parents=[common]).add_argument("ticket")
    sub.add_parser("resume", parents=[common]).add_argument("args", nargs="*")

    c = sub.add_parser("check", parents=[common])
    c.add_argument("ticket")
    c.add_argument("n", type=int)
    c.add_argument("result", choices=("pass", "fail", "pending"))

    d = sub.add_parser("done", parents=[common])
    d.add_argument("ticket")
    d.add_argument("--commit")
    d.add_argument("--mins", type=int, help="явное активное время тикета в минутах")

    for name in ("fail", "wait", "answer"):
        p = sub.add_parser(name, parents=[common])
        p.add_argument("ticket")
        p.add_argument("reason")
        if name == "wait":
            p.add_argument("--option", action="append", default=[], help="вариант ответа")

    h = sub.add_parser("hold", parents=[common])
    h.add_argument("--who", required=True, help="от кого ждём согласования")
    h.add_argument("--what", required=True, help="что согласовываем")
    h.add_argument("--file", help="путь к файлу питча или документа")
    h.add_argument("--q", action="append", default=[], help="вопрос к согласованию (до 5 штук)")

    uh = sub.add_parser("unhold", parents=[common])
    uh.add_argument("answer", nargs="*", help="ответ или решение")

    sub.add_parser("about", parents=[common]).add_argument("tickets", nargs="*")
    sub.add_parser("summary", parents=[common]).add_argument("text")
    sub.add_parser("mode", parents=[common]).add_argument("mode", choices=("ask", "run"))

    w = sub.add_parser("wave", parents=[common])
    w.add_argument("text")
    w.add_argument("--stop", action="store_true", help="остановиться и ждать ответа и в режиме run")

    sub.add_parser("go", parents=[common])

    ph = sub.add_parser("phase", parents=[common])
    ph.add_argument("n", help="номер фазы: 0..6 или 1.5 (ресерч)")
    ph.add_argument("--force", action="store_true", help="переключить фазу, даже если проект на hold")

    cu = sub.add_parser("check-update")
    cu.add_argument("--force", action="store_true", help="игнорировать 24ч кэш и проверить сейчас")
    cu.add_argument("--json", action="store_true", help="вывести результат в JSON")

    args = ap.parse_args()

    if args.cmd == "check-update":
        import update_check
        res = update_check.check_update(force=args.force)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return
        notice = update_check.format_notice(res)
        if notice:
            print(notice)
        elif res["status"] == "up_to_date":
            print(f"{res['skill']}: установлена актуальная версия v{res['local_version']}")
        elif res["status"] == "disabled":
            print(f"{res['skill']}: проверка обновлений отключена (KRISCO_NO_UPDATE_CHECK=1)")
        else:
            print(f"{res['skill']} v{res['local_version']}: реестр недоступен (офлайн или sandbox)")
        return

    root = pathlib.Path(args.root).resolve()
    orch_dir = state.orch(root)
    path = orch_dir / "status.json"
    do_render = not bool(getattr(args, "no_render", False))

    if args.cmd == "show":
        show(root, state.load(root), args.ticket)
        return

    if args.cmd == "init":
        orch_dir.mkdir(parents=True, exist_ok=True)
        with Lock(path.with_suffix(".lock")):
            if path.exists() and not args.force:
                sys.exit(f"{path} уже существует. Для перезаписи укажи --force.")
            (orch_dir / "iterations" / "i1").mkdir(parents=True, exist_ok=True)
            _ensure_gitignore(orch_dir)
            ts = now()
            data: dict = {
                "project": args.project.strip(),
                "brief": args.brief.strip(),
                "iteration": 1,
                "iterations": {"1": {"title": args.title.strip()}} if args.title else {},
                "phase": {"current": 0, "name": state.PHASES[0], "started": ts},
                "tickets": [],
                "requirements": [],
                "tools": {},
                "created": ts,
                "updated": ts,
            }
            if args.scripts:
                data["scripts"] = args.scripts.strip()
            write(path, data, render=do_render)
            print(f"инициализирован прогон: {data['project']} ({path})")
        try:
            import update_check
            notice = update_check.maybe_notify_update()
            if notice:
                print(notice)
        except Exception:
            pass
        return

    with Lock(path.with_suffix(".lock")):
        data = state.load(root)  # читаем под замком: всё, что успели записать другие окна

        if args.cmd == "sync":
            errs = state.validate(data)
            if errs:
                for err in errs:
                    print(f"ОШИБКА: {err}", file=sys.stderr)
                sys.exit(1)
            if do_render and os.environ.get("SOFO_NO_RENDER") != "1":
                import dashboard
                dashboard.render_safe(root, data)
            print("status.json валиден, dashboard.html обновлён")
            return

        if args.cmd == "phase":
            appr = data.get("approval") or {}
            if appr.get("state") == "waiting" and not args.force:
                who = appr.get("who") or "участника"
                what = appr.get("what") or "согласования"
                sys.exit(
                    f"Проект на паузе согласования: ждём {who} ({what}). "
                    f"Сними паузу командой status.py unhold \"ответ\" (или status.py resume \"ответ\"), "
                    f"либо принудительно: status.py phase {args.n} --force."
                )
            val = str(args.n).strip()
            if val == "1.5":
                data["phase"] = {
                    "current": 1,
                    "sub": "research",
                    "name": "Ресерч перед спекой",
                    "started": now(),
                }
                write(path, data, render=do_render)
                print("фаза 1.5: Ресерч перед спекой")
                return
            try:
                num = int(val)
            except ValueError:
                sys.exit(f"Неизвестная фаза {val!r}: допустимы 0–{len(state.PHASES) - 1} или 1.5.")
            if not 0 <= num < len(state.PHASES):
                sys.exit(f"Фазы {num} нет: 0–{len(state.PHASES) - 1} или 1.5.")
            data["phase"] = {"current": num, "name": state.PHASES[num], "started": now()}
            write(path, data, render=do_render)
            print(f"фаза {num}: {state.PHASES[num]}")
            if num == 0:
                try:
                    import update_check
                    notice = update_check.maybe_notify_update()
                    if notice:
                        print(notice)
                except Exception:
                    pass
            return

        if args.cmd == "hold":
            qs = [q.strip() for q in (args.q or []) if q.strip()]
            if len(qs) > 5:
                sys.exit("Вопросов в hold не больше 5.")
            data["approval"] = {
                "state": "waiting",
                "who": args.who.strip(),
                "what": args.what.strip(),
                "file": args.file.strip() if args.file else None,
                "questions": qs,
                "since": now(),
            }
            write(path, data, render=do_render)
            print(f"пауза согласования: ждём {data['approval']['who']} — {data['approval']['what']}")
            return

        if args.cmd == "unhold":
            msg = _do_unhold(data, " ".join(args.answer or []))
            write(path, data, render=do_render)
            print(msg)
            return

        if args.cmd == "resume":
            tokens = list(args.args or [])
            ticket_ids = {t.get("id") for t in data.get("tickets", []) if isinstance(t, dict)}
            if tokens and tokens[0] in ticket_ids:
                t = find(data, tokens[0])
                now_dt = _now_dt()
                t["paused"] = False
                if t.get("state") != "done":
                    t["state"] = "doing"
                _open_session(t, now_dt)
                write(path, data, render=do_render)
                print(f"{t['id']} продолжен")
            else:
                msg = _do_unhold(data, " ".join(tokens))
                write(path, data, render=do_render)
                print(msg)
            return

        if args.cmd == "summary":
            data["summary"] = args.text.strip()
            write(path, data, render=do_render)
            print("описание проекта записано")
            return

        if args.cmd in ("mode", "wave", "go"):
            bg = data.setdefault("background", {})
            if args.cmd == "mode":
                bg["mode"] = args.mode
                msg = "фоном: " + ("спрашивать после каждой волны" if args.mode == "ask"
                                   else "вести до конца итерации")
            elif args.cmd == "wave":
                bg["last"] = {"iteration": state.current(data), "at": now(), "text": args.text.strip()}
                # Флаг в файле, а не в памяти окна: контекст основного окна
                # сжимается, а вопрос после волны должен пережить сжатие.
                # После последней волны ждать нечего: флаг держал бы «ждём ответа»
                # над закрытой итерацией.
                cur = state.current(data)
                left = any(t.get("state") != "done" for t in data.get("tickets", [])
                           if state.it_of(t) == cur)
                bg["waiting"] = left and (args.stop or bg.get("mode", "ask") != "run")
                msg = "итог волны записан" + (", ждём ответа человека" if bg["waiting"] else "")
            else:
                bg["waiting"] = False
                msg = "можно запускать следующую волну"
            write(path, data, render=do_render)
            print(msg)
            return

        if args.cmd == "about":
            cur = state.current(data)
            ids = args.tickets or [t["id"] for t in data.get("tickets", []) if state.it_of(t) == cur]
            missing = []
            for tid in ids:
                t = find(data, tid)
                f = state.ticket_file(root, tid)
                about = read_about(f) if f else {}
                if about:
                    t["about"] = about
                if len(about) < 3:
                    missing.append(tid + ("" if f else " (нет файла)"))
            write(path, data, render=do_render)
            print(f"блок о тикете записан: {len(ids) - len(missing)} из {len(ids)}")
            if missing:
                print("без полного блока «Что считать готовым / Зачем / Почему так»: " + ", ".join(missing))
            return

        t = find(data, args.ticket)
        now_dt = _now_dt()
        if args.cmd in ("start", "done", "fail"):
            t.pop("ask", None)  # вопрос снят: тикет пошёл дальше

        if args.cmd == "start":
            ts = _iso(now_dt)
            t["state"] = "doing"
            t["started"] = ts
            t.pop("finished", None)
            t["paused"] = False
            _open_session(t, now_dt)
            t["attempts"] = int(t.get("attempts") or 0) + 1
            msg = f"{t['id']} в работе, попытка {t['attempts']}"
        elif args.cmd == "pause":
            trimmed = _close_open_sessions(t, now_dt)
            t["paused"] = True
            msg = f"{t['id']} на паузе" + (" (простой обрезан)" if trimmed else "")
        elif args.cmd == "ping":
            if t.get("paused"):
                msg = f"{t['id']} на паузе — сначала resume {t['id']}"
            else:
                trimmed = _touch_session(t, now_dt)
                msg = f"{t['id']}: ping записан" + (" (простой обрезан, новая сессия)" if trimmed else "")
        elif args.cmd == "check":
            checks = t.get("checks") or []
            if not 1 <= args.n <= len(checks):
                sys.exit(f"У {t['id']} пунктов приёмки {len(checks)}, пункта {args.n} нет.")
            checks[args.n - 1]["state"] = args.result
            trimmed = _touch_session(t, now_dt)
            msg = f"{t['id']} пункт {args.n}: {args.result}" + (" (простой обрезан, новая сессия)" if trimmed else "")
        elif args.cmd == "done":
            left = [i for i, ch in enumerate(t.get("checks") or [], 1) if ch.get("state") != "pass"]
            if left:
                # Закрытый тикет с непройденным пунктом — это «готово» о том, что не проверяли.
                sys.exit(f"{t['id']} не закрыт: пункты {', '.join(map(str, left))} не pass.")
            if args.mins is not None and args.mins < 0:
                sys.exit("--mins не может быть отрицательным.")
            trimmed = _close_open_sessions(t, now_dt)
            t["state"] = "done"
            t["finished"] = _iso(now_dt)
            t["paused"] = False
            if args.commit:
                t["commit"] = args.commit
            if args.mins is not None:
                t["active_minutes_override"] = args.mins
            msg = f"{t['id']} готов" + (" (простой обрезан)" if trimmed else "")
        elif args.cmd == "fail":
            trimmed = _close_open_sessions(t, now_dt)
            t["state"] = "failed"
            t["finished"] = _iso(now_dt)
            t["paused"] = False
            t["note"] = args.reason
            msg = f"{t['id']} упал: {args.reason}" + (" (простой обрезан)" if trimmed else "")
        elif args.cmd == "answer":
            t.pop("ask", None)
            t["note"] = "решение: " + args.reason
            msg = f"{t['id']}: ответ записан, тикет снова можно запускать"
        else:  # wait
            _close_open_sessions(t, now_dt)
            t["state"] = "todo"
            t["paused"] = False
            t.pop("started", None)
            t["note"] = "ждёт решения: " + args.reason
            # Вопрос с вариантами — для дашборда и для окна, которое спросит человека.
            t["ask"] = {"question": args.reason, "options": args.option, "at": _iso(now_dt)}
            msg = f"{t['id']} ждёт решения человека"

        write(path, data, render=do_render)
        print(msg)


if __name__ == "__main__":
    main()
