#!/usr/bin/env bash
set -euo pipefail
checkout=$(dirname -- "$(realpath -- "$0")")
source "$checkout/packaging/paths.sh"

if [[ ! -f $checkout/burnstrip/__main__.py || ! -f $checkout/burnstrip/__init__.py ]]; then
  echo 'Burnstrip needs the integrated package with burnstrip/__main__.py.' >&2
  exit 1
fi
if [[ $checkout == *[[:cntrl:]]* || $checkout == *' ' || $checkout == *'\' ]]; then
  echo 'Unsupported checkout path for a systemd unit.' >&2
  exit 1
fi

mkdir -p -- "${unit%/*}" "${desktop%/*}"
tmp=$(mktemp "${unit}.XXXXXX")
trap 'rm -f -- "$tmp"' EXIT
while IFS= read -r line; do
  if [[ $line == WorkingDirectory=@CHECKOUT@ ]]; then
    printf 'WorkingDirectory=%s\n' "${checkout//%/%%}"
  else
    printf '%s\n' "$line"
  fi
done < "$checkout/packaging/burnstrip.service.in" > "$tmp"
install -m 644 -T -- "$tmp" "$unit"
icon="$checkout/assets/burnstrip.png"
while IFS= read -r line; do
  if [[ $line == Icon=* && -f $icon ]]; then
    printf 'Icon=%s\n' "${icon//\\/\\\\}"
  else
    printf '%s\n' "$line"
  fi
done < "$checkout/packaging/burnstrip.desktop" > "$tmp"
install -m 644 -T -- "$tmp" "$desktop"
if [[ $mode == user ]]; then
  systemctl --user daemon-reload
fi
