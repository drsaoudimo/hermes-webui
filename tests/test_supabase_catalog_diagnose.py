from scripts import supabase_catalog_diagnose as diagnostic


def test_tracer_redacts_secret_and_shows_only_http_code(capsys):
    class Target:
        def method(self):
            raise RuntimeError('HTTP 403 sensitive-secret')

    diagnostic.trace(Target, 'method')
    try:
        Target().method()
    except RuntimeError:
        pass
    out = capsys.readouterr().out
    assert 'START method' in out
    assert 'FAIL method RuntimeError HTTP 403' in out
    assert 'sensitive-secret' not in out


def test_tracer_reports_success(capsys):
    class Target:
        def method(self):
            return 7

    diagnostic.trace(Target, 'method')
    assert Target().method() == 7
    assert 'OK method' in capsys.readouterr().out
