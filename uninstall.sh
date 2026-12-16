#!/usr/bin/env bash
set -euo pipefail
checkout=$(dirname -- "$(realpath -- "$0")")
source "$checkout/packaging/paths.sh"

if [[ $mode == user && -f $unit ]]; then
  systemctl --user disable burnstrip.service
fi
rm -f -- "$desktop" "$unit"
if [[ $mode == user ]]; then
  systemctl --user daemon-reload
fi
