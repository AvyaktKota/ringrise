"""config.toml parsing: defaults, and limits that keep a typo from spamming you."""

from settings import Settings, load


def write(tmp_path, text):
    path = tmp_path / "config.toml"
    path.write_text(text)
    return path


def test_missing_file_uses_safe_defaults(tmp_path):
    s = load(tmp_path / "nope.toml")
    assert s == Settings()
    assert s.max_calls_per_day == 3
    assert s.ai_intro is True


def test_call_limits_are_clamped(tmp_path):
    s = load(write(tmp_path, "[wake_call]\nmax_calls_per_day = 50\nretry_minutes = 0\ncallback_minutes = 1\n"))
    assert s.max_calls_per_day == 6  # never more than six wake calls, whatever the file says
    assert s.retry_minutes == 2
    assert s.callback_minutes == 5


def test_reads_every_section(tmp_path):
    s = load(write(tmp_path, """
[you]
name = "Sam"
timezone = "America/New_York"
[assistant]
name = "Juno"
introduce_as_ai = false
[speech]
keyterms = ["Main Library", "CHEM 101"]
hints = "  'main libby' means Main Library  "
"""))
    assert (s.name, s.assistant_name, s.ai_intro) == ("Sam", "Juno", False)
    assert str(s.tz) == "America/New_York"
    assert s.keyterms == ["Main Library", "CHEM 101"]
    assert s.hints == "'main libby' means Main Library"


def test_example_config_loads():
    s = load()
    assert s.name and s.assistant_name
