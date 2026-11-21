"""RioVisualizer.

Makes the bundled pyrio submodule importable without an install step, which is
how this repo has always worked: ``git submodule update --init`` and run.

That used to need no help, because pyrio's package sat at the submodule root
and so was importable from the repo directory. From v1.0.0-prep it uses a src
layout, where the package is at ``pyrio/src/pyrio`` and the submodule root is
just a repo root -- and a bare ``pyrio/`` directory with no ``__init__.py`` is
picked up as an empty namespace package instead, which fails on first use. This
finds whichever layout is checked out and puts it on the path.

The path is APPENDED, so a pyrio installed in the environment (``pip install -e
./pyrio``) still wins; appending is enough to beat the empty namespace package,
because a real package anywhere on the path takes precedence over one.
"""
import pathlib
import sys


def _bundled_pyrio_on_path() -> None:
    submodule = pathlib.Path(__file__).resolve().parent.parent / "pyrio"
    # src layout first (v1.0.0-prep onward), then the older flat layout where
    # the submodule root is itself the package.
    for candidate in (submodule / "src", submodule.parent):
        if (candidate / "pyrio" / "__init__.py").is_file():
            entry = str(candidate)
            if entry not in sys.path:
                sys.path.append(entry)
            return


_bundled_pyrio_on_path()
