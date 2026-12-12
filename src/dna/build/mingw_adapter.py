import os
from pathlib import Path


def tool_environment(qmake: Path, compiler: Path, make: Path) -> dict[str, str]:
    """Return a child-only environment for one compatible Qt/MinGW build."""
    env = os.environ.copy()
    directories = [str(qmake.parent), str(compiler.parent), str(make.parent)]
    env["PATH"] = os.pathsep.join([*directories, env.get("PATH", "")])
    qt_prefix = qmake.parent.parent
    env["QT_PLUGIN_PATH"] = str(qt_prefix / "plugins")
    env["QT_QPA_PLATFORM_PLUGIN_PATH"] = str(qt_prefix / "plugins" / "platforms")
    return env
