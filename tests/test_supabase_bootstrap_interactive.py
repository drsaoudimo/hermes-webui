import getpass
import warnings

from cryptography.fernet import Fernet

from scripts import supabase_bootstrap_interactive as bootstrap


def test_requires_explicit_confirmation_before_reading_secrets(monkeypatch):
    responses = iter(['https://project.supabase.co', 'private', 'no'])
    monkeypatch.setattr('builtins.input', lambda _: next(responses))
    monkeypatch.setattr(bootstrap.getpass, 'getpass', lambda _: (_ for _ in ()).throw(AssertionError()))
    assert bootstrap.main() == 1


def test_never_echoes_secret_on_failure(monkeypatch, capsys):
    responses = iter(['https://project.supabase.co', 'private', 'CREATE BLANK STATE'])
    secret = 'sensitive-secret'
    key = Fernet.generate_key().decode()
    secrets = iter([secret, key, key])
    monkeypatch.setattr('builtins.input', lambda _: next(responses))
    monkeypatch.setattr(bootstrap.getpass, 'getpass', lambda _: next(secrets))
    monkeypatch.setattr(bootstrap.writer.WriterLease, 'acquire', lambda _: (_ for _ in ()).throw(RuntimeError(secret)))
    assert bootstrap.main() == 1
    result = capsys.readouterr()
    output = result.out + result.err
    assert secret not in output and key not in output


def test_aborts_if_getpass_would_echo(monkeypatch):
    responses = iter(['https://project.supabase.co', 'private', 'CREATE BLANK STATE'])
    monkeypatch.setattr('builtins.input', lambda _: next(responses))
    monkeypatch.setattr(bootstrap.getpass, 'getpass', lambda _: warnings.warn('echo', getpass.GetPassWarning, stacklevel=2))
    assert bootstrap.main() == 1


def test_mismatched_key_prevents_any_rpc(monkeypatch):
    responses = iter(['https://project.supabase.co', 'private', 'CREATE BLANK STATE'])
    secrets = iter(['secret', Fernet.generate_key().decode(), Fernet.generate_key().decode()])
    monkeypatch.setattr('builtins.input', lambda _: next(responses))
    monkeypatch.setattr(bootstrap.getpass, 'getpass', lambda _: next(secrets))
    monkeypatch.setattr(bootstrap.writer.WriterLease, 'acquire', lambda _: (_ for _ in ()).throw(AssertionError()))
    assert bootstrap.main() == 1
