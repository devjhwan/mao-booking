"""The request: "Replace test.sh so it installs nothing and runs pytest quietly"."""

from pathlib import Path


def test_test_sh_does_not_install_anything():
    script = (Path(__file__).resolve().parent.parent / "test.sh").read_text()
    commands = [line.split("#", 1)[0] for line in script.splitlines()]
    assert not any("pip" in line and "install" in line for line in commands), script
