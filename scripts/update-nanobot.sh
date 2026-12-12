#!/usr/bin/env bash
# GitHub main의 최신 코드를 이 폴더에 반영합니다. 웹 설정의 "업데이트" 버튼과 같은 동작입니다.
#
#   scripts/update-nanobot.sh --check     새 내용이 있는지만 확인
#   scripts/update-nanobot.sh             코드와 웹 화면만 업데이트
#   scripts/update-nanobot.sh --restart   업데이트한 뒤 게이트웨이를 하나씩 재시작
#
# 새 코드를 따로 시험한 뒤에 적용하고, 재시작에 실패하면 이전 버전으로 되돌립니다.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="$ROOT/.venv/bin/python"
[[ -x "$PYTHON" ]] || PYTHON=python3
if ! "$PYTHON" -c 'import tomllib' 2>/dev/null; then
  echo "Python 3.11 이상이 필요합니다. scripts/install-nanobot-easy.sh를 먼저 실행하세요." >&2
  exit 1
fi
exec "$PYTHON" -I "$ROOT/nanobot/webui/update_runner.py" --root "$ROOT" "$@"
