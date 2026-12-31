"""Build the optional Cython extensions for a platform wheel."""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


class CythonBuildHook(BuildHookInterface):
    def dependencies(self) -> list[str]:
        if os.environ.get("W3LIB_BUILD_CYTHON") == "1":
            return ["Cython>=3.3", "setuptools>=77"]
        return []

    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        target_dir = Path("w3lib/_compiled")
        if version == "editable" and target_dir.is_dir():
            shutil.rmtree(target_dir)
        if not self.dependencies():
            return

        from Cython.Build import cythonize  # noqa: PLC0415
        from setuptools import Distribution  # noqa: PLC0415

        extensions = cythonize(
            [
                "w3lib/_infra.py",
                "w3lib/_url.py",
                "w3lib/_util.py",
                "w3lib/encoding.py",
                "w3lib/html.py",
                "w3lib/http.py",
                "w3lib/url.py",
            ],
            build_dir="build",
            # Python annotations also accept subclasses of built-in types.
            compiler_directives={"annotation_typing": False},
        )
        distribution = Distribution({"ext_modules": extensions})
        command = distribution.get_command_obj("build_ext")
        command.parallel = 4
        distribution.run_command("build_ext")

        build_data["pure_python"] = False
        build_data["infer_tag"] = True
        for extension in extensions:
            path = Path(command.get_ext_fullpath(extension.name))
            target = target_dir / path.name
            if version == "editable":
                target.parent.mkdir(exist_ok=True)
                target.write_bytes(path.read_bytes())
            else:
                build_data["force_include"][str(path)] = target.as_posix()
