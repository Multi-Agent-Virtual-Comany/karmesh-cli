"""Run the backend-only operator interface from the repository root."""
import os
import subprocess
import sys
from pathlib import Path

if __name__ == "__main__":
    backend = Path(__file__).resolve().parent / "backend"
    env = os.environ.copy()
    env.pop("VIRTUAL_ENV", None)
    env.setdefault("UV_CACHE_DIR", str(backend.parent / ".uv-cache"))
    raise SystemExit(
        subprocess.call(
            [
                "uv",
                "run",
                "--directory",
                str(backend),
                "--locked",
                "python",
                "-m",
                "app.admin",
                *sys.argv[1:],
            ],
            env=env,
        )
    )
