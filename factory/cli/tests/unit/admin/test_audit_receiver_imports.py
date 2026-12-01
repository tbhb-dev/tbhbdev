"""The audit receiver can run with only the standard library."""

from pathlib import Path

from tbhbdev.admin import audit_receiver as receiver

STANDARD = {
    "__future__",
    "fcntl",
    "hashlib",
    "json",
    "os",
    "pathlib",
    "re",
    "signal",
    "stat",
    "sys",
    "typing",
}


def foreign_imports(source: str, path: Path) -> set[str]:
    imports = {
        line.split()[1].split(".")[0]
        for line in source.splitlines()
        if line.startswith(("import ", "from "))
    }
    if "mutants" in path.parts:
        # The mutation runner's trampoline adds this import to a mutated copy.
        imports.discard("mutmut")
    return imports - STANDARD


def test_the_module_imports_only_the_standard_library() -> None:
    path = Path(receiver.__file__)
    assert foreign_imports(path.read_text(), path) == set()


def test_the_import_check_flags_a_real_foreign_import() -> None:
    source = "import os\nimport httpx\nfrom cryptography import x\n"
    assert foreign_imports(source, Path("src/audit_receiver.py")) == {
        "httpx",
        "cryptography",
    }
    assert foreign_imports("import mutmut\n", Path("src/audit_receiver.py")) == {
        "mutmut"
    }
    assert foreign_imports("import mutmut\n", Path("mutants/src/r.py")) == set()
    assert foreign_imports("import httpx\n", Path("mutants/src/r.py")) == {"httpx"}
