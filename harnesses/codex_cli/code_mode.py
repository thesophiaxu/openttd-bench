"""Pinned companion missing from the Codex 0.162.1 npm package.

The Sol endpoint now requests code-mode tools even when the local CLI's feature
flag is false. Installing the matching official host is necessary for real tools.
"""
import os
from pathlib import Path
import subprocess

HOST_SHA256 = "458239ea45c1fc508d89695f180ab352f2834709a8a46929a4466f4f04399ada"
HOST_URL = "https://github.com/openai/codex/releases/download/rust-v0.162.1/codex-code-mode-host-x86_64-unknown-linux-musl.tar.gz"
HOST_INSTALL = r'''
if [ "$CODEX_CLI_VERSION" = "0.162.1" ]; then
python3 - <<'HOST_PY'
import hashlib, io, os, platform, tarfile, urllib.request
from pathlib import Path
if platform.machine() != "x86_64":
    raise RuntimeError("Pinned Codex code-mode host supports x86_64 only")
target = Path(os.environ["CODEX_INSTALL_PREFIX"]) / "node_modules/@openai/codex-linux-x64/vendor/x86_64-unknown-linux-musl/bin/codex-code-mode-host"
with urllib.request.urlopen("HOST_URL", timeout=120) as response:
    data = response.read()
if hashlib.sha256(data).hexdigest() != "HOST_SHA256":
    raise RuntimeError("Codex code-mode host archive checksum mismatch")
with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
    payload = archive.extractfile("codex-code-mode-host-x86_64-unknown-linux-musl").read()
target.parent.mkdir(parents=True, exist_ok=True)
temporary = target.with_suffix(".installing")
temporary.write_bytes(payload)
temporary.chmod(0o755)
temporary.replace(target)
HOST_PY
fi
'''.replace("HOST_URL", HOST_URL).replace("HOST_SHA256", HOST_SHA256)


def ensure_code_mode_host(prefix: Path, version: str) -> None:
    if version != "0.162.1":
        return
    subprocess.run(["sh", "-ec", HOST_INSTALL], check=True,
                   env={**os.environ, "CODEX_CLI_VERSION": version, "CODEX_INSTALL_PREFIX": str(prefix)}, timeout=180)
