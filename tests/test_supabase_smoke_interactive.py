import getpass

from scripts import supabase_storage_smoke_interactive as interactive


def test_interactive_rejects_non_test_bucket_before_secret_prompt(monkeypatch):
    responses = iter(["https://project.supabase.co", "hermes-backups"])
    monkeypatch.setattr("builtins.input", lambda _: next(responses))
    monkeypatch.setattr(interactive.getpass, "getpass", lambda _: (_ for _ in ()).throw(AssertionError()))
    assert interactive.main() == 1


def test_interactive_does_not_echo_secret_on_failure(monkeypatch, capsys):
    responses = iter(["https://project.supabase.co", "hermes-backups-test"])
    monkeypatch.setattr("builtins.input", lambda _: next(responses))
    monkeypatch.setattr(interactive.getpass, "getpass", lambda _: "sensitive-test-key")
    monkeypatch.setattr(interactive.smoke, "run_smoke", lambda _: (_ for _ in ()).throw(RuntimeError("sensitive-test-key")))
    assert interactive.main() == 1
    result = capsys.readouterr()
    assert "sensitive-test-key" not in result.out + result.err


def test_interactive_aborts_if_password_would_be_echoed(monkeypatch):
    import warnings

    responses = iter(["https://project.supabase.co", "hermes-backups-test"])
    monkeypatch.setattr("builtins.input", lambda _: next(responses))
    monkeypatch.setattr(interactive.getpass, "getpass", lambda _: warnings.warn("echo", getpass.GetPassWarning, stacklevel=2))
    assert interactive.main() == 1
