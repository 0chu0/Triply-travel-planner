"""应用包元数据。

版本号在此维护（单一运行时事实源）：app/main.py 直接 import 本变量作为
FastAPI 版本；pyproject.toml 的 version 需与之保持一致，由
tests/test_version.py 断言，防止多处漂移。发布时打 git tag vX.Y.Z。
"""

__version__ = "1.10.2"