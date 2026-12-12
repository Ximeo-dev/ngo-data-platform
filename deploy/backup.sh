#!/bin/sh
set -eu
umask 077
backup() {
  target="/backups/$1"
  [ ! -e "$target" ] || return 0
  temp=$(mktemp -d /backups/.creating-XXXXXX)
  trap 'rm -rf "$temp"' EXIT
  # Writers use an exclusive lock on each source directory while publishing a packet.
  # Hold shared locks only for the snapshot, never during the wait between daily copies.
  (
    for fd in 3 4 5 6; do flock -s "$fd"; done
    pg_dump --format=custom --no-owner --no-acl --file="$temp/database.dump"
    tar czf "$temp/sources.tar.gz" -C /sources .
  ) 3</sources/payments 4</sources/crm 5</sources/programs 6</sources/traffic
  pg_restore --list "$temp/database.dump" >/dev/null
  tar tzf "$temp/sources.tar.gz" >/dev/null
  if [ -e "$target" ]; then rm -rf "$temp"; else mv "$temp" "$target"; fi
  trap - EXIT
  echo "Сохранено: $target"
}
case "${1:-now}" in
  schedule)
    trap 'exit 0' TERM INT
    while :; do
      backup "daily-$(date +%F)"
      sleep 300 &
      wait "$!"
    done ;;
  now) backup "copy-$(date +%F-%H%M%S)-$$" ;;
  *) exit 2 ;;
esac
