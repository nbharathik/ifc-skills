#!/usr/bin/env bash
exec "$(command -v python || command -v python3)" "$(dirname "$0")/../make_model.py" area-in-square-millimetres
