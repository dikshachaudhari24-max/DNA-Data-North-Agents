import json
from pathlib import Path
from unittest.mock import Mock

from dna.dashboard import launcher


def test_creator_toolbar_defers_lookup_and_uses_file_backed_icon():
    """Guard the integration contract that failed on Qt Creator 21.0.0."""
    folder = Path(__file__).parents[2] / "plugins" / "qtcreator" / "dna"
    spec = (folder / "dna.lua").read_text(encoding="utf-8")
    implementation = (folder / "init.lua").read_text(encoding="utf-8")
    assert 'Id = "lua", Version = "15.0.0"' in spec
    assert "currentChanged = function()" in spec
    assert 'require("init").scheduleAttach()' in spec
    assert "Utils.waitms_cb(0, function()" in implementation
    assert "local editor = TextEditor.currentEditor()" in implementation
    assert "entry.button:isValid()" in implementation
    assert "if not editor or attached then return end" in implementation
    assert "Gui.PushButton" in implementation and "iconPath = icon" in implementation
    assert 'text = "DNA"' in implementation


def test_older_or_forged_dashboard_cannot_receive_project(monkeypatch, tmp_path):
    token = tmp_path / "token"
    token.write_text("1" * 64)
    for version in [None, 2, 3, 4]:
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = json.dumps(
            {"local_only": True, "api_version": version, "proof": "bad"}
        )
        monkeypatch.setattr(launcher, "urlopen", Mock(return_value=response))
        assert not launcher._healthy("http://127.0.0.1:8765", token)
