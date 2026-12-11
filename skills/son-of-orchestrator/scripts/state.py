"""Состояние прогона: чтение status.json, валидация, время, итерации, метрики, волны.

Общий модуль для status.py, dashboard.py, waves.py и migrate.py — чтобы рунбук,
дашборд и миграция считали одно и то же одним кодом.

Читает и новую раскладку (.orchestrator/iterations/iN/), и старую, в которой
проект жил до итераций: у тикета или требования нет поля iteration — значит,
первая итерация; отчёт прошлой итерации лежит ключом report_iN прямо в
status.json; файлы тикетов лежат в .orchestrator/tickets/. Устаревшие поля
(effort, effort_floor из v2.x) тихо игнорируются.
"""
from __future__ import annotations

import json
import pathlib
import re
import sys
from datetime import datetime, timedelta

PHASES = [
    "Проверка окружения",
    "Вопросы",
    "Спека",
    "Направление",
    "Задачи",
    "Раздача и сборка",
    "Финиш",
]
TICKET_STATES = ("todo", "doing", "done", "failed")
ALL = "*"  # deps: ["*"] — после всех остальных тикетов этой итерации
NOFILES = "\0нет списка файлов"  # метка «пересечение не проверить»

IDLE_CAP_MIN = 30    # простой > 30 мин считаем сном или выключением ПК
IDLE_GRACE_MIN = 5   # при обрезке сна сессия закрывается на last_ping + 5 мин


def orch(root: pathlib.Path) -> pathlib.Path:
    return root / ".orchestrator"


def load(root: pathlib.Path) -> dict:
    path = orch(root) / "status.json"
    if not path.exists():
        sys.exit(f"Нет {path}. Состояние прогона заводится на Фазе 0.")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        sys.exit(f"{path} повреждён: {exc}")
    return data


def validate(data) -> list[str]:
    """Проверяет целостность status.json. Пустой список — ошибок нет.

    Устаревшие поля вроде effort и effort_floor из v2.x тихо игнорируются.
    """
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["status.json должен быть объектом (dict)"]

    phase = data.get("phase")
    if phase is not None:
        if not isinstance(phase, dict):
            errors.append("phase должен быть объектом")
        else:
            cur = phase.get("current")
            if cur is not None:
                if isinstance(cur, bool) or not isinstance(cur, int) or not (0 <= cur < len(PHASES)):
                    errors.append(f"phase.current={cur!r} вне диапазона 0..{len(PHASES) - 1}")

    tickets = data.get("tickets")
    if not isinstance(tickets, list):
        errors.append("tickets должен быть списком")
    else:
        seen_t: set[str] = set()
        for idx, t in enumerate(tickets):
            if not isinstance(t, dict):
                errors.append(f"tickets[{idx}] должен быть объектом")
                continue
            tid = t.get("id")
            if not isinstance(tid, str) or not tid.strip():
                errors.append(f"tickets[{idx}] без строкового id")
            elif tid in seen_t:
                errors.append(f"дубль id тикета: {tid}")
            else:
                seen_t.add(tid)
            st = t.get("state")
            if st is not None and st not in TICKET_STATES:
                errors.append(f"тикет {tid or idx}: недопустимое состояние {st!r}")

    reqs = data.get("requirements")
    if not isinstance(reqs, list):
        errors.append("requirements должен быть списком")
    else:
        seen_r: set[str] = set()
        for idx, r in enumerate(reqs):
            if not isinstance(r, dict):
                errors.append(f"requirements[{idx}] должен быть объектом")
                continue
            rid = r.get("id")
            if not isinstance(rid, str) or not rid.strip():
                errors.append(f"requirements[{idx}] без строкового id")
            elif rid in seen_r:
                errors.append(f"дубль id требования: {rid}")
            else:
                seen_r.add(rid)

    return errors


def it_of(item: dict) -> int:
    """Итерация тикета или требования. Нет поля — первая: так жили до итераций."""
    v = item.get("iteration")
    try:
        return int(v) if v is not None else 1
    except (TypeError, ValueError):
        return 1


def iterations(data: dict) -> list:
    seen = {it_of(t) for t in data.get("tickets", [])}
    seen |= {it_of(r) for r in data.get("requirements", [])}
    cur = current(data)
    seen.add(cur)
    return sorted(seen)


def current(data: dict) -> int:
    v = data.get("iteration")
    if v is not None:
        try:
            return int(v)
        except (TypeError, ValueError):
            pass
    its = [it_of(t) for t in data.get("tickets", [])] or [1]
    return max(its)


