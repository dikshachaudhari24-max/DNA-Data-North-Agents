from unittest.mock import Mock
from urllib.error import HTTPError

from dna.dashboard import launcher


def test_project_library_probe_accepts_current_dashboard(monkeypatch) -> None:
    response = Mock()
    response.__enter__ = Mock(return_value=response)
    response.__exit__ = Mock(return_value=False)
    response.read.return_value = b'{"selected_project_id":null,"projects":[],"reports":[]}'
    monkeypatch.setattr(launcher, "urlopen", lambda *_args, **_kwargs: response)

    assert launcher._supports_project_library("http://127.0.0.1:8765")


def test_project_library_probe_rejects_older_dashboard(monkeypatch) -> None:
    error = HTTPError("http://127.0.0.1:8765/api/library", 404, "Not Found", {}, None)
    monkeypatch.setattr(launcher, "urlopen", Mock(side_effect=error))

    assert not launcher._supports_project_library("http://127.0.0.1:8765")
