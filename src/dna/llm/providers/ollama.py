"""Ollama SDK provider pinned to loopback and one approved local model."""

import importlib.metadata
import json
import shutil
import time
import urllib.request
from typing import Any

from dna.core.config import Settings
from dna.llm.exceptions import ModelResponseError, ModelSecurityError, ModelUnavailableError
from dna.llm.models import ModelRequest, ModelResponse, ModelStatus


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str
    ) -> None:
        raise ModelSecurityError("Ollama endpoint attempted an unapproved redirect")


class OllamaProvider:
    def __init__(self, settings: Settings, client: Any | None = None) -> None:
        self.settings = settings
        self._client = client
        self._sdk_available = client is not None
        self._sdk_error: str | None = None
        self._last_inference_elapsed_ms: float | None = None
        self._last_inference_error: str | None = None

    def _get_client(self, timeout: float | None = None) -> Any:
        _validate_local_url(self.settings.llm_base_url)
        if self._client is None:
            try:
                from ollama import Client
            except ImportError as exc:
                self._sdk_error = "Ollama Python SDK is not installed"
                raise ModelUnavailableError(self._sdk_error) from exc
            self._client = Client(
                host=self.settings.llm_base_url,
                timeout=timeout or self.settings.llm_timeout_seconds,
                trust_env=False,
                follow_redirects=False,
            )
            self._sdk_available = True
        return self._client

    def healthcheck(self) -> ModelStatus:
        _validate_local_url(self.settings.llm_base_url)
        executable = shutil.which("ollama")
        dna_cloud_routes_disabled = (
            not self.settings.llm_allow_cloud
            and not self.settings.llm_fallback_enabled
            and not self.settings.security_allow_external_inference
        )
        try:
            self._get_client()
        except ModelUnavailableError:
            pass
        sdk_available = self._sdk_available
        sdk_reachable: bool | None = None
        try:
            # Query the loopback API independently of the SDK. This keeps a transient
            # SDK error from being reported as a stopped server (and vice versa).
            try:
                version_info = _local_json(self.settings.llm_base_url + "/api/version")
            except ModelUnavailableError:
                # /api/version is optional on older Ollama releases; /api/tags is
                # the required reachability check used by supported generations.
                version_info = {}
            tags = _local_json(self.settings.llm_base_url + "/api/tags")
            models = tuple(str(item.get("name", "")) for item in tags.get("models", []))
            try:
                client = self._get_client()
                sdk_available = True
                client.list()
                sdk_reachable = True
            except Exception as exc:
                sdk_reachable = False
                if not isinstance(exc, ModelUnavailableError):
                    self._sdk_error = f"Ollama SDK request failed: {type(exc).__name__}: {exc}"
            exact_installed = self.settings.llm_model in models
            present = exact_installed
            detail: dict[str, Any] = {}
            shown: Any = {}
            warning = None
            if exact_installed:
                try:
                    shown = _local_json(
                        self.settings.llm_base_url + "/api/show", {"model": self.settings.llm_model}
                    )
                    raw = shown.get("details", {})
                    detail = raw if isinstance(raw, dict) else {}
                except ModelUnavailableError as exc:
                    warning = f"Exact model is installed, but metadata is unavailable: {exc}"
            try:
                active = _local_json(self.settings.llm_base_url + "/api/ps")
                loaded: dict[str, Any] = next(
                    (
                        row
                        for row in active.get("models", [])
                        if row.get("name") == self.settings.llm_model
                    ),
                    {},
                )
            except ModelUnavailableError:
                loaded = {}
            model_info = shown.get("model_info", {}) if isinstance(shown, dict) else {}
            model_context = (
                detail.get("context_length")
                or model_info.get("qwen35.context_length")
                or model_info.get("qwen3.context_length")
                if isinstance(model_info, dict)
                else None
            )
            valid_quant = detail.get("quantization_level") == "Q4_K_M"
            valid_params = str(detail.get("parameter_size", "")).startswith("4")
            if present and detail and not (valid_quant and valid_params):
                present = False
                warning = (
                    "Installed model metadata does not match the approved Qwen 3.5 4B Q4_K_M model"
                )
            if not sdk_available and warning is None:
                warning = (
                    self._sdk_error or "Ollama Python SDK is unavailable; local API is reachable"
                )
            elif not sdk_reachable and warning is None:
                warning = self._sdk_error or "Ollama SDK is available but its list request failed"
            try:
                sdk_version = importlib.metadata.version("ollama")
            except importlib.metadata.PackageNotFoundError:
                sdk_version = None
            return ModelStatus(
                server_available=True,
                model_available=present,
                provider="ollama",
                endpoint=self.settings.llm_base_url,
                configured_model=self.settings.llm_model,
                installed_models=models,
                parameter_size=detail.get("parameter_size"),
                quantization=detail.get("quantization_level"),
                context_length=model_context,
                loaded_context_length=loaded.get("context_length"),
                gpu_memory_bytes=loaded.get("size_vram"),
                runtime_backend=loaded.get("runner"),
                thinking_supported=(
                    True
                    if isinstance(shown, dict) and shown.get("thinking", {}).get("values")
                    else None
                ),
                local_only=True,
                dna_cloud_routes_disabled=dna_cloud_routes_disabled,
                sdk_available=sdk_available,
                warning=warning,
                executable_path=executable,
                server_version=str(version_info.get("version"))
                if version_info.get("version")
                else None,
                sdk_version=sdk_version,
                sdk_reachable=sdk_reachable,
                exact_model_installed=exact_installed,
                model_loaded=bool(loaded),
                configured_context_length=self.settings.llm_context_length,
                inference_verified=None,
                last_inference_elapsed_ms=self._last_inference_elapsed_ms,
                last_inference_error=self._last_inference_error,
            )
        except ModelUnavailableError:
            return ModelStatus(
                server_available=False,
                model_available=False,
                provider="ollama",
                endpoint=self.settings.llm_base_url,
                configured_model=self.settings.llm_model,
                local_only=True,
                dna_cloud_routes_disabled=dna_cloud_routes_disabled,
                sdk_available=sdk_available,
                warning="Ollama server is unreachable at the configured loopback endpoint",
                executable_path=executable,
                sdk_reachable=sdk_reachable,
                configured_context_length=self.settings.llm_context_length,
                inference_verified=None,
                last_inference_elapsed_ms=self._last_inference_elapsed_ms,
                last_inference_error=self._last_inference_error,
            )
        except Exception as exc:
            return ModelStatus(
                server_available=False,
                model_available=False,
                provider="ollama",
                endpoint=self.settings.llm_base_url,
                configured_model=self.settings.llm_model,
                local_only=True,
                sdk_available=sdk_available,
                warning=f"Local Ollama health check failed: {type(exc).__name__}: {exc}",
                dna_cloud_routes_disabled=dna_cloud_routes_disabled,
                executable_path=executable,
                sdk_reachable=sdk_reachable,
                configured_context_length=self.settings.llm_context_length,
                inference_verified=None,
                last_inference_elapsed_ms=self._last_inference_elapsed_ms,
                last_inference_error=self._last_inference_error,
            )

    def generate_structured(self, request: ModelRequest) -> ModelResponse:
        if request.context_budget > self.settings.llm_context_length:
            raise ModelResponseError("Request context budget exceeds configured context length")
        if request.output_budget > self.settings.llm_max_output_tokens:
            raise ModelResponseError("Request output budget exceeds configured output limit")
        started = time.perf_counter()
        try:
            response = self._get_client(request.timeout_seconds).chat(
                model=self.settings.llm_model,
                messages=[
                    {"role": "system", "content": request.system_prompt},
                    {"role": "user", "content": request.user_context},
                ],
                format=request.output_schema,
                stream=False,
                think=request.thinking and self.settings.llm_thinking_enabled,
                options={
                    "temperature": self.settings.llm_temperature,
                    "num_ctx": self.settings.llm_context_length,
                    "num_predict": min(request.output_budget, self.settings.llm_max_output_tokens),
                },
                keep_alive=self.settings.llm_keep_alive,
            )
        except Exception as exc:
            self._last_inference_error = f"{type(exc).__name__}: {exc}"
            raise ModelUnavailableError(
                f"Local Qwen inference failed ({type(exc).__name__}): {exc}"
            ) from exc
        elapsed_ms = (time.perf_counter() - started) * 1000
        message = getattr(response, "message", None)
        content = getattr(message, "content", None)
        if not isinstance(content, str) or not content.strip():
            raise ModelResponseError("Ollama returned an empty structured response")
        done = bool(getattr(response, "done", False))
        reason = getattr(response, "done_reason", None)
        if not done or reason in {"length", "max_tokens"}:
            raise ModelResponseError("Ollama response was incomplete or truncated")
        try:
            json.loads(content)
        except json.JSONDecodeError as exc:
            raise ModelResponseError("Ollama response is not valid JSON") from exc
        self._last_inference_elapsed_ms = elapsed_ms
        self._last_inference_error = None
        return ModelResponse(
            request_id=request.request_id,
            model=str(getattr(response, "model", "")),
            content=content,
            complete=done,
            finish_reason=reason,
            prompt_tokens=getattr(response, "prompt_eval_count", None),
            output_tokens=getattr(response, "eval_count", None),
            total_duration_ns=getattr(response, "total_duration", None),
            load_duration_ns=getattr(response, "load_duration", None),
            prompt_duration_ns=getattr(response, "prompt_eval_duration", None),
            generation_duration_ns=getattr(response, "eval_duration", None),
            elapsed_ms=elapsed_ms,
        )


def _validate_local_url(value: str) -> None:
    if value != "http://127.0.0.1:11434":
        raise ModelSecurityError("Only http://127.0.0.1:11434 is an approved inference endpoint")


def _local_json(url: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    _validate_local_url(url.split("/api/", 1)[0])
    payload = None if body is None else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="GET" if payload is None else "POST",
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    try:
        with opener.open(request, timeout=5) as response:
            value = json.loads(response.read(2_000_000))
    except Exception as exc:
        raise ModelUnavailableError(f"Local Ollama API request failed: {exc}") from exc
    if not isinstance(value, dict):
        raise ModelResponseError("Local Ollama returned invalid metadata JSON")
    return value
