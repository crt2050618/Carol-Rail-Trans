"""Use the in-place Git for Windows core only for the private scheduled checkout."""
from pathlib import Path

from auto_sync import _scheduled_git


def test_launcher_in_complete_git_installation(tmp_path):
    base = tmp_path / "Git"
    wrapper = base / "cmd/git.exe"
    native = base / "ucrt64/bin/git.exe"
    https = base / "ucrt64/libexec/git-core/git-remote-https.exe"
    for file in (wrapper, native, https):
        assert _scheduled_git(str(wrapper), tmp_path) == str(wrapper)
        file.parent.mkdir(parents=True)
        file.touch()
    assert _scheduled_git(str(wrapper), tmp_path) == str(native)
    for exe in ("git", str(native), str(tmp_path / "portable/cmd/git.exe")):
        assert _scheduled_git(exe, tmp_path) == exe
    assert _scheduled_git(str(wrapper), None) == str(wrapper)
    assert _scheduled_git(str(wrapper), "") == str(wrapper)
    assert _scheduled_git("Git/cmd/git.exe", ".") == "Git/cmd/git.exe"


def test_unresolvable_installation_keeps_the_original_launcher(tmp_path, monkeypatch):
    base = tmp_path / "Git"
    wrapper = str(base / "cmd/git.exe")

    def blocked(_path):
        raise PermissionError("in use")

    monkeypatch.setattr(type(tmp_path), "is_file", blocked)
    assert _scheduled_git(wrapper, tmp_path) == wrapper


def test_short_lived_tasks_preserve_limits_and_avoid_cpu_starvation():
    root = Path(__file__).resolve().parents[1]
    for filename, interval, limit in (("install_auto_sync.bat", "-Minutes 10", 9),
                                       ("install_auto_collect.bat", "-Hours 1", 5)):
        text = (root / filename).read_text(encoding="utf-8")
        assert text.index("New-ScheduledTaskSettingsSet") < text.index("$settings.Priority=6;") < text.index("Register-ScheduledTask")
        assert "-MultipleInstances IgnoreNew" in text
        assert f"-ExecutionTimeLimit (New-TimeSpan -Minutes {limit})" in text
        assert f"-RepetitionInterval (New-TimeSpan {interval})" in text
