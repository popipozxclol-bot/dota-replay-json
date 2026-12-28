"""Local python-for-android recipe for zstandard (C backend without cffi)."""

from os.path import join
import re

from pythonforandroid.recipe import PyProjectRecipe


class ZstandardRecipe(PyProjectRecipe):
    version = "0.25.0"
    url = "https://pypi.python.org/packages/source/z/zstandard/zstandard-{version}.tar.gz"
    depends = ["setuptools"]
    hostpython_prerequisites = ["packaging", "setuptools", "wheel"]
    extra_build_args = ["--no-isolation"]

    def prebuild_arch(self, arch):
        super().prebuild_arch(arch)
        pyproject = join(self.get_build_dir(arch.arch), "pyproject.toml")
        if not self.ctx:
            return
        try:
            txt = open(pyproject, encoding="utf-8").read()
            cleaned = re.sub(r'^\s*"cffi[^"]*",?\r?\n', "", txt, flags=re.MULTILINE)
            if cleaned != txt:
                open(pyproject, "w", encoding="utf-8").write(cleaned)
        except OSError:
            pass

    def get_recipe_env(self, arch, **kwargs):
        env = super().get_recipe_env(arch, **kwargs)
        env["ZSTD_EXTRA_COMPILER_ARGS"] = "-DZDICT_QSORT=ZDICT_QSORT_C90"
        return env


recipe = ZstandardRecipe()
