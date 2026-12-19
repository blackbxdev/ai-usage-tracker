#!/usr/bin/env bash
set -euo pipefail
checkout=$(dirname -- "$(realpath -- "$0")")
source "$checkout/packaging/paths.sh"

if [[ ! -f $checkout/ai_usage_tracker/__main__.py || ! -f $checkout/ai_usage_tracker/__init__.py ]]; then
  echo 'AI Usage Tracker needs the integrated package with ai_usage_tracker/__main__.py.' >&2
  exit 1
fi
if [[ $checkout == *[[:cntrl:]]* || $checkout == *' ' || $checkout == *'\' ]]; then
  echo 'Unsupported checkout path for a systemd unit.' >&2
  exit 1
fi

mkdir -p -- "${unit%/*}" "${desktop%/*}" "$bin"
if [[ -e $cli || -L $cli ]]; then
  if [[ ! -L $cli || $(readlink -- "$cli") != "$checkout/ai-usage-tracker" ]]; then
    echo "Refusing to replace an existing command: $cli" >&2
    exit 1
  fi
else
  ln -sT -- "$checkout/ai-usage-tracker" "$cli"
fi
tmp=$(mktemp "${unit}.XXXXXX")
trap 'rm -f -- "$tmp"' EXIT
while IFS= read -r line; do
  if [[ $line == WorkingDirectory=@CHECKOUT@ ]]; then
    printf 'WorkingDirectory=%s\n' "${checkout//%/%%}"
  else
    printf '%s\n' "$line"
  fi
done < "$checkout/packaging/ai-usage-tracker.service.in" > "$tmp"
install -m 644 -T -- "$tmp" "$unit"
icon="$checkout/assets/ai-usage-tracker.png"
while IFS= read -r line; do
  if [[ $line == Icon=* && -f $icon ]]; then
    printf 'Icon=%s\n' "${icon//\\/\\\\}"
  else
    printf '%s\n' "$line"
  fi
done < "$checkout/packaging/ai-usage-tracker.desktop" > "$tmp"
install -m 644 -T -- "$tmp" "$desktop"
if [[ $mode == user ]]; then
  systemctl --user daemon-reload
fi