def titles(root: pathlib.Path, data: dict) -> dict:
    """Названия итераций: из status.iterations, иначе из заголовков spec.md.

    Второе — для проектов, которые дописывали итерации в конец спеки разделами
    «# Итерация N — …» до появления этого режима.
    """
    out = {}
    meta = data.get("iterations") or {}
    if isinstance(meta, dict):
        for k, v in meta.items():
            if isinstance(v, dict) and v.get("title"):
                try:
                    out[int(k)] = v["title"]
                except (TypeError, ValueError):
                    pass
    spec = orch(root) / "spec.md"
    if spec.exists():
        for m in re.finditer(r"^# Итерация (\d+)\s*[—-]\s*(.+?)\s*$",
                             spec.read_text(encoding="utf-8"), re.M):
            out.setdefault(int(m.group(1)), re.sub(r"\s*\(\d{2}\.\d{2}\.\d{4}\)$", "", m.group(2)))
    return out


def reports(root: pathlib.Path, data: dict) -> dict:
    """Отчёты по итерациям: текущий — status.report, прошлые — из архива."""
    out = {}
    for k, v in data.items():
        m = re.fullmatch(r"report_i(\d+)", k)
        if m and isinstance(v, dict):
            out[int(m.group(1))] = v
    base = orch(root) / "iterations"
    if base.exists():
        for f in base.glob("i*/report.json"):
            m = re.fullmatch(r"i(\d+)", f.parent.name)
            if m:
                try:
                    out[int(m.group(1))] = json.loads(f.read_text(encoding="utf-8"))
                except json.JSONDecodeError:
                    pass
    if isinstance(data.get("report"), dict):
        out[current(data)] = data["report"]
    return out


def ticket_file(root: pathlib.Path, tid: str) -> pathlib.Path | None:
    base = orch(root)
    hits = sorted(base.glob(f"iterations/i*/tickets/{tid}.md"))
    if hits:
        return hits[0]
    old = base / "tickets" / f"{tid}.md"
    return old if old.exists() else None


# ── время ────────────────────────────────────────────────────────────────────

def _ts(s) -> datetime | None:
    if not s:
        return None
    if isinstance(s, datetime):
        return s
    try:
        return datetime.fromisoformat(str(s))
    except ValueError:
        return None


def _now(now_dt: datetime | str | None = None) -> datetime:
    if now_dt is None:
        return datetime.now().astimezone()
    parsed = _ts(now_dt)
    return parsed if parsed is not None else datetime.now().astimezone()


def _align(a: datetime, b: datetime) -> tuple[datetime, datetime]:
    """Приводит пару меток к одному виду, если одна с поясом, а другая без."""
    if (a.tzinfo is None) != (b.tzinfo is None):
        return a.replace(tzinfo=None), b.replace(tzinfo=None)
    return a, b


def _merge_intervals(intervals: list[tuple[datetime, datetime]]) -> list[tuple[datetime, datetime]]:
    if not intervals:
        return []
    has_aware = any(a.tzinfo is not None or b.tzinfo is not None for a, b in intervals)
    has_naive = any(a.tzinfo is None or b.tzinfo is None for a, b in intervals)
    clean: list[tuple[datetime, datetime]] = []
    for a, b in intervals:
        if has_aware and has_naive:
            a, b = a.replace(tzinfo=None), b.replace(tzinfo=None)
        if b < a:
            b = a
        clean.append((a, b))
    ordered = sorted(clean, key=lambda x: x[0])
    merged = [ordered[0]]
    for st, en in ordered[1:]:
        pst, pen = merged[-1]
        if st <= pen:
            if en > pen:
                merged[-1] = (pst, en)
        else:
            merged.append((st, en))
    return merged


def close_stale_session(sess: dict, now_dt: datetime | str | None = None) -> bool:
    """Если открытая сессия простаивает дольше IDLE_CAP_MIN, обрезает её на last_ping + IDLE_GRACE_MIN."""
    if not isinstance(sess, dict) or sess.get("end") is not None:
        return False
    lp = _ts(sess.get("last_ping")) or _ts(sess.get("start"))
    if lp is None:
        return False
    cur = _now(now_dt)
    lp_a, cur_a = _align(lp, cur)
    if (cur_a - lp_a) > timedelta(minutes=IDLE_CAP_MIN):
        grace = lp + timedelta(minutes=IDLE_GRACE_MIN)
        grace_a, cur_cmp = _align(grace, cur)
        end_dt = cur if cur_cmp < grace_a else grace
        sess["end"] = end_dt.isoformat(timespec="seconds")
        sess["trimmed"] = True
        return True
    return False


