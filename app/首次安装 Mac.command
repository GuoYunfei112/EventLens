#!/bin/zsh
set -e
cd "${0:A:h}"
export PATH="/Library/Frameworks/Python.framework/Versions/3.12/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
if ! command -v python3.12 >/dev/null 2>&1; then
  print "请先安装 Python 3.12，参见 00_先看这里.txt"
  exit 1
fi
if [[ ! -x .venv/bin/python ]]; then
  python3.12 -m venv .venv
fi
.venv/bin/python -m pip install -r requirements-web.txt
.venv/bin/python launch.py --check
print "安装和自检已完成。下次请双击 启动 EventLens.command。"
