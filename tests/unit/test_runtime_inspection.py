import pytest

from dna.services import desktop


def descriptor(pid=42):
    return {"automation_id":"x", "accessible_name":"X", "control_type":"ControlType.Button",
        "process_id":pid, "parent_automation_id":None, "parent_accessible_name":None,
        "parent_control_type":None, "hierarchy":[{"automation_id":"x","accessible_name":"X","control_type":"ControlType.Button"}], "window":{}, "enabled":True,
        "is_offscreen":False, "supported_patterns":["Invoke"], "supported_actions":["click"],
        "supported_observations":[], "read_only":None, "runtime_id":"1", "evidence_type":"runtime_uia"}


def test_runtime_inspection_rejects_serialization_strings(monkeypatch):
    calls=iter([("READY",{"path":"app.exe","stamp":"1"}),
        ("INSPECTED",{"pid":42,"path":"app.exe","stamp":"1","controls":["System.Collections.Hashtable"],"complete":True,"limitations":[]})])
    monkeypatch.setattr(desktop,"_bridge",lambda _: next(calls))
    with pytest.raises(ValueError,match="malformed control"):
        desktop.inspect_runtime(42)


def test_runtime_inspection_accepts_nested_descriptor(monkeypatch):
    info={"pid":42,"path":"app.exe","stamp":"1","controls":[descriptor()],"complete":True,"limitations":[]}
    calls=iter([("READY",{"path":"app.exe","stamp":"1"}),("INSPECTED",info),("READY",{"path":"app.exe","stamp":"1"})])
    monkeypatch.setattr(desktop,"_bridge",lambda _: next(calls))
    assert desktop.inspect_runtime(42)["controls"][0]["supported_patterns"]==["Invoke"]


def test_runtime_inspection_rejects_changed_identity(monkeypatch):
    info={"pid":42,"path":"app.exe","stamp":"1","controls":[],"complete":True,"limitations":[]}
    calls=iter([("READY",{"path":"app.exe","stamp":"1"}),("INSPECTED",info),("READY",{"path":"other.exe","stamp":"2"})])
    monkeypatch.setattr(desktop,"_bridge",lambda _: next(calls))
    with pytest.raises(ValueError,match="identity changed"):
        desktop.inspect_runtime(42)


def test_runtime_inspection_accepts_native_hierarchy_with_empty_accessible_names(monkeypatch):
    item=descriptor()
    item["hierarchy"]=[{"automation_id":"root","accessible_name":"","control_type":"ControlType.Window"},
        {"automation_id":"x","accessible_name":"X","control_type":"ControlType.Button"}]
    info={"pid":42,"path":"app.exe","stamp":"1","controls":[item],"complete":True,"limitations":[]}
    calls=iter([("READY",{"path":"app.exe","stamp":"1"}),("INSPECTED",info),("READY",{"path":"app.exe","stamp":"1"})])
    monkeypatch.setattr(desktop,"_bridge",lambda _: next(calls))
    assert len(desktop.inspect_runtime(42)["controls"][0]["hierarchy"])==2


@pytest.mark.parametrize("hierarchy",[[{"automation_id":"x","accessible_name":None,"control_type":"Button"}], ["x"], None])
def test_runtime_inspection_rejects_malformed_hierarchy(monkeypatch,hierarchy):
    item=descriptor(); item["hierarchy"]=hierarchy
    info={"pid":42,"path":"app.exe","stamp":"1","controls":[item],"complete":True,"limitations":[]}
    calls=iter([("READY",{"path":"app.exe","stamp":"1"}),("INSPECTED",info)])
    monkeypatch.setattr(desktop,"_bridge",lambda _: next(calls))
    with pytest.raises(ValueError,match="malformed control|hierarchy"):
        desktop.inspect_runtime(42)
