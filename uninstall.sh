#!/usr/bin/env bash
set -euo pipefail
checkout=$(dirname -- "$(realpath -- "$0")")
source "$checkout/packaging/paths.sh"

if [[ $mode == user && -f $unit ]]; then
  systemctl --user disable ai-usage-tracker.service
fi
rm -f -- "$desktop" "$unit"
if [[ -L $cli && $(readlink -- "$cli") == "$checkout/ai-usage-tracker" ]]; then
  rm -- "$cli"
fi
if [[ $mode == user ]]; then
  systemctl --user daemon-reload
fi
