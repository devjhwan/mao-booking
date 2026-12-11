#!/usr/bin/env bash
# The project's check. CI runs this file as the "test" check.
set -euo pipefail
cd "$(dirname "$0")"
python -m pytest -q
