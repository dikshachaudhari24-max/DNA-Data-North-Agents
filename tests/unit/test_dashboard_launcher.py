import json
from unittest.mock import Mock

from dna.dashboard import launcher


def test_older_or_forged_dashboard_cannot_receive_project(monkeypatch, tmp_path):
    token = tmp_path / "token"
    token.write_text("1" * 64)
    for version in [None, 2, 3]:
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = json.dumps(
            {"local_only": True, "api_version": version, "proof": "bad"}
        )
        monkeypatch.setattr(launcher, "urlopen", Mock(return_value=response))
        assert not launcher._healthy("http://127.0.0.1:8765", token)
