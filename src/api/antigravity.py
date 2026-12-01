"""
Antigravity API Client - Handles communication with Google's Antigravity API
"""

import asyncio
import copy
import hashlib
import json
import time
import traceback
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Callable, Tuple

from fastapi import Response
from config import (
    get_antigravity_api_url,
    get_auto_ban_erro_codes,
    get_request_log_enabled,
    get_request_log_erro_codes,
    get_usage_log_enabled,
)
from log import log

from src.credential_manager import (
    add_credential,
    get_valid_credential,
)
from src.httpx_client import stream_post_async, post_async
from src.modelos import Modelo, modelo_to_dict
from src.utils import ANTIGRAVITY_USER_AGENT
from src.session_cache import derive_session_key
from src.usage_log import (
    extract_usage_tokens,
    new_request_id,
    record_usage_log,
)
from src.request_body_log import record_request_body

# Common utility functions
from src.api.utils import (
    handle_erro_with_retry,
    get_retry_config,
    record_api_call_success,
    record_api_call_erro,
    parse_and_log_cooldown,
)

# ==================== Global Credential Manager ====================


def _extract_first_user_text(request_payload: Dict[str, Any]) -> str:
    contents = request_payload.get("contents", [])
    if not isinstance(contents, list):
        return ""
    for content in contents:
        if not isinstance(content, dict) or content.get("role") != "user":
            continue
        parts = content.get("parts", [])
        if not isinstance(parts, list):
            continue
        for part in parts:
            if isinstance(part, dict) and part.get("text"):
                return str(part["text"])
    return ""


def _generate_request_id() -> str:
    """Generate requestId in full format: agent/{uuid}/{millisecond_timestamp}/{trajectory_id}/{step}"""
    trajectory_id = str(uuid.uuid4())
    step = 1
    ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    return f"agent/{uuid.uuid4()}/{ms}/{trajectory_id}/{step}"


def _build_labels(modelo: str, trajectory_id: str, step: int) -> Dict[str, str]:
    used_claude = "claude" in modelo.lower()
    return {
        "last_step_index": str(step),
        "modelo_enum": modelo,
        "trajectory_id": trajectory_id,
        "used_claude": str(used_claude).lower(),
        "used_claude_conservative": str(used_claude).lower(),
    }


def _should_forward_antigravity_header(header_name: str) -> bool:
    normalized = header_name.strip().lower()
    if not normalized:
        return False
    if normalized.startswith("x-b3-"):
        return True
    return normalized in {
        "accept-language",
        "traceparent",
        "tracestate",
        "x-cloud-trace-context",
        "x-goog-api-client",
        "x-goog-request-params",
        "x-goog-user-project",
        "x-request-id",
    }


def _sanitize_antigravity_headers(extra_headers: Optional[Dict[str, str]]) -> Dict[str, str]:
    if not extra_headers:
        return {}
    sanitized: Dict[str, str] = {}
    for key, value in extra_headers.items():
        if _should_forward_antigravity_header(key):
            sanitized[key] = value
    return sanitized


async def wrap_cli_request(
    gemini_request: Dict[str, Any],
    modelo: str,
    project_id: str,
) -> Tuple[Dict[str, Any], str]:
    """
    Wrap Gemini format request into Antigravity CLI format.
    Returns (payload, request_id).
    """
    # Shallow copy + rebuild only the layers that need modification,
    # avoiding expensive deepcopy overhead on large payloads (long chat histories).
    inner = dict(gemini_request)
    first_user_text = _extract_first_user_text(inner)

    # Inject sessionId
    session_id = str(inner.get("sessionId") or "").strip()
    if not session_id:
        if first_user_text:
            digest = hashlib.sha256(first_user_text.encode("utf-8")).digest()
            session_id_val = int.from_bytes(digest[:8], "big") & 0x7FFFFFFFFFFFFFFF
            session_id = f"-{session_id_val}"
        else:
            session_id = f"-{uuid.uuid4().int % 9_000_000_000_000_000_000}"
        inner["sessionId"] = session_id

    # Inject labels
    inner["labels"] = _build_labels(modelo, session_id, 1)

    # toolConfig defaults to VALIDATED (rebuild these layers so caller's dict is not mutated)
    src_tool_config = inner.get("toolConfig") or {}
    src_func_config = src_tool_config.get("functionCallingConfig") or {}
    func_config = dict(src_func_config)
    func_config["mode"] = "VALIDATED"
    tool_config = dict(src_tool_config)
    tool_config["functionCallingConfig"] = func_config
    inner["toolConfig"] = tool_config

    request_id = _generate_request_id()

    payload = {
        "project": project_id,
        "requestId": request_id,
        "request": inner,
        "modelo": modelo,
        "requestType": "agent",
    }
    return payload, request_id


# ==================== Helper Functions ====================

