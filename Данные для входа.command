#!/bin/zsh
cd -- "${0:A:h}" || exit 1
bin/excel-login
if [[ -t 0 ]]; then
  read -s '?Нажмите Enter, чтобы закрыть окно.'
  clear
fi
