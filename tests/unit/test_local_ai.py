import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from dna.context.builder import build_context
from dna.core.config import Settings
from dna.intelligence.models import CandidateRequirement, CandidateResponse, CandidateStep
from dna.intelligence.planner import AIRequirementPlanner, _compile_candidate
from dna.llm.exceptions import ModelResponseError
from dna.llm.gateway import ModelGateway
from dna.llm.models import ModelRequest, ModelResponse
from dna.llm.providers.ollama import OllamaProvider
from dna.planning.planner import _assertion
from dna.project.profiler import profile_project
from dna.requirements.loader import load_requirements
from dna.requirements.models import Requirement, RequirementStatus
from dna.testing.models import StrictModel
from dna.testing.test_ir import ActionType

FIXTURES = Path(__file__).parents[1] / "fixtures"


def test_settings_enforce_local_provider_model_and_security() -> None:
    with pytest.raises(ValueError, match="127.0.0.1"):
        Settings(llm_base_url="https://example.com")
    with pytest.raises(ValueError, match="only qwen3.5"):
        Settings(llm_model="qwen3.5:latest")
    with pytest.raises(ValueError, match="Cloud inference"):
        Settings(llm_fallback_enabled=True)
    with pytest.raises(ValueError, match="oracle edits"):
        Settings(security_allow_oracle_modification=True)


def test_ollama_provider_uses_configured_loopback_and_schema() -> None:
    class Client:
        def chat(self, **kwargs: object) -> SimpleNamespace:
            assert kwargs["model"] == "qwen3.5:4b-q4_K_M"
            assert kwargs["think"] is False
            assert kwargs["stream"] is False
            return SimpleNamespace(
                message=SimpleNamespace(content='{"ok":true}'),
                done=True,
                done_reason="stop",
                model="qwen3.5:4b-q4_K_M",
                prompt_eval_count=12,
                eval_count=3,
            )

    provider = OllamaProvider(Settings(), client=Client())
    request = ModelRequest(
        task="unit",
        prompt_version="unit.v1",
        system_prompt="Return JSON.",
        user_context="{}",
        output_schema={"type": "object"},
        context_budget=256,
        output_budget=64,
        timeout_seconds=3,
    )
    assert provider.generate_structured(request).content == '{"ok":true}'
    with pytest.raises(ValidationError, match="127.0.0.1"):
        OllamaProvider(Settings(llm_base_url="http://192.168.1.4:11434"))


def test_gateway_rejects_structurally_invalid_candidate() -> None:
    class Schema(StrictModel):
        required: str

    class Provider:
        def healthcheck(self) -> object:
            return object()

        def generate_structured(self, request: ModelRequest) -> ModelResponse:
            return ModelResponse(
                request_id=request.request_id,
                model="qwen3.5:4b-q4_K_M",
                content='{"unexpected":true}',
                complete=True,
            )

    gateway = ModelGateway(Settings(), provider=Provider())
    request = ModelRequest(
        task="unit",
        prompt_version="unit.v1",
        system_prompt="Return JSON.",
        user_context="{}",
        output_schema=gateway.json_schema(Schema),
        context_budget=256,
        output_budget=64,
        timeout_seconds=3,
    )
    with pytest.raises(ModelResponseError, match="failed validation"):
        gateway.generate(request, Schema)