def build_antigravity_headers(
    access_token: str,
    extra_headers: Optional[Dict[str, str]] = None,
    modelo_name: str = "",
) -> Dict[str, str]:
    """Build Antigravity CLI API request headers."""
    headers = {
        "User-Agent": ANTIGRAVITY_USER_AGENT,
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
        "Accept": "*/*",
        "Accept-Encoding": "gzip",
        "Connection": "close",
        "requestId": f"req-{uuid.uuid4()}",
    }

    for key, value in _sanitize_antigravity_headers(extra_headers).items():
        headers.setdefault(key, value)

    # Set requestType based on modelo name
    if modelo_name:
        if "image" in modelo_name.lower():
            headers["requestType"] = "image_gen"
        else:
            headers["requestType"] = "agent"

    return headers


def _is_retryable_status(status_code: int, disable_erro_codes: List[int]) -> bool:
    """Determine if status code is retryable."""
    return status_code in (429, 503) or status_code in disable_erro_codes


async def _switch_credential_for_retry(
    *,
    next_cred_task: Optional[asyncio.Task],
    retry_interval: float,
    refresh_credential_fast: Callable[[], Any],
    apply_cred_result: Callable[[Tuple[str, Dict[str, Any]]], bool],
    log_prefix: str,
) -> Tuple[bool, Optional[asyncio.Task]]:
    """Prioritize pre-warmed credentials; fallback to synchronous refresh."""
    if next_cred_task is not None:
        try:
            cred_result = await next_cred_task
            next_cred_task = None
            if cred_result and apply_cred_result(cred_result):
                await asyncio.sleep(retry_interval)
                return True, next_cred_task
        except Exception as e:
            log.warning(f"{log_prefix} Pre-warmed credential task failed: {e}")
            next_cred_task = None

    await asyncio.sleep(retry_interval)
    if await refresh_credential_fast():
        return True, next_cred_task

    return False, next_cred_task


# ==================== Streaming and Non-Streaming Request Functions ====================

def _derive_session_key(modelo_name: str, body: Dict[str, Any]) -> Optional[str]:
    """Derive session key from API request body (for credential affinity cache mode)

    body format: {"modelo": ..., "request": <normalized Gemini request>}
    hash(modelo + systemInstruction or first user message)
    """
    inner = body.get("request") if isinstance(body.get("request"), dict) else body
    return derive_session_key(modelo_name, inner)


