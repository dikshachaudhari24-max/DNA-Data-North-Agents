import re

_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "missing_source",
        ("No such file or directory", "Cannot open source file", "No rule to make target"),
    ),
    ("moc_failure", ("moc.exe: error", "moc: error", "moc failed")),
    ("uic_failure", ("uic.exe: error", "uic: error", "File '<stdin>' is not valid")),
    ("rcc_failure", ("rcc.exe: error", "rcc: error", "RCC: Error")),
    ("missing_qt_module", ("Unknown module(s) in QT", 'module ".*" is not installed')),
    ("duplicate_main", ("multiple definition of `main'", "multiple definition of `WinMain'")),
    ("linker_error", ("undefined reference", "collect2.exe: error", "ld returned")),
    ("compiler_error", ("error: ", "fatal error:")),
    ("missing_dependency", ("cannot find -l", "No such file or directory")),
)


def classify_build_failure(output: str, *, stage: str, timed_out: bool = False) -> str:
    if timed_out:
        return "build_timeout"
    if stage == "qmake":
        return "qmake_configuration_failure"
    text = output.lower()
    if "error:" in text and "application_snapshot" in text:
        return "application_source_error"
    if "error:" in text and "generated" in text and "tst_" in text:
        return "test_harness_error"
    for category, patterns in _RULES:
        if any(re.search(pattern.lower(), text) for pattern in patterns):
            return category
    return "unknown_build_failure"