def test_provider_metadata_is_read_only_and_confirms_loaded_runtime(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def local_json(url: str, body: dict[str, object] | None = None) -> dict[str, object]:
        if url.endswith("/api/version"):
            return {"version": "test"}
        if url.endswith("/api/tags"):
            return {"models": [{"name": "qwen3.5:4b-q4_K_M"}]}
        if url.endswith("/api/show"):
            return {
                "details": {
                    "parameter_size": "4.2B",
                    "quantization_level": "Q4_K_M",
                    "context_length": 262144,
                },
                "thinking": {"values": [False, True]},
            }
        if url.endswith("/api/ps"):
            return {
                "models": [
                    {
                        "name": "qwen3.5:4b-q4_K_M",
                        "context_length": 2048,
                        "size_vram": 0,
                        "runner": "llamacpp",
                    }
                ]
            }
        return {"models": []}

    class Client:
        def list(self) -> SimpleNamespace:
            return SimpleNamespace(models=[SimpleNamespace(model="qwen3.5:4b-q4_K_M")])

    monkeypatch.setattr("dna.llm.providers.ollama._local_json", local_json)
    status = OllamaProvider(Settings(), client=Client()).healthcheck()
    assert status.server_available and status.model_available
    assert status.quantization == "Q4_K_M"
    assert status.context_length == 262144
    assert status.loaded_context_length == 2048
    assert status.gpu_memory_bytes == 0
    assert status.runtime_backend == "llamacpp"


def test_healthcheck_distinguishes_reachable_server_from_missing_exact_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def local_json(url: str, body: dict[str, object] | None = None) -> dict[str, object]:
        if url.endswith("/api/version"):
            return {"version": "test"}
        if url.endswith("/api/tags"):
            return {"models": [{"name": "qwen3.5:4b"}]}
        if url.endswith("/api/ps"):
            return {"models": []}
        raise AssertionError(f"Unexpected endpoint: {url}")

    class Client:
        def list(self) -> SimpleNamespace:
            return SimpleNamespace(models=[SimpleNamespace(model="qwen3.5:4b")])

    monkeypatch.setattr("dna.llm.providers.ollama._local_json", local_json)
    status = OllamaProvider(Settings(), client=Client()).healthcheck()
    assert status.server_available
    assert status.sdk_available and status.sdk_reachable
    assert not status.model_available
    assert not status.exact_model_installed
    assert not status.model_loaded


def test_inference_smoke_test_reports_real_gateway_usage_metrics() -> None:
    class Provider:
        def healthcheck(self) -> object:
            from dna.llm.models import ModelStatus

            return ModelStatus(
                server_available=True,
                model_available=True,
                provider="ollama",
                endpoint="http://127.0.0.1:11434",
                configured_model="qwen3.5:4b-q4_K_M",
                local_only=True,
                sdk_available=True,
                sdk_reachable=True,
                model_loaded=True,
                configured_context_length=2048,
            )

        def generate_structured(self, request: ModelRequest) -> ModelResponse:
            return ModelResponse(
                request_id=request.request_id,
                model="qwen3.5:4b-q4_K_M",
                content='{"ok":true}',
                complete=True,
                prompt_tokens=40,
                output_tokens=10,
                elapsed_ms=500,
                total_duration_ns=490_000_000,
                load_duration_ns=0,
                prompt_duration_ns=200_000_000,
                generation_duration_ns=250_000_000,
            )

    planner = AIRequirementPlanner(
        Settings(), gateway=ModelGateway(Settings(), provider=Provider())
    )
    result = planner.test_inference()
    assert result["status"] == "PASS"
    assert result["model_calls"] == 1
    assert result["schema_valid"] and result["semantic_check"]
    assert result["total_inference_ms"] == 500
    assert result["prompt_tokens"] == 40
    assert result["generated_tokens"] == 10
    assert result["load_state"] == "warm"


def test_provider_rejects_truncated_and_over_budget_responses() -> None:
    class Client:
        def __init__(self, done: bool, reason: str, content: str) -> None:
            self.done = done
            self.done_reason = reason
            self.message = SimpleNamespace(content=content)
            self.model = "qwen3.5:4b-q4_K_M"

        def chat(self, **kwargs: object) -> object:
            return self

    request = ModelRequest(
        task="unit",
        prompt_version="unit.v1",
        system_prompt="Return JSON.",
        user_context="{}",
        output_schema={"type": "object"},
        context_budget=256,
        output_budget=64,
        timeout_seconds=3,
    )
    truncated = OllamaProvider(Settings(), client=Client(False, "length", "{}"))
    with pytest.raises(ModelResponseError, match="incomplete or truncated"):
        truncated.generate_structured(request)
    too_large = request.model_copy(update={"context_budget": 4096})
    with pytest.raises(ModelResponseError, match="context budget"):
        OllamaProvider(Settings(), client=Client(True, "stop", "{}")).generate_structured(too_large)


def test_context_discovers_runtime_named_widgets_and_bounds_sources() -> None:
    settings = Settings(context_max_bytes=1024, context_source_file_bytes=12000)
    project = FIXTURES / "qt_temperature_app"
    context = build_context(project, settings, "Enter 32 using temperatureInput and convertButton")
    widgets = {item["object_name"]: item for item in context["widgets"]}
    assert widgets["temperatureInput"]["class"] == "QLineEdit"
    assert widgets["convertButton"]["class"] == "QPushButton"
    assert context["context_bytes"] <= settings.context_max_bytes
    profile = profile_project(FIXTURES / "qt_greeting_app")
    assert profile.entry_class == "GreetingWindow"
    assert profile.entry_header == "greetingwindow.h"


def test_context_excludes_sensitive_source_filename(tmp_path: Path) -> None:
    project = tmp_path / "sample"
    project.mkdir()
    (project / "local.pro").write_text("QT += widgets")
    (project / "unit.cpp").write_text("int main() {}")
    (project / "secret_values.cpp").write_text(
        'const char *api_token = "do-not-send";\n', encoding="utf-8"
    )
    context = build_context(project, Settings(), "api token temperature")
    serialized = json.dumps(context)
    assert "do-not-send" not in serialized
    assert "secret_values.cpp" not in serialized


def test_candidate_compile_preserves_all_oracle_values_and_uses_known_objects() -> None:
    project = FIXTURES / "qt_temperature_app"
    settings = Settings()
    context = build_context(project, settings, "temperatureInput convertButton")
    object_refs = context["widget_objects"]
    ref_for_name = {name: ref for ref, name in object_refs.items()}
    raw_assertions = (
        {
            "target": "temperatureOutput",
            "property": "text",
            "operator": "equals",
            "expected": "0.0 °C",
        },
        {
            "target": "temperatureInput",
            "property": "text",
            "operator": "equals",
            "expected": "32",
        },
    )
    requirement = Requirement(
        requirement_id="REQ_AI_TEST",
        description="Enter 32 in temperatureInput and activate convertButton.",
        source_file="requirements.csv",
        source_row=2,
        instructions=(),
        assertions=raw_assertions,
        status=RequirementStatus.UNRESOLVED,
    )
    widgets = [
        SimpleNamespace(object_name=item["object_name"], class_name=item["class"])
        for item in context["widgets"]
    ]
    assertion_models = tuple(
        _assertion(item, widgets, "REQ_AI_TEST", index)
        for index, item in enumerate(raw_assertions, 1)
    )
    candidate = CandidateRequirement(
        requirement_id=requirement.requirement_id,
        status="ready",
        steps=(
            CandidateStep(
                action=ActionType.SET_TEXT,
                target_ref=ref_for_name["temperatureInput"],
                value="32",
            ),
            CandidateStep(action=ActionType.CLICK, target_ref=ref_for_name["convertButton"]),
        ),
        assertion_refs=tuple(item.assertion_id for item in assertion_models),
    )
    scenario, error = _compile_candidate(
        candidate,
        requirement,
        tuple(item.assertion_id for item in assertion_models),
        object_refs,
        assertion_models,
        widgets,
    )
    assert error is None
    assert scenario is not None
    assert [item.expected for item in scenario.assertions] == ["0.0 °C", "32"]
    assert [item.target.object_name for item in scenario.assertions] == [
        "temperatureOutput",
        "temperatureInput",
    ]
    tampered = candidate.model_copy(update={"assertion_refs": (candidate.assertion_refs[0],)})
    _, error = _compile_candidate(
        tampered,
        requirement,
        tuple(item.assertion_id for item in assertion_models),
        object_refs,
        assertion_models,
        widgets,
    )
    assert error and "removed" in error
    duplicated_widgets = [
        *widgets,
        SimpleNamespace(object_name="temperatureInput", class_name="QLineEdit"),
    ]
    _, error = _compile_candidate(
        candidate,
        requirement,
        tuple(item.assertion_id for item in assertion_models),
        object_refs,
        assertion_models,
        duplicated_widgets,
    )
    assert error and "Ambiguous widget" in error
    missing_argument = candidate.model_copy(
        update={
            "steps": (
                CandidateStep(
                    action=ActionType.READ_PROPERTY,
                    target_ref=ref_for_name["convertButton"],
                ),
            )
        }
    )
    _, error = _compile_candidate(
        missing_argument,
        requirement,
        tuple(item.assertion_id for item in assertion_models),
        object_refs,
        assertion_models,
        widgets,
    )
    assert error and "requires a property" in error


def test_ai_planner_compiles_candidate_without_changing_protected_oracle() -> None:
    class FakeGateway:
        calls_made = 1

        def reset_batch(self) -> None:
            self.calls_made = 0

        def json_schema(self, schema: type[object]) -> dict[str, object]:
            return {}

        def generate(
            self, request: ModelRequest, schema: type[object]
        ) -> tuple[ModelResponse, object]:
            self.calls_made += 1
            wrapper = json.loads(request.user_context)
            inner = json.loads(wrapper["request"])
            app = inner["application_context"]
            refs = {row["object_name"]: row["ref"] for row in app["widgets"]}
            assertion_refs = tuple(row["assertion_ref"] for row in inner["protected_assertions"])
            candidate = CandidateResponse(
                requirements=(
                    CandidateRequirement(
                        requirement_id=inner["requirement"]["id"],
                        status="ready",
                        interpretation="Use the supplied input and activate the named control.",
                        steps=(
                            CandidateStep(
                                action=ActionType.SET_TEXT,
                                target_ref=refs["temperatureInput"],
                                value="32",
                            ),
                            CandidateStep(
                                action=ActionType.CLICK,
                                target_ref=refs["convertButton"],
                            ),
                        ),
                        assertion_refs=assertion_refs,
                    ),
                )
            )
            return (
                ModelResponse(
                    request_id=request.request_id,
                    model="qwen3.5:4b-q4_K_M",
                    content=candidate.model_dump_json(),
                    complete=True,
                ),
                candidate,
            )

    project = FIXTURES / "qt_temperature_app"
    requirements = load_requirements(FIXTURES / "requirements" / "temperature_natural_language.csv")
    result = AIRequirementPlanner(Settings(), gateway=FakeGateway()).plan(project, requirements)
    assert result.plan is not None
    assert len(result.plan.tests) == 1
    scenario = result.plan.tests[0]
    assert [step.action for step in scenario.steps] == [ActionType.SET_TEXT, ActionType.CLICK]
    assert [assertion.expected for assertion in scenario.assertions] == ["0.0 °C", "32"]
    row = next(item for item in result.requirements if item.requirement_id == "REQ_AI_TEMP_001")
    assert row.status == RequirementStatus.EXECUTABLE