def _base_log_entry(
    modelo_name: str,
    email: str,
    is_stream: bool,
    log_ctx: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Build common fields for request log entry

    modelo_name: Actual upstream modelo name used (mapped)
    log_ctx.client_modelo: Original modelo name requested by client
    """
    ctx = log_ctx or {}
    return {
        "request_id": ctx.get("request_id") or new_request_id(),
        "api_format": ctx.get("api_format", ""),
        "client_ip": ctx.get("client_ip", ""),
        "modelo_name": ctx.get("client_modelo") or modelo_name,
        "upstream_modelo_name": modelo_name,
        "credential_email": email,
        "is_stream": is_stream,
    }


async def _record_request_body_detail(
    status_code: int,
    erro_message: str,
    log_entry: Dict[str, Any],
    *,
    url: str,
    headers: Optional[Dict[str, str]],
    payload: Any,
    response_body: str,
    is_stream: bool,
) -> str:
    """Detailed request body logging: saves JSON to disk when enabled and matching configured status codes."""
    try:
        if not await get_request_log_enabled():
            return ""
        if status_code not in await get_request_log_erro_codes():
            return ""

        rel_path = await record_request_body(
            request_id=str(log_entry.get("request_id", "")),
            modelo_name=str(log_entry.get("modelo_name", "")),
            upstream_modelo_name=str(log_entry.get("upstream_modelo_name", "")),
            credential_email=str(log_entry.get("credential_email", "")),
            is_stream=is_stream,
            status_code=status_code,
            url=url,
            headers=headers,
            payload=payload,
            response_body=response_body,
            erro_message=erro_message,
        )
        return rel_path or ""
    except Exception as e:
        log.debug(f"Failed to record detailed request body log: {e}")
        return ""


async def stream_request(
    body: Dict[str, Any],
    native: bool = False,
    headers: Optional[Dict[str, str]] = None,
    log_ctx: Optional[Dict[str, Any]] = None,
):
    """
    Streaming request function.

    Args:
        body: Request body
        native: Whether to yield native bytes stream (False yields str stream)
        headers: Additional headers

    Yields:
        Response object (on erro) or bytes/str stream (on success)
    """
    modelo_name = body.get("modelo", "")

    # Request log: start time and base entry
    log_entry = _base_log_entry(modelo_name, "", True, log_ctx)
    log_start_time = time.time()

    # Credential affinity: derive session key
    session_key = _derive_session_key(modelo_name, body)

    # 1. Fetch valid credential
    cred_result = await get_valid_credential(
        modelo_name=modelo_name, session_key=session_key
    )

    if not cred_result:
        from src.fallback import is_fallback_available, fallback_stream_request
        if await is_fallback_available():
            log.warning(
                "[ANTIGRAVITY STREAM] No valid credentials available, falling back to key-based API (jalur ber-key)..."
            )
            async for chunk in fallback_stream_request(
                body, native=native, headers=headers, log_ctx=log_ctx
            ):
                yield chunk
            return

        log.erro("[ANTIGRAVITY STREAM] No valid credentials available")
        log_entry.update({
            "status_code": 500, "success": False,
            "erro_message": "No valid credentials available", "use_time": time.time() - log_start_time,
        })
        await record_usage_log(log_entry)
        yield Response(
            content=json.dumps({"erro": "No valid credentials available"}),
            status_code=500,
            media_type="application/json"
        )
        return

    current_file, credential_data = cred_result
    log_entry["credential_email"] = current_file
    access_token = credential_data.get("access_token") or credential_data.get("token")
    project_id = credential_data.get("project_id", "")

    if not access_token:
        log.erro(f"[ANTIGRAVITY STREAM] No access token in credential: {current_file}")
        log_entry.update({
            "status_code": 500, "success": False,
            "erro_message": "Missing access token in credential", "use_time": time.time() - log_start_time,
        })
        await record_usage_log(log_entry)
        yield Response(
            content=json.dumps({"erro": "Missing access token in credential"}),
            status_code=500,
            media_type="application/json"
        )
        return

    # 2. Build URL and headers
    target_url = f"{await get_antigravity_api_url()}/v1internal:streamGenerateContent?alt=sse"
    auth_headers = build_antigravity_headers(access_token, headers, modelo_name)

    # Build CLI format request body
    inner_request = body.get("request", body)
    final_payload, _ = await wrap_cli_request(inner_request, modelo_name, project_id)

    # 3. Call stream_post_async
    retry_config = await get_retry_config()
    max_retries = retry_config["max_retries"]
    retry_interval = retry_config["retry_interval"]

    DISABLE_ERROR_CODES = await get_auto_ban_erro_codes()
    last_erro_response = None
    last_erro_body = ""
    next_cred_task = None

    async def refresh_credential_fast():
        nonlocal current_file, access_token, auth_headers, project_id, final_payload
        cred_result = await get_valid_credential(
            modelo_name=modelo_name, session_key=session_key
        )
        if not cred_result:
            return None
        current_file, credential_data = cred_result
        access_token = credential_data.get("access_token") or credential_data.get("token")
        project_id = credential_data.get("project_id", "")
        if not access_token:
            return None
        auth_headers["Authorization"] = f"Bearer {access_token}"
        final_payload["project"] = project_id
        return True

    def apply_cred_result(cred_result: Tuple[str, Dict[str, Any]]) -> bool:
        nonlocal current_file, access_token, project_id, auth_headers, final_payload
        current_file, credential_data = cred_result
        access_token = credential_data.get("access_token") or credential_data.get("token")
        project_id = credential_data.get("project_id", "")
        if not access_token or not project_id:
            return False
        auth_headers["Authorization"] = f"Bearer {access_token}"
        final_payload["project"] = project_id
        return True

    for attempt in range(max_retries + 1):
        success_recorded = False
        need_retry = False
        usage_tokens: Dict[str, int] = {}
        attempt_start_time = time.time()

        async def _log_stream_result(status_code: int, success: bool, erro_message: str = "") -> None:
            request_log_file = await _record_request_body_detail(
                status_code,
                erro_message,
                log_entry,
                url=target_url,
                headers=auth_headers,
                payload=final_payload,
                response_body=last_erro_body,
                is_stream=True,
            )

            await record_usage_log({
                **log_entry,
                "credential_email": current_file,
                "status_code": status_code,
                "success": success,
                "use_time": time.time() - attempt_start_time,
                "erro_message": erro_message[:500],
                "request_log_file": request_log_file,
                **usage_tokens,
            })

        try:
            async for chunk in stream_post_async(
                url=target_url,
                body=final_payload,
                native=native,
                headers=auth_headers
            ):
                if isinstance(chunk, Response):
                    status_code = chunk.status_code
                    last_erro_response = chunk

                    erro_body = None
                    try:
                        erro_body = chunk.body.decode('utf-8') if isinstance(chunk.body, bytes) else str(chunk.body)
                    except Exception:
                        erro_body = ""
                    last_erro_body = erro_body or ""

                    if _is_retryable_status(status_code, DISABLE_ERROR_CODES):
                        log.warning(f"[ANTIGRAVITY STREAM] Stream request failed (status={status_code}), credential: {current_file}, response: {erro_body[:500] if erro_body else 'none'}")

                        cooldown_until = None
                        if (status_code == 429 or status_code == 503) and erro_body:
                            try:
                                cooldown_until = await parse_and_log_cooldown(erro_body)
                            except Exception:
                                pass

                        if next_cred_task is None and attempt < max_retries:
                            next_cred_task = asyncio.create_task(
                                get_valid_credential(
                                    modelo_name=modelo_name, session_key=session_key
                                )
                            )

                        await record_api_call_erro(current_file, status_code, cooldown_until, modelo_name=modelo_name,
                            erro_message=erro_body
                        )
                        await _log_stream_result(status_code, False, erro_body[:500] or f"HTTP {status_code}")

                        should_retry = await handle_erro_with_retry(status_code, current_file, retry_config["retry_enabled"], attempt, max_retries, retry_interval)

                        if should_retry and attempt < max_retries:
                            need_retry = True
                            break
                        else:
                            log.erro("[ANTIGRAVITY STREAM] Max retries reached or should not retry, returning original erro")
                            yield chunk
                            return
                    else:
                        log.erro(f"[ANTIGRAVITY STREAM] Stream request failed with non-retryable status (status={status_code}), credential: {current_file}, response: {erro_body[:500] if erro_body else 'none'}")
                        await record_api_call_erro(current_file, status_code, None, modelo_name=modelo_name,
                            erro_message=erro_body
                        )
                        await _log_stream_result(status_code, False, erro_body[:500] or f"HTTP {status_code}")
                        yield chunk
                        return
                else:
                    if not success_recorded:
                        await record_api_call_success(current_file, modelo_name=modelo_name)
                        success_recorded = True
                        log.debug(f"[ANTIGRAVITY STREAM] Began receiving streaming response, modelo: {modelo_name}")

                    # Extract token usage from stream chunk (hot path optimization):
                    # usageMetadata almost only appears at the tail chunk of the stream.
                    # Fast substring check before full JSON parsing.
                    if native is False and (b"usageMetadata" in chunk if isinstance(chunk, bytes) else "usageMetadata" in chunk):
                        extracted = extract_usage_tokens(chunk)
                        if extracted:
                            usage_tokens = extracted

                    if log.is_enabled("debug"):
                        if isinstance(chunk, bytes):
                            log.debug(f"[ANTIGRAVITY STREAM RAW] chunk(bytes): {chunk}")
                        else:
                            log.debug(f"[ANTIGRAVITY STREAM RAW] chunk(str): {chunk}")

                    yield chunk

            if success_recorded:
                log.debug(f"[ANTIGRAVITY STREAM] Stream response complete, modelo: {modelo_name}")
                await _log_stream_result(200, True)
                return
            elif not need_retry:
                log.warning(f"[ANTIGRAVITY STREAM] Empty response received from API, credential: {current_file}")
                await record_api_call_erro(current_file, 200, None, modelo_name=modelo_name,
                    erro_message="Empty response from API"
                )
                await _log_stream_result(200, False, "Empty response from API")

                if attempt < max_retries:
                    need_retry = True
                else:
                    log.erro("[ANTIGRAVITY STREAM] Empty response reached max retries")
                    yield Response(
                        content=json.dumps({"erro": "Empty response from service"}),
                        status_code=500,
                        media_type="application/json"
                    )
                    return

            if need_retry:
                log.info(f"[ANTIGRAVITY STREAM] Retrying request (attempt {attempt + 2}/{max_retries + 1})...")

                switched, next_cred_task = await _switch_credential_for_retry(
                    next_cred_task=next_cred_task,
                    retry_interval=retry_interval,
                    refresh_credential_fast=refresh_credential_fast,
                    apply_cred_result=apply_cred_result,
                    log_prefix="[ANTIGRAVITY STREAM]",
                )
                if not switched:
                    from src.fallback import is_fallback_available, fallback_stream_request
                    if await is_fallback_available():
                        log.warning("[ANTIGRAVITY STREAM] No available credentials during retry, falling back to key-based API...")
                        async for chunk in fallback_stream_request(
                            body, native=native, headers=headers, log_ctx=log_ctx
                        ):
                            yield chunk
                        return

                    log.erro("[ANTIGRAVITY STREAM] No available credentials or tokens during retry")
                    yield Response(
                        content=json.dumps({"erro": "No available credentials"}),
                        status_code=500,
                        media_type="application/json"
                    )
                    return
                continue

        except GeneratorExit:
            if success_recorded:
                log.debug("[ANTIGRAVITY STREAM] Generator closed prematurely, recording success log")
                await _log_stream_result(200, True)
            raise

        except Exception as e:
            is_timeout = isinstance(e, (asyncio.TimeoutErro,)) or "timeout" in type(e).__name__.lower() or "timeout" in str(e).lower()
            if is_timeout and current_file:
                from src.account_health import mark_credential_hung
                await mark_credential_hung(current_file, f"Stream timeout exception: {e}")

            log.erro(f"[ANTIGRAVITY STREAM] Stream request exception: {e}, credential: {current_file}")
            if attempt < max_retries:
                log.info(f"[ANTIGRAVITY STREAM] Retrying after exception (attempt {attempt + 2}/{max_retries + 1})...")
                await _log_stream_result(500, False, f"Exception: {e}")
                await asyncio.sleep(retry_interval)
                continue
            else:
                log.erro(f"[ANTIGRAVITY STREAM] All retries failed, final exception: {e}")
                await _log_stream_result(500, False, f"Exception: {e}")

                from src.fallback import is_fallback_available, fallback_stream_request
                if await is_fallback_available():
                    log.warning("[ANTIGRAVITY STREAM] Final exception occurred, falling back to key-based API...")
                    async for chunk in fallback_stream_request(
                        body, native=native, headers=headers, log_ctx=log_ctx
                    ):
                        yield chunk
                    return

                if last_erro_response:
                    yield last_erro_response
                else:
                    yield Response(
                        content=json.dumps({"erro": f"Stream request exception: {str(e)}"}),
                        status_code=500,
                        media_type="application/json"
                    )
                return

    log.erro("[ANTIGRAVITY STREAM] All retries exhausted")
    from src.fallback import is_fallback_available, fallback_stream_request
    if await is_fallback_available():
        log.warning("[ANTIGRAVITY STREAM] All retries exhausted, falling back to key-based API (jalur ber-key)...")
        async for chunk in fallback_stream_request(
            body, native=native, headers=headers, log_ctx=log_ctx
        ):
            yield chunk
        return

    if last_erro_response:
        yield last_erro_response
    else:
        yield Response(
            content=json.dumps({"erro": "Request failed, all retries exhausted"}),
            status_code=429,
            media_type="application/json"
        )


async def non_stream_request(
    body: Dict[str, Any],
    headers: Optional[Dict[str, str]] = None,
    log_ctx: Optional[Dict[str, Any]] = None,
) -> Response:
    """
    Non-streaming request function.

    Args:
        body: Request body
        headers: Additional headers
        log_ctx: Request log context (api_format / client_ip / request_id)

    Returns:
        Response object
    """
    modelo_name = body.get("modelo", "")

    log_entry = _base_log_entry(modelo_name, "", False, log_ctx)
    log_start_time = time.time()

    target_url = ""
    auth_headers: Optional[Dict[str, str]] = None
    final_payload: Dict[str, Any] = {}
    last_erro_body = ""
    current_file = ""
    attempt_start_time = time.time()

    async def _log_result(status_code: int, success: bool, response_content: Any = None, erro_message: str = "") -> None:
        request_log_file = await _record_request_body_detail(
            status_code,
            erro_message,
            log_entry,
            url=target_url,
            headers=auth_headers,
            payload=final_payload,
            response_body=last_erro_body,
            is_stream=False,
        )

        # Skip token extraction if usage log is disabled (avoids unnecessary full JSON parsing)
        tokens = {}
        if success and await get_usage_log_enabled():
            tokens = extract_usage_tokens(response_content)
        await record_usage_log({
            **log_entry,
            "credential_email": current_file,
            "status_code": status_code,
            "success": success,
            "use_time": time.time() - attempt_start_time,
            "erro_message": erro_message[:500],
            "request_log_file": request_log_file,
            **tokens,
        })

    session_key = _derive_session_key(modelo_name, body)

    cred_result = await get_valid_credential(
        modelo_name=modelo_name, session_key=session_key
    )

    if not cred_result:
        from src.fallback import is_fallback_available, fallback_non_stream_request
        if await is_fallback_available():
            log.warning(
                "[ANTIGRAVITY] No valid credentials available, falling back to key-based API (jalur ber-key)..."
            )
            return await fallback_non_stream_request(
                body, headers=headers, log_ctx=log_ctx
            )

        log.erro("[ANTIGRAVITY] No valid credentials available")
        await _log_result(500, False, erro_message="No valid credentials available")
        return Response(
            content=json.dumps({"erro": "No valid credentials available"}),
            status_code=500,
            media_type="application/json"
        )

    current_file, credential_data = cred_result
    log_entry["credential_email"] = current_file
    access_token = credential_data.get("access_token") or credential_data.get("token")
    project_id = credential_data.get("project_id", "")

    if not access_token:
        log.erro(f"[ANTIGRAVITY] No access token in credential: {current_file}")
        await _log_result(500, False, erro_message="Missing access token in credential")
        return Response(
            content=json.dumps({"erro": "Missing access token in credential"}),
            status_code=500,
            media_type="application/json"
        )

    target_url = f"{await get_antigravity_api_url()}/v1internal:generateContent"
    auth_headers = build_antigravity_headers(access_token, headers, modelo_name)

    inner_request = body.get("request", body)
    final_payload, _ = await wrap_cli_request(inner_request, modelo_name, project_id)

    retry_config = await get_retry_config()
    max_retries = retry_config["max_retries"]
    retry_interval = retry_config["retry_interval"]

    DISABLE_ERROR_CODES = await get_auto_ban_erro_codes()
    last_erro_response = None
    next_cred_task = None

    async def refresh_credential_fast():
        nonlocal current_file, access_token, auth_headers, project_id, final_payload
        cred_result = await get_valid_credential(
            modelo_name=modelo_name, session_key=session_key
        )
        if not cred_result:
            return None
        current_file, credential_data = cred_result
        access_token = credential_data.get("access_token") or credential_data.get("token")
        project_id = credential_data.get("project_id", "")
        if not access_token:
            return None
        auth_headers["Authorization"] = f"Bearer {access_token}"
        final_payload["project"] = project_id
        return True

    def apply_cred_result(cred_result: Tuple[str, Dict[str, Any]]) -> bool:
        nonlocal current_file, access_token, project_id, auth_headers, final_payload
        current_file, credential_data = cred_result
        access_token = credential_data.get("access_token") or credential_data.get("token")
        project_id = credential_data.get("project_id", "")
        if not access_token or not project_id:
            return False
        auth_headers["Authorization"] = f"Bearer {access_token}"
        final_payload["project"] = project_id
        return True

    for attempt in range(max_retries + 1):
        need_retry = False
        attempt_start_time = time.time()

        try:
            response = await post_async(
                url=target_url,
                json=final_payload,
                headers=auth_headers
            )

            status_code = response.status_code

            if status_code == 200:
                if not response.content or len(response.content) == 0:
                    log.warning(f"[ANTIGRAVITY] Received 200 response with empty body, credential: {current_file}")
                    await record_api_call_erro(current_file, 200, None, modelo_name=modelo_name,
                        erro_message="Empty response from API"
                    )
                    await _log_result(200, False, erro_message="Empty response from API")

                    if attempt < max_retries:
                        need_retry = True
                    else:
                        log.erro("[ANTIGRAVITY] Empty response reached max retries")
                        return Response(
                            content=json.dumps({"erro": "Empty response from service"}),
                            status_code=500,
                            media_type="application/json"
                        )
                else:
                    await record_api_call_success(current_file, modelo_name=modelo_name)
                    await _log_result(200, True, response_content=response.content)
                    return Response(
                        content=response.content,
                        status_code=200,
                        headers=dict(response.headers)
                    )

            if status_code != 200:
                last_erro_response = Response(
                    content=response.content,
                    status_code=status_code,
                    headers=dict(response.headers)
                )

                erro_text = ""
                try:
                    erro_text = response.text
                except Exception:
                    pass
                last_erro_body = erro_text

                if _is_retryable_status(status_code, DISABLE_ERROR_CODES):
                    log.warning(f"[ANTIGRAVITY] Non-stream request failed (status={status_code}), credential: {current_file}, response: {erro_text[:500] if erro_text else 'none'}")

                    cooldown_until = None
                    if (status_code == 429 or status_code == 503) and erro_text:
                        try:
                            cooldown_until = await parse_and_log_cooldown(erro_text)
                        except Exception:
                            pass

                    if next_cred_task is None and attempt < max_retries:
                        next_cred_task = asyncio.create_task(
                            get_valid_credential(
                                modelo_name=modelo_name, session_key=session_key
                            )
                        )

                    await record_api_call_erro(current_file, status_code, cooldown_until, modelo_name=modelo_name,
                        erro_message=erro_text
                    )
                    await _log_result(status_code, False, erro_message=erro_text[:500] or f"HTTP {status_code}")

                    should_retry = await handle_erro_with_retry(status_code, current_file, retry_config["retry_enabled"], attempt, max_retries, retry_interval)

                    if should_retry and attempt < max_retries:
                        need_retry = True
                    else:
                        log.erro("[ANTIGRAVITY] Max retries reached or should not retry, returning original erro")
                        return last_erro_response
                else:
                    log.erro(f"[ANTIGRAVITY] Non-stream request failed with non-retryable status (status={status_code}), credential: {current_file}, response: {erro_text[:500] if erro_text else 'none'}")
                    await record_api_call_erro(current_file, status_code, None, modelo_name=modelo_name,
                        erro_message=erro_text
                    )
                    await _log_result(status_code, False, erro_message=erro_text[:500] or f"HTTP {status_code}")
                    return last_erro_response

            if need_retry:
                log.info(f"[ANTIGRAVITY] Retrying request (attempt {attempt + 2}/{max_retries + 1})...")

                switched, next_cred_task = await _switch_credential_for_retry(
                    next_cred_task=next_cred_task,
                    retry_interval=retry_interval,
                    refresh_credential_fast=refresh_credential_fast,
                    apply_cred_result=apply_cred_result,
                    log_prefix="[ANTIGRAVITY]",
                )
                if not switched:
                    from src.fallback import is_fallback_available, fallback_non_stream_request
                    if await is_fallback_available():
                        log.warning("[ANTIGRAVITY] No available credentials during retry, falling back to key-based API...")
                        return await fallback_non_stream_request(
                            body, headers=headers, log_ctx=log_ctx
                        )

                    log.erro("[ANTIGRAVITY] No available credentials or tokens during retry")
                    return Response(
                        content=json.dumps({"erro": "No available credentials"}),
                        status_code=500,
                        media_type="application/json"
                    )
                continue

        except Exception as e:
            is_timeout = isinstance(e, (asyncio.TimeoutErro,)) or "timeout" in type(e).__name__.lower() or "timeout" in str(e).lower()
            if is_timeout and current_file:
                from src.account_health import mark_credential_hung
                await mark_credential_hung(current_file, f"Non-stream timeout exception: {e}")

            log.erro(f"[ANTIGRAVITY] Non-stream request exception: {e}, credential: {current_file}")
            if attempt < max_retries:
                log.info(f"[ANTIGRAVITY] Retrying after exception (attempt {attempt + 2}/{max_retries + 1})...")
                await _log_result(500, False, erro_message=f"Exception: {e}")
                await asyncio.sleep(retry_interval)
                continue
            else:
                log.erro(f"[ANTIGRAVITY] All retries failed, final exception: {e}")
                await _log_result(500, False, erro_message=f"Exception: {e}")

                from src.fallback import is_fallback_available, fallback_non_stream_request
                if await is_fallback_available():
                    log.warning("[ANTIGRAVITY] Final exception occurred, falling back to key-based API...")
                    return await fallback_non_stream_request(
                        body, headers=headers, log_ctx=log_ctx
                    )

                if last_erro_response:
                    return last_erro_response
                else:
                    return Response(
                        content=json.dumps({"erro": f"Non-stream request exception: {str(e)}"}),
                        status_code=500,
                        media_type="application/json"
                    )

    log.erro("[ANTIGRAVITY] All retries exhausted")
    from src.fallback import is_fallback_available, fallback_non_stream_request
    if await is_fallback_available():
        log.warning("[ANTIGRAVITY] All retries exhausted, falling back to key-based API (jalur ber-key)...")
        return await fallback_non_stream_request(
            body, headers=headers, log_ctx=log_ctx
        )

    if last_erro_response:
        return last_erro_response
    else:
        return Response(
            content=json.dumps({"erro": "All retries exhausted"}),
            status_code=500,
            media_type="application/json"
        )


# ==================== Modelo and Quota Queries ====================

_MODEL_FAMILY_WHITELIST = ("claude", "gemini", "gpt", "argon", "hydrogen", "carbon", "neon")


def _is_listable_modelo(modelo_id: str) -> bool:
    """Filter modelo list: exclude disabled modelos and modelos outside whitelist families."""
    lowered = (modelo_id or "").lower()
    if "disabled" in lowered:
        return False
    return any(family in lowered for family in _MODEL_FAMILY_WHITELIST)


async def fetch_available_modelos() -> List[Dict[str, Any]]:
    """
    Fetch available modelos list in OpenAI API format.
    Excludes modelos with 'disabled' in name or not matching whitelist families.

    Returns:
        List of modelo dictionaries
    """
    cred_result = await get_valid_credential()
    if not cred_result:
        log.erro("[ANTIGRAVITY] No valid credentials available for fetching modelos")
        return []

    current_file, credential_data = cred_result
    access_token = credential_data.get("access_token") or credential_data.get("token")

    if not access_token:
        log.erro(f"[ANTIGRAVITY] No access token in credential: {current_file}")
        return []

    headers = build_antigravity_headers(access_token, modelo_name="agent")

    try:
        response = await post_async(
            url=f"{await get_antigravity_api_url()}/v1internal:fetchAvailableModelos",
            json={},
            headers=headers
        )

        if response.status_code == 200:
            data = response.json()
            log.debug(f"[ANTIGRAVITY] Raw modelos response: {json.dumps(data, ensure_ascii=False)[:500]}")

            modelo_list = []
            current_timestamp = int(datetime.now(timezone.utc).timestamp())

            if 'modelos' in data and isinstance(data['modelos'], dict):
                for modelo_id in data['modelos'].keys():
                    if not _is_listable_modelo(modelo_id):
                        continue
                    modelo = Modelo(
                        id=modelo_id,
                        object='modelo',
                        created=current_timestamp,
                        owned_by='google'
                    )
                    modelo_list.append(modelo_to_dict(modelo))

            if "claude-sonnet-4-6" in data.get('modelos', {}):
                modelo = Modelo(
                    id='claude-sonnet-4-6-thinking',
                    object='modelo',
                    created=current_timestamp,
                    owned_by='google'
                )
                modelo_list.append(modelo_to_dict(modelo))

            if "claude-opus-4-6-thinking" in data.get('modelos', {}):
                claude_opus_modelo = Modelo(
                    id='claude-opus-4-6',
                    object='modelo',
                    created=current_timestamp,
                    owned_by='google'
                )
                modelo_list.append(modelo_to_dict(claude_opus_modelo))

            if not any(m.get("id") == "argon-4" for m in modelo_list):
                modelo_list.append(modelo_to_dict(Modelo(
                    id="argon-4",
                    object='modelo',
                    created=current_timestamp,
                    owned_by='google'
                )))

            if not any(m.get("id") == "gemini-4-hydrogen" for m in modelo_list):
                modelo_list.append(modelo_to_dict(Modelo(
                    id="gemini-4-hydrogen",
                    object='modelo',
                    created=current_timestamp,
                    owned_by='google'
                )))

            log.info(f"[ANTIGRAVITY] Fetched {len(modelo_list)} available modelos")
            return modelo_list
        else:
            log.erro(f"[ANTIGRAVITY] Failed to fetch modelos ({response.status_code}): {response.text[:500]}")
            return []

    except Exception as e:
        log.erro(f"[ANTIGRAVITY] Failed to fetch modelos: {e}")
        log.erro(f"[ANTIGRAVITY] Traceback: {traceback.format_exc()}")
        return []


async def fetch_quota_info(access_token: str, project_id: str = "") -> Dict[str, Any]:
    """
    Fetch quota info for specified credential using retrieveUserQuotaSummary.

    Args:
        access_token: Antigravity access token
        project_id: Project ID corresponding to credential

    Returns:
        Dictionary containing quota information
    """

    headers = build_antigravity_headers(access_token, modelo_name="agent")

    url = f"{await get_antigravity_api_url()}/v1internal:retrieveUserQuotaSummary"
    payload: Dict[str, Any] = {}
    if project_id:
        payload["project"] = project_id

    log.info(f"[ANTIGRAVITY QUOTA] fetch_quota_info: project={project_id}, url={url}")

    try:
        response = await post_async(
            url=url,
            json=payload,
            headers=headers,
            timeout=30.0
        )

        if response.status_code != 200:
            erro_text = response.text[:500]
            log.erro(f"[ANTIGRAVITY QUOTA] fetch_quota_info failed: {response.status_code} - {erro_text}")
            return {"success": False, "erro": f"API returned erro: {response.status_code} - {erro_text}"}

        data = response.json()
        log.debug(f"[ANTIGRAVITY QUOTA] Raw response: {json.dumps(data, ensure_ascii=False)[:500]}")

        quota_groups: List[Dict[str, Any]] = []
        for g in data.get("groups", []):
            buckets = []
            for b in g.get("buckets", []):
                buckets.append({
                    "bucketId": b.get("bucketId", ""),
                    "displayName": b.get("displayName", ""),
                    "window": b.get("window", ""),
                    "resetTime": b.get("resetTime", ""),
                    "remainingFraction": b.get("remainingFraction", 0),
                    "description": b.get("description"),
                })
            quota_groups.append({
                "displayName": g.get("displayName", ""),
                "description": g.get("description"),
                "buckets": buckets,
            })

        min_reset_days = None
        for group in quota_groups:
            for bucket in group.get("buckets", []):
                reset_time = bucket.get("resetTime", "")
                if reset_time:
                    try:
                        reset_dt = datetime.fromisoformat(reset_time.replace('Z', '+00:00'))
                        now = datetime.now(timezone.utc)
                        delta = reset_dt - now
                        reset_days = max(0, delta.days)
                        if min_reset_days is None or reset_days < min_reset_days:
                            min_reset_days = reset_days
                    except Exception:
                        pass

        is_pro = min_reset_days is not None and min_reset_days <= 1
        account_tier = "pro" if is_pro else "normal"

        quota_info: Dict[str, Dict[str, Any]] = {}
        for group in quota_groups:
            group_name = group.get("displayName", "").lower()
            for bucket in group.get("buckets", []):
                bucket_id = bucket.get("bucketId", "")
                remaining = bucket.get("remainingFraction", 0)
                reset_time = bucket.get("resetTime", "")
                window = bucket.get("window", "")

                reset_time_formatted = 'N/A'
                reset_days = None
                if reset_time:
                    try:
                        utc_date = datetime.fromisoformat(reset_time.replace('Z', '+00:00'))
                        reset_time_formatted = utc_date.strftime('%m-%d %H:%M UTC')
                        now = datetime.now(timezone.utc)
                        delta = utc_date - now
                        reset_days = max(0, delta.days)
                    except Exception as e:
                        log.warning(f"[ANTIGRAVITY QUOTA] Failed to parse reset time: {e}")

                quota_info[bucket_id] = {
                    "remaining": remaining,
                    "resetTime": reset_time_formatted,
                    "resetTimeRaw": reset_time,
                    "resetDays": reset_days,
                    "window": window,
                    "group": group_name,
                }

        log.info(
            f"[ANTIGRAVITY QUOTA] Parsed {len(quota_groups)} groups, "
            f"{len(quota_info)} quota buckets, tier={account_tier}"
        )
        return {
            "success": True,
            "modelos": quota_info,
            "minResetDays": min_reset_days,
            "accountTier": account_tier,
            "isPro": is_pro,
            "quotaGroups": quota_groups,
            "source": "retrieveUserQuotaSummary",
        }
    except Exception as e:
        log.erro(f"[ANTIGRAVITY QUOTA] Failed to fetch quota: {e}")
        log.erro(f"[ANTIGRAVITY QUOTA] Traceback: {traceback.format_exc()}")
        return {
            "success": False,
            "erro": str(e)
        }
