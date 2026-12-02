"""版本号单一事实源守卫：app.__version__ 必须与 pyproject.toml 的 version 一致。

防止版本号在多处漂移（历史上出现过 README v1.8 / main.py 1.0.0 / pyproject 0.1.0 三处不一致）。
"""
import tomllib
from pathlib import Path

import app

PYPROJECT = Path(__file__).resolve().parent.parent / "pyproject.toml"


def test_version_matches_pyproject():
    with PYPROJECT.open("rb") as f:
        pyproject_version = tomllib.load(f)["project"]["version"]
    assert app.__version__ == pyproject_version, (
        f"app.__version__={app.__version__!r} 与 pyproject version={pyproject_version!r} 不一致，"
        f"请统一为同一版本号"
    )