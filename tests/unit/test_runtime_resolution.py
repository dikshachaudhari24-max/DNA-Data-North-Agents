
"""Exercise the production native resolver with synthetic UIA objects."""

import json
import os
import subprocess
from pathlib import Path

import pytest
from tests.evidence_support import native_evidence

from dna.services.resolution import ResolutionError, resolution_request, target_contracts


@pytest.mark.skipif(os.name != "nt", reason="PowerShell required")
@pytest.mark.parametrize(
    "mode,accepted",
    [
        ("qualified", True),
        ("exact", True),
        ("reviewed_separator", True),
        ("dynamic_text", True),
        ("duplicate", False),
        ("wrong_window", False),
        ("wrong_process", False),
        ("restart", False),
        ("window_replaced", False),
        ("wrong_parent", False),
        ("disabled", False),
        ("offscreen", False),
        ("wrong_role", False),
        ("stale_runtime", False),
        ("missing", False),
        ("no_contract", False),
        ("recreated", False),
        ("bounds", False),
    ],
)
def test_native_resolution_with_synthetic_uia(tmp_path, mode, accepted):
    source = Path("src/dna/services/observe.ps1").read_text()
    functions = source[
        source.index("function Stop-DnaCheck") : source.index("function Read-DnaText")
    ]
    # Only platform objects are substituted. Matching/authorization logic is the
    # exact shipped function, not a second implementation of the resolver.
    functions = functions.replace("[Windows.Automation.TreeScope]::Descendants", "'Descendants'")
    functions = functions.replace("[Windows.Automation.Condition]::TrueCondition", "$true")
    functions = functions.replace(
        "[Windows.Automation.TreeWalker]::ControlViewWalker", "$walkerFake"
    )
    functions = functions.replace(
        "[Windows.Automation.Automation]::Compare($parent,$window)", "($parent -eq $window)"
    )
    functions = functions.replace(".ControlType.ProgrammaticName", ".ControlType")
    harness = r"""
$mode = '__MODE__'
$scope='Action 1';
$resolutions=@{}
$proc=[pscustomobject]@{Id=7;
HasExited=$false;
StartTime=[datetime]'2025-01-01';
Path='C:\app\run.exe';
MainWindowHandle=[intptr]41}
$proc | Add-Member ScriptMethod Refresh {}
$contract=@{static_id='send';
hierarchy=@('Orders','panel','send');
window_id='Orders';
runtime=@{}}
$request=@{stamp=$proc.StartTime.ToUniversalTime().Ticks.ToString();
path=$proc.Path;
handle=41;
controls=[pscustomobject]@{send=$contract}}
$window=[pscustomobject]@{Current=@{ProcessId=7;
AutomationId='Orders'}}
$panel=[pscustomobject]@{Current=@{ProcessId=7;
AutomationId='Orders.panel'};
Parent=$window}
$node=[pscustomobject]@{Current=@{ProcessId=7;
AutomationId='Orders.panel.send';
ControlType='Button';
IsEnabled=$true;
IsOffscreen=$false;
IsPassword=$false;
Name='Send'};
Parent=$panel;
Rid='1'}
$node | Add-Member ScriptMethod GetRuntimeId { return @($this.Rid) }
$nodes=@($node)
$window | Add-Member ScriptMethod FindAll { param($scope,$condition) return ,$script:nodes }
$walkerFake=[pscustomobject]@{}
$walkerFake | Add-Member ScriptMethod GetParent { param($element) return $element.Parent }
switch ($mode) {
 exact { $node.Current.AutomationId='send' }
 reviewed_separator { $node.Current.AutomationId='Orders/panel/send';
$contract.runtime=@{automation_id='Orders/panel/send';
runtime_id='1';
process_id=7} }
 dynamic_text { $node.Current.Name='Changed output never used' }
 duplicate { $nodes=@($node,$node) }
 wrong_window { $contract.window_id='Other' }
 wrong_process { $node.Current.ProcessId=8 }
 restart { $request.stamp='old' }
 window_replaced { $request.handle=99 }
 wrong_parent { $panel.Current.AutomationId='Other.panel' }
 disabled { $node.Current.IsEnabled=$false }
 offscreen { $node.Current.IsOffscreen=$true }
 wrong_role { $node.Current.ControlType='Text' }
 stale_runtime { $contract.runtime=@{runtime_id='old'} }
 missing { $nodes=@() }
 no_contract { $request.controls=[pscustomobject]@{} }
 bounds { $nodes=@($node)*501 }
}
try {
 $null=Find-DnaControl send @('Button')
 if ($mode -eq 'recreated') { $node.Rid='2';
$null=Find-DnaControl send @('Button') }
 @{accepted=$true;
resolution=$resolutions.send} | ConvertTo-Json -Compress
} catch { @{accepted=$false;
error=$failure} | ConvertTo-Json -Compress }
""".replace("__MODE__", mode)
    script = tmp_path / "resolver.ps1"
    script.write_text(functions + harness)
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script.read_text()],
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
    )
    response = json.loads(result.stdout)
    assert response["accepted"] is accepted, response
    if accepted:
        assert response["resolution"]["candidate_count"] == 1
        assert response["resolution"]["runtime_id"] == "1"