def ticket_intervals(t: dict, now_dt: datetime | str | None = None) -> list[tuple[datetime, datetime]]:
    """Активные интервалы тикета (start, end) с защитой открытой сессии от сна ПК."""
    cur = _now(now_dt)
    sessions = t.get("sessions")
    if isinstance(sessions, list) and sessions:
        out: list[tuple[datetime, datetime]] = []
        for s in sessions:
            if not isinstance(s, dict):
                continue
            st = _ts(s.get("start"))
            if st is None:
                continue
            if s.get("end") is not None:
                en = _ts(s.get("end"))
                if en is None:
                    continue
            else:
                lp = _ts(s.get("last_ping")) or st
                cap = lp + timedelta(minutes=IDLE_CAP_MIN)
                cur_a, cap_a = _align(cur, cap)
                en = cur if cur_a <= cap_a else cap
            st, en = _align(st, en)
            if en < st:
                en = st
            out.append((st, en))
        return out

    # Обратная совместимость со старыми status.json v2.x без sessions
    a, b = _ts(t.get("started")), _ts(t.get("finished"))
    if a and b:
        a, b = _align(a, b)
        if b < a:
            b = a
        return [(a, b)]
    return []


def _override_minutes(t: dict) -> int | None:
    ovr = t.get("active_minutes_override")
    if ovr is None or isinstance(ovr, bool):
        return None
    try:
        return max(0, int(round(float(ovr))))
    except (TypeError, ValueError):
        return None


def active_minutes(t: dict, now_dt: datetime | str | None = None) -> int | None:
    """Активные минуты работы над тикетом (с учётом явного переопределения и обрезки сна)."""
    ovr = _override_minutes(t)
    if ovr is not None:
        return ovr
    ivs = ticket_intervals(t, now_dt)
    if not ivs:
        return None
    merged = _merge_intervals(ivs)
    total_sec = sum((en - st).total_seconds() for st, en in merged)
    return max(0, round(total_sec / 60))


def minutes(t: dict, now_dt: datetime | str | None = None) -> int | None:
    """Алиас на active_minutes(t) для обратной совместимости."""
    return active_minutes(t, now_dt)


def union_minutes(tickets: list[dict], now_dt: datetime | str | None = None) -> int:
    """Реальное настенное время разработки по объединению интервалов без двойного счёта волн."""
    cur = _now(now_dt)
    all_ivs: list[tuple[datetime, datetime]] = []
    extra_min = 0
    for t in tickets:
        ovr = _override_minutes(t)
        ivs = ticket_intervals(t, cur)
        if ovr is not None:
            if ivs:
                anchor = min(st for st, _ in ivs)
                all_ivs.append((anchor, anchor + timedelta(minutes=ovr)))
            else:
                extra_min += ovr
        else:
            all_ivs.extend(ivs)
    merged = _merge_intervals(all_ivs)
    total_sec = sum((en - st).total_seconds() for st, en in merged)
    return max(0, round(total_sec / 60) + extra_min)


def agent_minutes(tickets: list[dict], now_dt: datetime | str | None = None) -> int:
    """Суммарное время работы агентов по списку тикетов."""
    cur = _now(now_dt)
    total = 0
    for t in tickets:
        m = active_minutes(t, cur)
        if m is not None:
            total += m
    return total


# ── волны ────────────────────────────────────────────────────────────────────

def _norm(p: str) -> str:
    p = str(p).strip().strip("`")
    while p.startswith("./"):
        p = p[2:]
    return p.rstrip("/")


def overlap(a: list, b: list) -> list:
    """Общие файлы двух тикетов. Каталог пересекается со всем, что внутри него."""
    out = []
    for x in map(_norm, a or []):
        for y in map(_norm, b or []):
            if x == y or y.startswith(x + "/") or x.startswith(y + "/"):
                out.append(x if len(x) >= len(y) else y)
    return sorted(set(out))


