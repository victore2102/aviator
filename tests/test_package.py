"""Import-level smoke test: a module nothing imports is invisible to the suite."""

import aviator


def test_package_imports_with_version():
    assert isinstance(aviator.__version__, str) and aviator.__version__
