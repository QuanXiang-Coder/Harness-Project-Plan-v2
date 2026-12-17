#!/bin/sh
# Optional POSIX launcher. Configure a static absolute script path in the host.
# HPP_PYTHON may point to an existing interpreter. Prompt data stays on stdin.
exec "${HPP_PYTHON:-python3}" "$(dirname "$0")/adapter.py" "$@"
