import runpy
from pathlib import Path

import pytest

FAKE = Path(__file__).resolve().parents[1] / 'scripts/render-s6-test/fake_guard.py'


def test_fake_guard_fails_only_after_readiness(monkeypatch, capsys):
    events = []
    monkeypatch.setenv('S6_TEST_MODE', 'fail-after')
    monkeypatch.setattr('time.sleep', lambda seconds: events.append(('sleep', seconds)))
    monkeypatch.setattr('uuid.uuid4', lambda: type('Fixed', (), {'hex': 'synthetic-id'})())
    monkeypatch.setattr(Path, 'write_text', lambda self, text: events.append(('marker', self.as_posix(), text)))
    monkeypatch.setattr('os.write', lambda fd, data: events.append(('write', fd, data)))
    monkeypatch.setattr('os.close', lambda fd: events.append(('close', fd)))
    with pytest.raises(SystemExit) as exc:
        runpy.run_path(str(FAKE), run_name='__main__')
    assert exc.value.code == 1
    assert events == [
        ('sleep', 3), ('marker', '/opt/data/synthetic-restore-complete', 'synthetic-id'),
        ('write', 3, b'\n'), ('close', 3), ('sleep', 5),
    ]
    output = capsys.readouterr().out
    assert output.index('FAKE_GUARD_DELAY_DONE') < output.index('FAKE_GUARD_READY')
    assert output.index('FAKE_GUARD_READY') < output.index('FAKE_GUARD_EXITING_INTENTIONALLY')


def test_fake_guard_fails_before_readiness_without_marker(monkeypatch, capsys):
    monkeypatch.setenv('S6_TEST_MODE', 'fail-before')
    monkeypatch.setattr(Path, 'write_text', lambda *_args: pytest.fail('unexpected marker'))
    monkeypatch.setattr('os.write', lambda *_args: pytest.fail('unexpected readiness'))
    with pytest.raises(SystemExit) as exc:
        runpy.run_path(str(FAKE), run_name='__main__')
    assert exc.value.code == 1
    assert 'FAKE_GUARD_READY' not in capsys.readouterr().out