def waves(data: dict, it: int | None = None) -> dict:
    """Волны итерации по deps и files.

    Волна тикета — на единицу глубже самой глубокой его зависимости внутри
    итерации. Зависимость на тикет прошлой итерации волну не сдвигает: либо она
    выполнена, либо тикет ждёт её отдельно.

    Ошибка нарезки — два тикета одной волны на одном файле: их запустят
    одновременно, и одно окно молча затрёт другое.
    """
    it = current(data) if it is None else it
    every = {t["id"]: t for t in data.get("tickets", [])}
    mine = [t for t in data.get("tickets", []) if it_of(t) == it]
    ids = {t["id"] for t in mine}
    errors, external = [], []

    deps = {}
    for t in mine:
        raw = list(t.get("deps") or [])
        if ALL in raw:
            raw = [x for x in raw if x != ALL] + [
                o["id"] for o in mine if o["id"] != t["id"] and ALL not in (o.get("deps") or [])]
        inner = []
        for d in dict.fromkeys(raw):
            if d in ids:
                inner.append(d)
            elif d in every:
                external.append((t["id"], d, it_of(every[d]), every[d].get("state")))
            else:
                errors.append(f"{t['id']} зависит от {d}, а такого тикета нет")
        deps[t["id"]] = inner

    level = {}

    def depth(tid, path=()):
        if tid in level:
            return level[tid]
        if tid in path:
            cyc = " → ".join(path[path.index(tid):] + (tid,))
            errors.append(f"цикл в зависимостях: {cyc}")
            return 1
        level[tid] = 1 + max((depth(d, path + (tid,)) for d in deps[tid]), default=0)
        return level[tid]

    for t in mine:
        depth(t["id"])

    order = {t["id"]: i for i, t in enumerate(mine)}
    groups = {}
    for tid, w in level.items():
        groups.setdefault(w, []).append(tid)
    wave_list = [sorted(groups[w], key=order.get) for w in sorted(groups)]

    conflicts = []
    for n, group in enumerate(wave_list, 1):
        for i, a in enumerate(group):
            for b in group[i + 1:]:
                common = overlap(every[a].get("files"), every[b].get("files"))
                if common:
                    conflicts.append({"wave": n, "a": a, "b": b, "files": common})

    # Разные волны, общий файл, и ни один не зависит от другого даже через
    # цепочку. Вместе их не запустят — готовые к старту проверяются на общие
    # файлы, — но кто из них первый, не задано. Если второй опирается на правку
    # первого, это пропущенная зависимость.
    reach = {}

    def above(tid, seen=()):
        if tid in reach:
            return reach[tid]
        acc = set()
        for d in deps[tid]:
            if d not in seen:
                acc |= {d} | above(d, seen + (tid,))
        reach[tid] = acc
        return acc

    unordered = []
    flat = [t["id"] for t in mine]
    for i, a in enumerate(flat):
        for b in flat[i + 1:]:
            if level.get(a) == level.get(b) or a in above(b) or b in above(a):
                continue
            common = overlap(every[a].get("files"), every[b].get("files"))
            if common:
                unordered.append({"a": a, "b": b, "files": common})

    no_files = [t["id"] for t in mine if not t.get("files")]

    # Причина каждой зависимости: общие файлы или «берёт результат».
    why = {}
    for t in mine:
        for d in deps[t["id"]]:
            why[(t["id"], d)] = overlap(t.get("files"), every[d].get("files"))

    return {
        "iteration": it,
        "waves": wave_list,
        "level": level,
        "deps": deps,
        "why": {f"{a}>{b}": f for (a, b), f in why.items()},
        "external": [{"ticket": a, "dep": d, "iteration": i, "state": s} for a, d, i, s in external],
        "conflicts": conflicts,
        "unordered": unordered,
        "errors": errors,
        "no_files": no_files,
        "ready": ready(data, it, deps),
    }


def clash(a: dict, b: dict) -> list:
    """Общие файлы двух тикетов. Нет списка у одного из них — пересечение не
    проверить, и параллельно их вести нельзя: считаем, что делят всё."""
    if not a.get("files") or not b.get("files"):
        return [NOFILES]
    return overlap(a.get("files"), b.get("files"))


def asking(t: dict) -> bool:
    """Тикет ждёт решения человека: вопрос записан командой wait и ещё не снят."""
    return bool((t.get("ask") or {}).get("question")) and t.get("state") in (None, "todo")