def test_trusted_contract_omits_dynamic_text_and_rejects_conflicts():
    row = {
        "static": {"object_name": "status", "hierarchy": ["Shell", "status"]},
        "runtime": {
            "automation_id": "Shell.status",
            "runtime_id": "1",
            "accessible_name": "Secret current output",
            "hierarchy": [],
        },
        "match_status": "MATCHED",
    }
    row["runtime_candidates"] = [row["runtime"]]
    facts = {"application_context": {"controls": [row]}}
    assert "Secret" not in json.dumps(target_contracts(facts, ["status"]))
    row["identity_conflict"] = True
    with pytest.raises(ResolutionError):
        target_contracts(facts, ["status"])


@pytest.mark.parametrize("field", ["pid", "path", "stamp", "handle"])
def test_reviewed_process_binding(field):
    identity = {"pid": 7, "path": "local", "stamp": "start", "handle": 41}
    facts = {"application_context": {"runtime_identity": dict(identity)}}
    identity[field] = "changed"
    with pytest.raises(ResolutionError, match="STALE_IDENTITY"):
        resolution_request(facts, identity, [{"action": "click", "target": "go"}], ["status"])


def test_duplicate_declarations_and_unsupported_actions():
    with pytest.raises(ResolutionError, match="AMBIGUOUS"):
        target_contracts({"control_inventory": [{"object_name": "go"}] * 2}, ["go"])
    with pytest.raises(ResolutionError, match="UNSUPPORTED_CAPABILITY"):
        resolution_request({}, {}, [{"action": "shell", "target": "go"}], ["status"])


@pytest.mark.parametrize("uncertain", [False, True])
def test_production_dispatch_carries_trusted_contracts_and_preserves_oracle(
    tmp_path, monkeypatch, uncertain
):
    import csv

    from dna.requirements.loader import load_requirements
    from dna.services import desktop

    root = tmp_path / "project"
    root.mkdir()
    executable = root / "app.pro"
    executable.write_text("QT += widgets")
    (root / "view.ui").write_text(
        '<ui><widget class="QMainWindow" name="Shell"><widget class="QPushButton" name="send"/>'
        '<widget class="QLabel" name="status"/></widget></ui>'
    )
    document = tmp_path / "requirements.csv"
    with document.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["id", "description", "instructions", "assertions"])
        for key in ("first", "second"):
            writer.writerow(
                [
                    key,
                    "Send message",
                    json.dumps([{"action": "click", "target": "send"}]),
                    json.dumps(
                        [
                            {
                                "target": "status",
                                "property": "text",
                                "operator": "equals",
                                "expected": "Delivered",
                            }
                        ]
                    ),
                ]
            )
    calls = []

    def bridge(payload):
        if "steps" not in payload:
            return "READY", {
                "path": str(executable),
                "stamp": "start",
                "handle": 41,
                "module": "Widgets",
                "major": "5",
                "qt": "5",
            }
        calls.append(payload)
        assert payload["controls"]["send"]["hierarchy"] == ["Shell", "send"]
        assert payload["outputs"] == ["status"]
        assert "Delivered" not in json.dumps(payload)
        return ("UNKNOWN_OUTCOME" if uncertain else "OBSERVED"), {
            **({} if uncertain else native_evidence(payload, ["Delivered"])),
            "observation": "Lost after dispatch" if uncertain else ["Delivered"],
            "resolution": {
                "dispatched": True,
                "dispatch_count": 1,
                "targets": {"send": {"automation_id": "Shell.send", "status": "RESOLVED"}},
            },
        }

    monkeypatch.setattr(desktop, "_bridge", bridge)
    result = desktop.execute(
        {"analysis": desktop.capabilities(root)},
        root,
        document,
        load_requirements(document).fingerprint,
        7,
        lambda _: None,
    )
    assert result["status"] == ("UNKNOWN_OUTCOME" if uncertain else "PASS"), result
    assert len(calls) == (1 if uncertain else 2)
    assert result["requirement_results"][0]["expected"] == "Delivered"
    assert result["requirement_results"][0]["resolution"]["dispatch_count"] == 1


def test_incomplete_runtime_is_not_execution_evidence():
    facts = {"application_context": {"runtime_complete": False, "runtime_identity": {"pid": 7}}}
    with pytest.raises(ResolutionError, match="INCOMPLETE_EVIDENCE"):
        resolution_request(facts, {}, [{"action": "click", "target": "send"}], ["status"])
