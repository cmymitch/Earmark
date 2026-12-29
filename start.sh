#!/usr/bin/env sh
set -e
cd "$(dirname "$0")"
[ -x .venv/bin/python ] || python3 -m venv .venv
cmp -s requirements.txt .venv/installed.txt || {
  .venv/bin/python -m pip install -r requirements.txt
  cp requirements.txt .venv/installed.txt
}
exec .venv/bin/python -m earmark "$@"
