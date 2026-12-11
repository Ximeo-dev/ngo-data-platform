#!/bin/sh
set -eu
umask 077
backup() {
  target="/backups/$1"
  [ ! -e "$target" ] || return 0
  temp=$(mktemp -d /backups/.creating-XXXXXX)
  trap 'rm -rf "$temp"' EXIT
  pg_dump --format=custom --no-owner --no-acl --file="$temp/database.dump"
  pg_restore --list "$temp/database.dump" >/dev/null
  tar czf "$temp/sources.tar.gz" -C /sources .
  if [ -e "$target" ]; then rm -rf "$temp"; else mv "$temp" "$target"; fi
  trap - EXIT
  echo "Сохранено: $target"
}
case "${1:-now}" in
  schedule) while :; do backup "daily-$(date +%F)"; sleep 300; done ;;
  now) backup "copy-$(date +%F-%H%M%S)-$$" ;;
  *) exit 2 ;;
esac