def ready(data: dict, it: int, deps: dict | None = None) -> dict:
    """Что можно запустить прямо сейчас и что держит остальное.

    Готов — не начат, все зависимости (и из прошлых итераций) закрыты. Из
    готовых набираются те, что не делят файлы ни друг с другом, ни с тикетами в
    работе: это и есть набор для параллельных окон или фоновых агентов.

    Тикет, который ждёт решения человека, не готов: фоновая раздача, идущая до
    конца итерации, иначе отдала бы его новому агенту раньше ответа.
    """
    every = {t["id"]: t for t in data.get("tickets", [])}
    mine = [t for t in data.get("tickets", []) if it_of(t) == it]
    if deps is None:
        deps = {t["id"]: [d for d in (t.get("deps") or []) if d != ALL] for t in mine}
    doing = [t for t in data.get("tickets", []) if t.get("state") == "doing"]

    def all_deps(t):
        raw = list(t.get("deps") or [])
        extra = [d for d in raw if d != ALL and d not in deps.get(t["id"], [])]
        return list(deps.get(t["id"], [])) + extra

    now_list, held, ask = [], [], []
    for t in mine:
        if t.get("state") not in (None, "todo"):
            continue
        if asking(t):
            ask.append(t["id"])
            continue
        # Зависимость на несуществующий тикет не выполнится никогда: такой
        # тикет не готов, пока нарезку не поправят.
        waiting = [d for d in all_deps(t) if d not in every or every[d].get("state") != "done"]
        if waiting:
            continue
        busy = [(o["id"], clash(t, o)) for o in doing + now_list]
        busy = [(o, f) for o, f in busy if f]
        if busy:
            unknown = busy[0][1] == [NOFILES]
            held.append({"ticket": t["id"], "by": busy[0][0],
                         "files": [] if unknown else busy[0][1], "unknown": unknown})
        else:
            now_list.append(t)
    return {"now": [t["id"] for t in now_list], "held": held,
            "doing": [t["id"] for t in doing], "asking": ask}


# ── метрики ──────────────────────────────────────────────────────────────────

def metrics(data: dict, it: int | None = None) -> dict:
    cur_it = current(data)
    it = cur_it if it is None else it
    now_dt = _now()
    tickets = [t for t in data.get("tickets", []) if it_of(t) == it]
    reqs = [r for r in data.get("requirements", []) if it_of(r) == it]

    by_state = {s: sum(1 for t in tickets if t.get("state") == s) for s in TICKET_STATES}
    total = len(tickets)
    scored = [r for r in reqs if r.get("state") != "out-of-scope"]
    pending = sum(1 for r in scored if r.get("state") == "pending")
    confirmed = sum(1 for r in scored if r.get("state") == "confirmed")
    checks = [c for t in tickets for c in t.get("checks", [])]

    phase = data.get("phase", {}) or {}
    cur = phase.get("current")
    if it < cur_it:
        cur = len(PHASES)  # прошлая итерация пройдена целиком

    per_min = {t["id"]: active_minutes(t, now_dt) for t in tickets}
    done_mins = [per_min[t["id"]] for t in tickets if t.get("state") == "done" and per_min[t["id"]] is not None]
    trimmed = [t["id"] for t in tickets if any(
        isinstance(s, dict) and s.get("trimmed") for s in (t.get("sessions") or [])
    )]

    return {
        "iteration": it,
        "phase_current": cur,
        "phase_sub": phase.get("sub") if it == cur_it else None,
        "phase_name": phase.get("name") if it == cur_it else "Итерация закрыта",
        "phase_names": PHASES,
        "tickets_total": total,
        "tickets_by_state": by_state,
        "completion": round(by_state["done"] / total * 100) if total else 0,
        "req_total": len(reqs),
        "req_scored": len(scored),
        "req_confirmed": confirmed,
        "req_partial": sum(1 for r in scored if r.get("state") == "partial"),
        "req_missing": sum(1 for r in scored if r.get("state") == "missing"),
        "req_pending": pending,
        "req_out": len(reqs) - len(scored),
        # Попадание — только по сверенным требованиям: пока сверки не было,
        # число ничего не значит, и врать им нельзя.
        "hit": round(confirmed / (len(scored) - pending) * 100)
        if (len(scored) - pending) > 0 else None,
        "checks_total": len(checks),
        "checks_pass": sum(1 for c in checks if c.get("state") == "pass"),
        "minutes": per_min,
        "minutes_median": sorted(done_mins)[len(done_mins) // 2] if done_mins else None,
        "wall_minutes": union_minutes(tickets, now_dt),
        "agent_minutes": agent_minutes(tickets, now_dt),
        "trimmed_tickets": trimmed,
        "approval": data.get("approval"),
    }


def snapshot(root: pathlib.Path, data: dict) -> dict:
    """Всё, что нужно странице: метрики, волны и общее время проекта."""
    now_dt = _now()
    names = titles(root, data)
    reps = reports(root, data)
    per = {}
    for it in iterations(data):
        per[str(it)] = {
            "title": names.get(it),
            "metrics": metrics(data, it),
            "waves": waves(data, it),
            "report": reps.get(it),
        }
    all_tickets = data.get("tickets", [])
    return {
        "current": current(data),
        "iterations": per,
        "project_time": {
            "wall_minutes": union_minutes(all_tickets, now_dt),
            "agent_minutes": agent_minutes(all_tickets, now_dt),
        },
        "approval": data.get("approval"),
    }
