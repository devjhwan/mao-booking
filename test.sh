#!/usr/bin/env bash
# The project's check. CI runs this file as the "test" check.
set -euo pipefail
cd "$(dirname "$0")"
python -m pip install -q -r requirements.txt
python -m pytest -q
