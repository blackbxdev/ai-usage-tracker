if [[ $# == 2 && $1 == --stage && $2 == /* && -d $2 && ! $2 -ef / ]]; then
  mode=stage
  config=$2/config
  data=$2/data
  for dir in "$config" "$config/systemd" "$config/systemd/user" "$data" "$data/applications"; do
    if [[ -L $dir ]]; then
      echo 'Refusing symlink in staging tree.' >&2
      exit 1
    fi
  done
elif [[ $# == 0 ]]; then
  mode=user
  config=${XDG_CONFIG_HOME:-$HOME/.config}
  data=${XDG_DATA_HOME:-$HOME/.local/share}
  [[ $config == /* && $data == /* ]] || { echo 'Expected absolute XDG paths.' >&2; exit 1; }
else
  echo "Usage: ${0##*/} [--stage EXISTING_ABSOLUTE_DIRECTORY]" >&2
  exit 2
fi

unit=$config/systemd/user/burnstrip.service
desktop=$data/applications/burnstrip.desktop
