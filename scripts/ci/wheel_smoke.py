"""Install exactly the built wheel in a fresh venv and run the real demo offline."""

import os
import subprocess
import sys
import tempfile
import venv
from pathlib import Path


def main(wheelhouse: Path) -> None:
    wheelhouse = wheelhouse.resolve()
    (wheel,) = wheelhouse.glob("thekey_core_governed_run-*.whl")
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        runtime = root / "state"
        environment = root / "venv"
        venv.EnvBuilder(with_pip=True).create(environment)
        python = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        # Ignore source checkout injections and make mutable run state private.
        env = os.environ.copy()
        env.pop("PYTHONPATH", None)
        env.pop("PYTHONHOME", None)
        env.update(THEKEY_REPO_ROOT=str(runtime), PYTHONNOUSERSITE="1", PIP_NO_INDEX="1")
        subprocess.run(
            [python, "-I", "-m", "pip", "install", "--no-index", "--find-links",
             wheelhouse, wheel], cwd=root, env=env, check=True, timeout=180,
        )
        result = subprocess.run(
            [python, "-I", "-m", "thekey", "demo"], cwd=root, env=env, check=True,
            capture_output=True, text=True, timeout=180,
        )
        if "decision: RELEASE_ELIGIBLE" not in result.stdout.splitlines():
            raise RuntimeError("Installed-wheel demo did not reach RELEASE_ELIGIBLE")
        if "gates_passed: 4" not in result.stdout.splitlines():
            raise RuntimeError("Installed-wheel demo did not pass all four gates")
        print("Installed wheel: RELEASE_ELIGIBLE (4/4 gates)")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
