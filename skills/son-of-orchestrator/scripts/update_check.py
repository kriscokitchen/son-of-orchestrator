#!/usr/bin/env python3
"""Тихая проверка актуальности навыка son-of-orchestrator по единому реестру KRISCO.

Zero-dependency (только stdlib Python). Не отправляет телеметрию, не блокирует
работу при офлайне/sandbox, кэширует ответ на 24 часа (общий кэш со всеми
навыками KRISCO).

Использование:
    python3 update_check.py                # проверка с 24ч кэшем
    python3 update_check.py --force        # принудительный запрос без кэша
    python3 update_check.py --json         # машиночитаемый вывод
    python3 update_check.py --quiet        # печатать только если есть обновление

Переменные окружения:
    KRISCO_NO_UPDATE_CHECK=1               полностью отключить проверку
    KRISCO_SKILLS_REGISTRY_URL=<url>       свой URL реестра (вкл. file:// для тестов)
    KRISCO_UPDATE_CACHE_PATH=<path>        свой путь кэша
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
import urllib.error
import urllib.request
from typing import Any

SKILL_NAME = "son-of-orchestrator"
DEFAULT_URLS = (
    "https://raw.githubusercontent.com/kriscokitchen/skills-registry/main/skills.json",
    "https://culture-of-ai.vercel.app/skills.json",
)
CACHE_TTL_OK = 24 * 60 * 60       # 24 часа для успешного ответа
CACHE_TTL_OFFLINE = 60 * 60       # 1 час паузы при офлайне / sandbox
HTTP_TIMEOUT_SEC = 3.0
HTTP_TIMEOUT_FORCE_SEC = 5.0

_SEMVER_RE = re.compile(r"^\s*v?(\d+)\.(\d+)\.(\d+)")


def parse_semver(version: str | None) -> tuple[int, int, int] | None:
    if not version or not isinstance(version, str):
        return None
    m = _SEMVER_RE.match(version)
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def read_local_version(scripts_dir: pathlib.Path) -> str:
    vf = scripts_dir / "VERSION"
    if vf.exists():
        raw = vf.read_text(encoding="utf-8").strip()
        if parse_semver(raw):
            return raw.lstrip("vV")
    return "0.0.0"


def detect_skill_dir(scripts_dir: pathlib.Path, skill_name: str = SKILL_NAME) -> pathlib.Path | None:
    """Находит реальный каталог установленного навыка (учитывая зеркало .orchestrator/_scripts/)."""
    parent = scripts_dir.parent
    if (parent / "SKILL.md").exists():
        return parent
    home = pathlib.Path.home()
    for candidate in (
        home / ".agents" / "skills" / skill_name,
        home / ".claude" / "skills" / skill_name,
        home / ".codex" / "skills" / skill_name,
        home / ".cursor" / "skills" / skill_name,
    ):
        if (candidate / "SKILL.md").exists():
            return candidate
    return None


def _cache_candidates() -> list[pathlib.Path]:
    env_path = os.environ.get("KRISCO_UPDATE_CACHE_PATH")
    if env_path:
        return [pathlib.Path(env_path)]
    return [
        pathlib.Path.home() / ".cache" / "krisco-skills" / "update-cache.json",
        pathlib.Path(tempfile.gettempdir()) / "krisco-skills-update-cache.json",
    ]


def _read_cache() -> dict[str, Any] | None:
    for p in _cache_candidates():
        try:
            if p.exists():
                data = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
        except Exception:
            continue
    return None


def _write_cache(payload: dict[str, Any]) -> None:
    raw = json.dumps(payload, ensure_ascii=False, indent=2)
    for p in _cache_candidates():
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
            tmp.write_text(raw, encoding="utf-8")
            os.replace(tmp, p)
            return
        except Exception:
            continue


def _registry_urls() -> tuple[str, ...]:
    override = os.environ.get("KRISCO_SKILLS_REGISTRY_URL", "").strip()
    if override:
        return (override,)
    return DEFAULT_URLS


def _fetch_registry(*, timeout: float = HTTP_TIMEOUT_SEC) -> tuple[dict[str, Any] | None, str | None]:
    for url in _registry_urls():
        try:
            if url.startswith("file://"):
                file_path = pathlib.Path(urllib.request.url2pathname(url[7:]))
                data = json.loads(file_path.read_text(encoding="utf-8"))
            elif not url.startswith(("http://", "https://")) and pathlib.Path(url).exists():
                data = json.loads(pathlib.Path(url).read_text(encoding="utf-8"))
            else:
                req = urllib.request.Request(
                    url,
                    headers={
                        "User-Agent": f"krisco-skill/{SKILL_NAME}",
                        "Accept": "application/json",
                    },
                )
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    if getattr(resp, "status", 200) != 200:
                        continue
                    data = json.loads(resp.read().decode("utf-8"))
            if isinstance(data, dict) and isinstance(data.get("skills"), dict):
                return data, url
        except Exception:
            continue
    return None, None


def _build_action(entry: dict[str, Any], skill_dir: pathlib.Path | None, hub_url: str | None) -> dict[str, Any]:
    has_git = bool(skill_dir and (skill_dir / ".git").exists())
    access = str(entry.get("access") or "club")
    is_win = os.name == "nt"
    raw_cmd = entry.get("update_cmd_win") if (is_win and entry.get("update_cmd_win")) else entry.get("update_cmd")
    url = entry.get("url") or hub_url or "https://t.me/kriscochefe"

    if raw_cmd:
        raw_str = str(raw_cmd)
        needs_git = "{skill_dir}" in raw_str
        if needs_git and has_git:
            cmd = raw_str.replace("{skill_dir}", str(skill_dir))
            kind = "git" if access == "public" else "git_or_club"
            return {"kind": kind, "command": cmd, "url": url, "has_git": True}
        if not needs_git and access == "public":
            return {"kind": "installer", "command": raw_str, "url": url, "has_git": has_git}
    return {"kind": "url", "command": None, "url": url, "has_git": has_git}


def check_update(
    skill_name: str = SKILL_NAME,
    *,
    force: bool = False,
    scripts_dir: pathlib.Path | None = None,
) -> dict[str, Any]:
    sdir = scripts_dir or pathlib.Path(__file__).resolve().parent
    local_ver = read_local_version(sdir)
    skill_dir = detect_skill_dir(sdir, skill_name)

    if os.environ.get("KRISCO_NO_UPDATE_CHECK") == "1" or os.environ.get("DO_NOT_TRACK") == "1":
        return {
            "status": "disabled",
            "skill": skill_name,
            "local_version": local_ver,
            "update_available": False,
        }

    now_ts = time.time()
    registry: dict[str, Any] | None = None
    source: str | None = None
    from_cache = False

    if not force:
        cached = _read_cache()
        if cached:
            checked_at = float(cached.get("checked_at") or 0)
            age = now_ts - checked_at
            if cached.get("ok") and age < CACHE_TTL_OK and isinstance(cached.get("registry"), dict):
                registry = cached["registry"]
                source = cached.get("source")
                from_cache = True
            elif (not cached.get("ok")) and age < CACHE_TTL_OFFLINE:
                return {
                    "status": "offline",
                    "skill": skill_name,
                    "local_version": local_ver,
                    "update_available": False,
                    "from_cache": True,
                }

    if registry is None:
        timeout = HTTP_TIMEOUT_FORCE_SEC if force else HTTP_TIMEOUT_SEC
        registry, source = _fetch_registry(timeout=timeout)
        if registry is None:
            _write_cache({"checked_at": now_ts, "ok": False, "source": None, "registry": None})
            return {
                "status": "offline",
                "skill": skill_name,
                "local_version": local_ver,
                "update_available": False,
                "from_cache": False,
            }
        _write_cache({"checked_at": now_ts, "ok": True, "source": source, "registry": registry})

    skills = registry.get("skills") or {}
    entry = skills.get(skill_name)
    if not isinstance(entry, dict):
        return {
            "status": "not_found",
            "skill": skill_name,
            "local_version": local_ver,
            "update_available": False,
            "from_cache": from_cache,
            "source": source,
        }

    remote_ver = str(entry.get("version") or "").lstrip("vV")
    loc_t = parse_semver(local_ver)
    rem_t = parse_semver(remote_ver)
    available = bool(loc_t and rem_t and rem_t > loc_t)
    highlights = [str(h).strip() for h in (entry.get("highlights") or []) if str(h).strip()][:4]
    action = _build_action(entry, skill_dir, registry.get("hub_url"))

    return {
        "status": "update_available" if available else "up_to_date",
        "skill": skill_name,
        "local_version": local_ver,
        "remote_version": remote_ver,
        "released": entry.get("released"),
        "access": entry.get("access") or "club",
        "breaking": bool(entry.get("breaking")),
        "highlights": highlights,
        "action": action,
        "update_available": available,
        "from_cache": from_cache,
        "source": source,
    }


def format_notice(res: dict[str, Any]) -> str | None:
    if not res.get("update_available"):
        return None
    skill = res["skill"]
    rem = res["remote_version"]
    loc = res["local_version"]
    tag = " [breaking]" if res.get("breaking") else ""
    lines = [f"[update] Доступна новая версия {skill} v{rem}{tag} (установлена {loc}):"]
    for item in res.get("highlights") or []:
        lines.append(f"  - {item}")
    action = res.get("action") or {}
    if action.get("kind") in ("git", "installer") and action.get("command"):
        lines.append(f"  Обновить: {action['command']} (или скажи «обнови скилл»)")
    elif action.get("kind") == "git_or_club" and action.get("command"):
        lines.append(f"  Обновить: {action['command']} | Релиз: {action['url']}")
    elif action.get("url"):
        lines.append(f"  Забрать обновление (Culture Of AI): {action['url']}")
    return "\n".join(lines)


def maybe_notify_update(skill_name: str = SKILL_NAME, *, scripts_dir: pathlib.Path | None = None) -> str | None:
    """Безопасный вызов для встраивания в status.py: никогда не бросает исключений."""
    try:
        res = check_update(skill_name, force=False, scripts_dir=scripts_dir)
        return format_notice(res)
    except Exception:
        return None


def main() -> None:
    ap = argparse.ArgumentParser(description="Проверка обновлений навыка son-of-orchestrator")
    ap.add_argument("--force", action="store_true", help="игнорировать 24ч кэш и запросить реестр")
    ap.add_argument("--json", action="store_true", help="вывести результат в JSON")
    ap.add_argument("--quiet", action="store_true", help="печатать только если есть новая версия")
    args = ap.parse_args()

    res = check_update(SKILL_NAME, force=args.force)

    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return

    notice = format_notice(res)
    if notice:
        print(notice)
        return

    if args.quiet:
        return

    st = res["status"]
    if st == "up_to_date":
        print(f"{SKILL_NAME}: установлена актуальная версия v{res['local_version']}")
    elif st == "disabled":
        print(f"{SKILL_NAME}: проверка обновлений отключена (KRISCO_NO_UPDATE_CHECK=1)")
    elif st == "offline":
        print(f"{SKILL_NAME} v{res['local_version']}: реестр недоступен (офлайн или sandbox)")
    else:
        print(f"{SKILL_NAME} v{res['local_version']}: запись не найдена в реестре")


if __name__ == "__main__":
    main()
