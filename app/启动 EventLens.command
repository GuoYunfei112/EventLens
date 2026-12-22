#!/bin/zsh
cd "${0:A:h}" || exit 1
if [[ -x .venv/bin/python ]]; then
  interpreter="$PWD/.venv/bin/python"
elif command -v python3.12 >/dev/null 2>&1; then
  interpreter=python3.12
elif command -v python3 >/dev/null 2>&1; then
  interpreter=python3
else
  print "没有找到 Python。请按启动说明.txt 安装 Python 3.12 和网页依赖。"
  exit 1
fi
exec "$interpreter" launch.py "$@"
