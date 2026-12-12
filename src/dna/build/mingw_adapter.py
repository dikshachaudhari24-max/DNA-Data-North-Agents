import os
from pathlib import Path


def tool_environment(qmake: Path, compiler: Path, make: Path) -> dict[str, str]:
    """Return a child-only environment for one compatible Qt/MinGW build."""
    env = os.environ.copy()
    directories = [str(qmake.parent), str(compiler.parent), str(make.parent)]
    selected = {os.path.normcase(value) for value in directories}
    inherited = []
    for value in env.get("PATH", "").split(os.pathsep):
        if not value or os.path.normcase(value) in selected:
            continue
        folder = Path(value)
        try:
            conflicts = any(
                (folder / marker).is_file()
                for marker in ("qmake.exe", "Qt5Core.dll", "g++.exe", "mingw32-make.exe")
            )
        except OSError:
            conflicts = False
        if not conflicts:
            inherited.append(value)
    system_root = env.get("SystemRoot") or env.get("WINDIR")
    system_dirs = []
    if system_root:
        system_dirs = [
            str(path)
            for path in (Path(system_root) / "System32", Path(system_root))
            if path.is_dir()
        ]
    env["PATH"] = os.pathsep.join([*directories, *system_dirs, *inherited])
    qt_prefix = qmake.parent.parent
    env["QT_PLUGIN_PATH"] = str(qt_prefix / "plugins")
    env["QT_QPA_PLATFORM_PLUGIN_PATH"] = str(qt_prefix / "plugins" / "platforms")
    return env
