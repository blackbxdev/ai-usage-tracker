#!/bin/bash
set -eu
deps=$(realpath "$1")
panel=$(realpath "$2")
lib="$deps/lib/${panel##*/}"
root=$(mktemp -d)
trap 'rm -rf -- "${root:?}"' EXIT
env -i HOME="$root" TMPDIR="$root" XDG_RUNTIME_DIR="$root" PATH="$deps/bin:/usr/bin:/bin" \
  XDG_DATA_DIRS="$deps/share:/usr/share" GSETTINGS_BACKEND=memory NO_AT_BRIDGE=1 \
  PYTHONPATH="$deps/lib/python3/dist-packages" LD_LIBRARY_PATH="$lib:$panel" \
  GI_TYPELIB_PATH="$lib/girepository-1.0" AI_USAGE_TRACKER_TEST_XVFB=1 \
  AI_USAGE_TRACKER_TEST_AYATANA="$panel/girepository-1.0/AyatanaAppIndicator3-0.1.typelib" \
  xvfb-run -a dbus-run-session -- /usr/bin/python3 -Bs -m unittest -v tests.native_startup
