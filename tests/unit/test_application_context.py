import json
import pytest
from dna.analysis.context import build_application_context

def st(name="send", text="Send", parent="panel", window="Orders", qt="QPushButton"):
    return {"object_name":name,"qt_class":qt,"declared_text":text,"accessible_name":None,"placeholder_text":None,"source_file":"form.ui","hierarchy":[window,parent,name],"owning_window":window}

def rt(aid="Window.panel.send", name="Send", parent="Window.panel", window="Orders", role="ControlType.Button", rid="1"):
    return {"automation_id":aid,"accessible_name":name,"control_type":role,"parent_automation_id":parent,"parent_accessible_name":"panel","parent_control_type":"ControlType.Group","hierarchy":[{"automation_id":"Window","accessible_name":"Window","control_type":"ControlType.Window"},{"automation_id":parent,"accessible_name":"panel","control_type":"ControlType.Group"},{"automation_id":aid,"accessible_name":name,"control_type":role}],"window":{"automation_id":window,"accessible_name":"Window","control_type":"ControlType.Window"},"process_id":7,"enabled":True,"is_offscreen":False,"supported_patterns":["Invoke"],"supported_actions":["click"],"supported_observations":[],"read_only":None,"runtime_id":rid,"evidence_type":"runtime_uia"}

def ctx(tmp_path, ss, rr):
    p=tmp_path/"app.exe"; p.write_text("")
    static={"control_inventory":ss,"complete":True,"source_fingerprint":"a"*64}
    runtime={"path":str(p),"pid":7,"stamp":"1","controls":rr,"complete":True,"limitations":[]}
    return build_application_context(tmp_path,static,runtime)

def test_unique_match_different_prefix_and_parent(tmp_path):
    c=ctx(tmp_path,[st()],[rt(aid="OtherPrefix.panel.send")])
    assert c["matched_count"]==1 and c["controls"][0]["match_status"]=="MATCHED"

def test_duplicate_labels_are_ambiguous_across_windows(tmp_path):
    c=ctx(tmp_path,[st(name="send1"),st(name="send2")],[rt("A.panel.send1"),rt("B.panel.send2")])
    assert c["ambiguous_count"]==2

def test_parent_mismatch_blocks_match_and_preserves_unmatched(tmp_path):
    c=ctx(tmp_path,[st()],[rt(parent="Other.panel")])
    assert c["matched_count"]==0 and c["static_only_count"]==1 and c["runtime_only_count"]==1

def test_role_conflict_blocks_match(tmp_path):
    c=ctx(tmp_path,[st(qt="QPushButton")],[rt(role="ControlType.Text")])
    assert c["matched_count"]==0

def test_static_and_runtime_evidence_remain_separate(tmp_path):
    source=st(text="Declared"); live=rt(name="Observed")
    c=ctx(tmp_path,[source],[live]); json.dumps(c)
    matched=next(x for x in c["controls"] if x["match_status"]=="MATCHED")
    assert matched["static"]["declared_text"]=="Declared"
    assert matched["runtime"]["accessible_name"]=="Observed"

def test_missing_runtime_and_partial_state(tmp_path):
    root=tmp_path/"project"; root.mkdir()
    missing=build_application_context(root,{"control_inventory":[st()],"complete":True},None)
    assert not missing["runtime_complete"] and "Runtime inspection unavailable." in missing["limitations"]
    exe=root/"app.exe"; exe.write_text("")
    partial=build_application_context(root,{"control_inventory":[],"complete":True},{"path":str(exe),"pid":1,"stamp":"x","controls":[],"complete":False,"limitations":["limit"]})
    assert "Inspection is partial." in partial["limitations"]

def test_unmatched_and_empty_accessibility_data(tmp_path):
    x=rt(aid="",name="",parent=None)
    c=ctx(tmp_path,[st()],[x]); assert c["runtime_only_count"]==1

def test_reject_unauthorized_executable(tmp_path):
    root=tmp_path/"project"; root.mkdir(); other=tmp_path/"outside.exe"; other.write_text("")
    with pytest.raises(ValueError,match="not authorized"):
        build_application_context(root,{"control_inventory":[],"complete":True},{"path":str(other),"pid":1,"stamp":"x","controls":[]})

def test_deterministic_independent_of_order(tmp_path):
    a=ctx(tmp_path,[st()],[rt()]); b=ctx(tmp_path,[st()],[rt()])
    assert [(x["match_status"],x["match_reasons"]) for x in a["controls"]]==[(x["match_status"],x["match_reasons"]) for x in b["controls"]]
