from __future__ import annotations

import ipaddress
import json
import os
import shutil
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from .models import DEFAULT_BASE_URL, DEFAULT_MODEL, AISettings, OllamaStatus

MAX_OLLAMA_RESPONSE_BYTES = 1_000_000

RECOMMENDED_MODELS = [
    DEFAULT_MODEL,
    "qwen2.5-coder:3b",
    "qwen2.5-coder:7b",
    "deepseek-coder",
    "codellama",
    "starcoder2",
]


class OllamaError(RuntimeError):
    pass


class OllamaEndpointRejected(OllamaError):
    pass


class OllamaUnavailable(OllamaError):
    pass


class OllamaTimeout(OllamaError):
    pass


class OllamaInvalidResponse(OllamaError):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        return None


def is_loopback_url(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    if parsed.hostname == "localhost":
        return True
    try:
        return ipaddress.ip_address(parsed.hostname).is_loopback
    except ValueError:
        return False


def ensure_allowed_base_url(url: str, allow_external: bool = False) -> str:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise OllamaEndpointRejected("The Ollama URL must be an http(s) URL.")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise OllamaEndpointRejected("The Ollama URL must not contain credentials, query strings, or fragments.")
    if not allow_external and not is_loopback_url(url):
        raise OllamaEndpointRejected("External Ollama hosts are rejected unless explicitly approved in settings.")
    return url.rstrip("/")


def ollama_executable_exists() -> bool:
    return shutil.which("ollama") is not None


def available_memory_mb() -> int | None:
    if not hasattr(os, "sysconf"):
        return None
    try:
        pages = os.sysconf("SC_AVPHYS_PAGES")
        page_size = os.sysconf("SC_PAGE_SIZE")
    except (ValueError, OSError):
        return None
    if not isinstance(pages, int) or not isinstance(page_size, int):
        return None
    return int((pages * page_size) / (1024 * 1024))


class OllamaClient:
    def __init__(self, base_url: str = DEFAULT_BASE_URL, allow_external: bool = False) -> None:
        self.base_url = ensure_allowed_base_url(base_url, allow_external)

    def _open(self, request: str | urllib.request.Request, timeout: float) -> Any:
        opener = urllib.request.build_opener(_NoRedirect)
        return opener.open(request, timeout=timeout)

    def _read_json(self, response: Any, max_bytes: int = MAX_OLLAMA_RESPONSE_BYTES) -> dict[str, Any]:
        raw = response.read(max_bytes + 1)
        if len(raw) > max_bytes:
            raise OllamaInvalidResponse("Ollama response exceeded the configured size limit.")
        payload = json.loads(raw.decode("utf-8"))
        if not isinstance(payload, dict):
            raise OllamaInvalidResponse("Ollama response was not a JSON object.")
        return payload

    def _url(self, path: str) -> str:
        return f"{self.base_url}{path}"

    def _get_json(self, path: str, timeout: float) -> dict[str, Any]:
        try:
            with self._open(self._url(path), timeout=timeout) as response:
                return self._read_json(response)
        except urllib.error.HTTPError as exc:
            if 300 <= exc.code < 400:
                raise OllamaEndpointRejected("Ollama redirects are not allowed.") from exc
            raise OllamaUnavailable(f"HTTP {exc.code}") from exc
        except TimeoutError as exc:
            raise OllamaTimeout("Timed out while contacting Ollama.") from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                raise OllamaTimeout("Timed out while contacting Ollama.") from exc
            raise OllamaUnavailable(str(exc.reason)) from exc
        except (OSError, json.JSONDecodeError) as exc:
            raise OllamaInvalidResponse(str(exc)) from exc

    def _post_json(self, path: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
        request = urllib.request.Request(
            self._url(path),
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with self._open(request, timeout=timeout) as response:
                return self._read_json(response)
        except urllib.error.HTTPError as exc:
            if 300 <= exc.code < 400:
                raise OllamaEndpointRejected("Ollama redirects are not allowed.") from exc
            raise OllamaUnavailable(f"HTTP {exc.code}") from exc
        except TimeoutError as exc:
            raise OllamaTimeout("Timed out while waiting for the local model.") from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                raise OllamaTimeout("Timed out while waiting for the local model.") from exc
            raise OllamaUnavailable(str(exc.reason)) from exc
        except json.JSONDecodeError as exc:
            raise OllamaInvalidResponse("Ollama returned invalid JSON.") from exc
        except OSError as exc:
            raise OllamaUnavailable(str(exc)) from exc

    def list_models(self, timeout: float = 1.5) -> list[str]:
        payload = self._get_json("/api/tags", timeout)
        raw_models = payload.get("models", [])
        if not isinstance(raw_models, list):
            raise OllamaInvalidResponse("Ollama tags response did not contain a models list.")
        models: list[str] = []
        for item in raw_models:
            if isinstance(item, dict) and isinstance(item.get("name"), str):
                models.append(item["name"])
        return sorted(models)

    def generate_raw(
        self,
        prompt: str,
        model: str = DEFAULT_MODEL,
        timeout: int = 45,
        max_tokens: int = 900,
        format_json: bool = False,
    ) -> str:
        payload: dict[str, Any] = {
            "model": model,
            "prompt": prompt,
            "stream": False,
            "options": {"num_predict": max_tokens},
        }
        if format_json:
            payload["format"] = "json"
        result = self._post_json("/api/generate", payload, timeout)
        response = result.get("response")
        if not isinstance(response, str):
            raise OllamaInvalidResponse("Ollama response did not contain text.")
        return response


def ollama_available(timeout: float = 1.5, base_url: str = DEFAULT_BASE_URL) -> bool:
    try:
        OllamaClient(base_url).list_models(timeout=timeout)
        return True
    except OllamaError:
        return False


def ollama_status(settings: AISettings) -> OllamaStatus:
    endpoint_allowed = True
    models: list[str] = []
    service_reachable = False
    error = ""
    try:
        client = OllamaClient(settings.ollama_base_url, allow_external=settings.allow_external_ollama_url)
        models = client.list_models(timeout=1.5)
        service_reachable = True
    except OllamaEndpointRejected as exc:
        endpoint_allowed = False
        error = str(exc)
    except OllamaError as exc:
        error = str(exc)
    return OllamaStatus(
        executable_exists=ollama_executable_exists(),
        service_reachable=service_reachable,
        installed_models=models,
        configured_model=settings.selected_model,
        configured_model_available=settings.selected_model in models,
        base_url=settings.ollama_base_url,
        endpoint_allowed=endpoint_allowed,
        available_memory_mb=available_memory_mb(),
        error=error,
    )
