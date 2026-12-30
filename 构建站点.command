#!/bin/zsh
set -eu
cd -- "${0:A:h}"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
if [[ ! -x quotes/.venv/bin/python ]]; then
  print -u2 -- "未找到项目 Python 环境，请先按 README.md 完成首次安装。"
  exit 1
fi
exec quotes/.venv/bin/python -B scripts/build_site.py "$@"
