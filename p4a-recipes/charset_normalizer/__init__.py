"""charset-normalizer 的本地配方。

python-for-android 2026 对没有配方的纯 Python 包走 pip 预构建 wheel：
若该包在构建环境中带 mypyc 扩展，就会产出带平台标签的 wheel，
随后安装阶段被宿主 pip 拒绝（is not a supported wheel on this platform）。
这里用老式 PythonRecipe 直接 ``pip install . --target`` 到目标 site-packages，
强制得到纯 Python 安装结果。
"""

from pythonforandroid.recipe import PythonRecipe


class CharsetNormalizerRecipe(PythonRecipe):
    version = "3.4.4"
    url = "https://files.pythonhosted.org/packages/source/c/charset-normalizer/charset_normalizer-{version}.tar.gz"
    site_packages_name = "charset_normalizer"
    depends = []
    call_hostpython_via_targetpython = False


recipe = CharsetNormalizerRecipe()
