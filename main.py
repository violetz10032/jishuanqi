"""安卓入口（Buildozer 默认以本文件 main.py 作为入口）。

桌面版入口是 run.py，两者共用 app/core 与 app/service。
"""

import os

os.environ.setdefault("KIVY_NO_ARGS", "1")

from app.mobile.app import main  # noqa: E402

if __name__ == "__main__":
    main()
