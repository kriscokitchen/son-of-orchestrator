#!/bin/sh
# Установка навыка Son of Orchestrator.
#
#   curl -fsSL https://raw.githubusercontent.com/kriscokitchen/son-of-orchestrator/main/install.sh | sh
#
# По умолчанию ставит для всех проектов, в ~/.claude/skills/.
#   --project      только в текущий проект, в ./.claude/skills/
#   --dir ПУТЬ     в произвольный каталог навыков (для агентов, чей каталог
#                  отличается от .claude/skills)
# Переменная REF выбирает ветку или тег (по умолчанию main).

set -eu

REPO="kriscokitchen/son-of-orchestrator"
NAME="son-of-orchestrator"
REF="${REF:-main}"
SCOPE="user"
DIR=""

while [ $# -gt 0 ]; do
  case "$1" in
    --project) SCOPE="project" ;;
    --user) SCOPE="user" ;;
    --dir)
      shift
      [ $# -gt 0 ] || { echo "--dir требует путь. Смотри --help." >&2; exit 2; }
      DIR="$1" ;;
    --dir=*) DIR="${1#--dir=}" ;;
    -h|--help)
      echo "Установка навыка $NAME"
      echo
      echo "  sh install.sh                 в ~/.claude/skills (для всех проектов)"
      echo "  sh install.sh --project       в ./.claude/skills (только этот проект)"
      echo "  sh install.sh --dir ПУТЬ      в произвольный каталог навыков"
      echo "  REF=ветка sh install.sh       поставить из другой ветки"
      echo
      echo "Каталог навыков зависит от агента. Для Claude Code это"
      echo ".claude/skills — он и берётся по умолчанию. Если твой агент"
      echo "читает навыки из другого места, укажи его через --dir."
      exit 0 ;;
    *) echo "Неизвестный аргумент: $1. Смотри --help." >&2; exit 2 ;;
  esac
  shift
done

if [ -n "$DIR" ]; then
  SKILLS="$DIR"
elif [ "$SCOPE" = "project" ]; then
  SKILLS="$PWD/.claude/skills"
else
  SKILLS="$HOME/.claude/skills"
fi
DEST="$SKILLS/$NAME"

command -v curl >/dev/null 2>&1 || { echo "Нужен curl, его нет в системе." >&2; exit 1; }
command -v tar  >/dev/null 2>&1 || { echo "Нужен tar, его нет в системе." >&2; exit 1; }

TMP=$(mktemp -d 2>/dev/null || mktemp -d -t "$NAME")
trap 'rm -rf "$TMP"' EXIT INT TERM

echo "Качаю $REPO ($REF)…"
if ! curl -fsSL "https://codeload.github.com/$REPO/tar.gz/refs/heads/$REF" \
     | tar -xz -C "$TMP" 2>/dev/null; then
  # ref может быть тегом, а не веткой
  curl -fsSL "https://codeload.github.com/$REPO/tar.gz/refs/tags/$REF" \
    | tar -xz -C "$TMP" || { echo "Не удалось скачать $REPO ($REF)." >&2; exit 1; }
fi

SRC=$(find "$TMP" -maxdepth 3 -type d -path "*/skills/$NAME" | head -1)
[ -n "$SRC" ] && [ -f "$SRC/SKILL.md" ] || {
  echo "В скачанном архиве нет skills/$NAME/SKILL.md — установка отменена." >&2
  exit 1
}

# Прежнюю копию не затираем молча, но и в папке навыков не оставляем: агент
# читает каждую папку с SKILL.md как навык, и отодвинутая копия со старым
# описанием срабатывала бы вместо новой. Копии уходят в skill-backups/ рядом с
# папкой навыков.
BACKUPS="$(dirname "$SKILLS")/skill-backups"

# Свободное имя: две установки в одну секунду дали бы одно и то же, и mv вложил
# бы копию внутрь прежней, вместо того чтобы положить рядом.
free() {
  P="$1"; N=2
  while [ -e "$P" ]; do P="$1-$N"; N=$((N + 1)); done
  echo "$P"
}

install_one() {
  SNAME="$1"
  SSRC=$(find "$TMP" -maxdepth 3 -type d -path "*/skills/$SNAME" | head -1)
  [ -n "$SSRC" ] && [ -f "$SSRC/SKILL.md" ] || return 0
  SDEST="$SKILLS/$SNAME"

  for OLD in "$SKILLS/$SNAME".backup-*; do
    [ -d "$OLD" ] || continue
    mkdir -p "$BACKUPS"
    TO=$(free "$BACKUPS/$(basename "$OLD")")
    mv "$OLD" "$TO"
    echo "Старая копия убрана из папки навыков: $TO"
  done

  if [ -e "$SDEST" ]; then
    mkdir -p "$BACKUPS"
    BACKUP=$(free "$BACKUPS/$SNAME.backup-$(date +%Y%m%d-%H%M%S)")
    mv "$SDEST" "$BACKUP"
    echo "Прежняя версия отодвинута: $BACKUP"
  fi

  mkdir -p "$SKILLS"
  cp -R "$SSRC" "$SDEST"
}

install_one "$NAME"
install_one "code-review"
install_one "deep-research"
install_one "research-visuals"

PHASES=$(find "$DEST/phases" -name '*.md' 2>/dev/null | wc -l | tr -d ' ')
echo
echo "Готово: $DEST"
if [ -f "$SKILLS/code-review/SKILL.md" ]; then
  echo "В комплекте установлен: $SKILLS/code-review (/code-review)"
fi
if [ -f "$SKILLS/deep-research/SKILL.md" ]; then
  echo "В комплекте установлен: $SKILLS/deep-research (/deep-research)"
fi
if [ -f "$SKILLS/research-visuals/SKILL.md" ]; then
  echo "В комплекте установлен: $SKILLS/research-visuals (/research-visuals)"
fi
echo "SKILL.md и файлов фаз: $PHASES"
echo
echo "Осталось два шага:"
echo "  1. Поставить единственную зависимость, из корня проекта:"
echo "       npx impeccable install"
echo "  2. Перезапустить агента, чтобы он увидел навык."
echo
echo "Дальше: /$NAME и словами опиши, что нужно построить."
