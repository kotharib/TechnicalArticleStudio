import io
import zipfile

import pytest

from practical_labs import archive, safe_path, validate


@pytest.mark.parametrize("name", ["../secret", "/etc/passwd", "C:/secret", "src\\x.py", ".env", "CON", "a/../b", "x."])
def test_unsafe_lab_paths(name):
    with pytest.raises(ValueError):
        safe_path(name)


def test_archive_uses_exact_canonical_code():
    article = '## Lab\n\n```python filename=src/main.py\nprint("hello")\n```'
    with zipfile.ZipFile(io.BytesIO(archive(article))) as bundle:
        assert bundle.namelist() == ["src/main.py"]
        assert bundle.read("src/main.py") == b'print("hello")\n'


def test_validation_does_not_execute():
    result = validate('raise RuntimeError("never execute")', "python")
    assert result["syntax_status"] == "passed"
    assert result["execution_status"] == "NOT EXECUTION-VERIFIED"
    assert validate("def broken(:", "python")["syntax_status"] == "failed"
    assert validate("anything", "csharp")["syntax_status"] == "unsupported"
