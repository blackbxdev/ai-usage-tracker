set -euo pipefail
umask 077
dir="$HOME/.local/share/ai-usage-tracker-verifier"
mkdir -p "$HOME/.local/share"
mkdir "$dir"
curl -qfsSL --proto '=https' --max-time 120 --max-filesize 268435456 \
  https://github.com/sigstore/cosign/releases/download/v3.1.6/cosign-linux-amd64 -o "$dir/cosign"
curl -qfsS --proto '=https' --max-time 30 --max-filesize 4194304 \
  https://files.pythonhosted.org/packages/9f/e7/31bdaf2f99e3a4875c26086a34276012a6f6e64e68690f23e8af47c4ae55/sigstore-4.6.0-py3-none-any.whl -o "$dir/sigstore.whl"
chmod 700 "$dir/cosign"
/usr/bin/python3 -EsB -c 'from ai_usage_tracker.updates.keyless import dependencies; dependencies()'
