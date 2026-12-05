#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
requirements="$repo_root/deploy/ansible/requirements-control.txt"
install_root="${STREAMING_ANSIBLE_CONTROL_ROOT:-${HOME}/.local/share/smart-surveillance/ansible-control-2.18.6}"

if [[ -L "$install_root" ]]; then
  echo "refusing symlinked Ansible environment path" >&2
  exit 2
fi

mkdir -p -- "$(dirname -- "$install_root")"
if [[ ! -x "$install_root/bin/python" ]]; then
  python3 -m venv "$install_root"
fi

"$install_root/bin/python" -m pip install --disable-pip-version-check --requirement "$requirements"
"$install_root/bin/ansible-playbook" --version | head -n 1
echo "Pinned Streaming Ansible control environment ready at $install_root"
