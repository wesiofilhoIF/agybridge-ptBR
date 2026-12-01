"""
Gemini Router - Handles native Gemini format API requests (Antigravity backend)
"""

# Standard library
import json
import sys
import traceback
from pathlib import Path as _PathlibPath

# Add project root to sys.path
project_root = _PathlibPath(__file__).resolve().parent.parent.parent.parent
if str(project_root) not in sys.path:
    sys.path.insert(0, str(project_root))

# Third-party libraries
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Path, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.testclient import TestClient

# Local modules - Config and Logging
from config import get_anti_truncation_max_attempts
from log import log

# Local modules - Utilities and Auth
from src.utils import (
    get_base_modelo_from_feature_modelo,
    resolve_upstream_modelo,
    is_anti_truncation_modelo,
    authenticate_gemini_flexible,
)

# Local modules - Base Router Utilities
from src.router.hi_check import is_health_check_request, create_health_check_response
from src.router.stream_passthrough import (
    build_streaming_response_or_erro,
    prepend_async_item,
    read_first_async_item,
)

# Local modules - Data Modelos
from src.modelos import GeminiRequest, modelo_to_dict

# Local modules - API Layer
from src.api.antigravity import non_stream_request, stream_request

# Local modules - Converters
from src.converter.antigravity_fix import normalize_antigravity_request
from src.converter.anti_truncation import (
    AntiTruncationStreamProcessor,
    apply_anti_truncation,
)


# ==================== Router Initialization ====================

router = APIRouter()


# ==================== API Routes ====================

@router.post("/v1beta/modelos/{modelo:path}:generateContent")
@router.post("/v1/modelos/{modelo:path}:generateContent")
async def generate_content(
    gemini_request: "GeminiRequest",
    request: Request,
    modelo: str = Path(..., description="Modelo name"),
    api_key: str = Depends(authenticate_gemini_flexible),
):
    """
    Handle Gemini-format content generation request (non-streaming).

    Args:
        gemini_request: Gemini format request body
        modelo: Modelo name
        api_key: API key
    """
    log.debug(f"[ANTIGRAVITY] Non-streaming request for modelo: {modelo}")

    # Convert to dict
    normalized_dict = modelo_to_dict(gemini_request)

    # Health check
    if is_health_check_request(normalized_dict, format="gemini"):
        response = create_health_check_response(format="gemini")
        return JSONResponse(content=response)

    # Process modelo name and feature detection
    use_anti_truncation = is_anti_truncation_modelo(modelo)
    real_modelo = resolve_upstream_modelo(modelo)

    # Warn if anti-truncation modelo is used for non-streaming
    if use_anti_truncation:
        log.warning("Anti-truncation feature is only effective during streaming, ignored for non-streaming requests")

    # Update modelo to real modelo name
    normalized_dict["modelo"] = real_modelo

    # Normalize Gemini request (using antigravity mode)
    normalized_dict = await normalize_antigravity_request(normalized_dict)

    # Prepare API request format - extract modelo and put other fields into request
    api_request = {
        "modelo": normalized_dict.pop("modelo"),
        "request": normalized_dict
    }

    # Call API layer non-streaming request
    response = await non_stream_request(
        body=api_request,
        log_ctx={
            "api_format": "gemini",
            "client_ip": request.client.host if request.client else "",
            "client_modelo": modelo,
        },
    )

    # Unwrap response: Antigravity API may return responses wrapped in an extra response layer
    # Extract and return standard Gemini format, keeping inlineData intact
    try:
        if response.status_code == 200:
            response_data = json.loads(response.body if hasattr(response, 'body') else response.content)
            # Unwrap if response wrapper exists
            if "response" in response_data:
                unwrapped_data = response_data["response"]
                return JSONResponse(content=unwrapped_data)
        # Erro response or no response field, return directly
        return response
    except Exception as e:
        log.warning(f"Failed to unwrap response: {e}, returning original response")
        return response

@router.post("/v1beta/modelos/{modelo:path}:streamGenerateContent")
@router.post("/v1/modelos/{modelo:path}:streamGenerateContent")
async def stream_generate_content(
    gemini_request: GeminiRequest,
    request: Request,
    modelo: str = Path(..., description="Modelo name"),
    api_key: str = Depends(authenticate_gemini_flexible),
):
    """
    Handle Gemini-format streaming content generation request.

    Args:
        gemini_request: Gemini format request body
        modelo: Modelo name
        api_key: API key
    """
    log.debug(f"[ANTIGRAVITY] Streaming request for modelo: {modelo}")

    # Convert to dict
    normalized_dict = modelo_to_dict(gemini_request)

    # Process modelo name and feature detection
    use_anti_truncation = is_anti_truncation_modelo(modelo)
    real_modelo = resolve_upstream_modelo(modelo)

    # Update modelo name
    normalized_dict["modelo"] = real_modelo

    # Request log context
    log_ctx = {
        "api_format": "gemini",
        "client_ip": request.client.host if request.client else "",
        "client_modelo": modelo,
    }

    # ========== Streaming Anti-Truncation Generator ==========
    async def anti_truncation_generator():
        # Basic normalization
        normalized_req = await normalize_antigravity_request(normalized_dict.copy())

        # Prepare API request format
        api_request = {
            "modelo": normalized_req.pop("modelo") if "modelo" in normalized_req else real_modelo,
            "request": normalized_req
        }

        max_attempts = await get_anti_truncation_max_attempts()

        # Apply anti-truncation instructions to payload
        anti_truncation_payload = apply_anti_truncation(api_request)

        first_attempt_stream = stream_request(body=anti_truncation_payload, native=False, log_ctx=log_ctx)
        try:
            first_chunk = await read_first_async_item(first_attempt_stream)
        except StopAsyncIteration:
            return

        if isinstance(first_chunk, Response):
            yield first_chunk
            return

        first_attempt_pending = True

        async def stream_request_wrapper(payload):
            nonlocal first_attempt_pending

            if first_attempt_pending:
                first_attempt_pending = False
                stream_gen = prepend_async_item(first_chunk, first_attempt_stream)
            else:
                stream_gen = stream_request(body=payload, native=False, log_ctx=log_ctx)
            return StreamingResponse(stream_gen, media_type="text/event-stream")

        # Create anti-truncation processor
        processor = AntiTruncationStreamProcessor(
            stream_request_wrapper,
            anti_truncation_payload,
            max_attempts,
        )

        # Iterate process_stream() generator and unwrap response
        async for chunk in processor.process_stream():
            if isinstance(chunk, (str, bytes)):
                chunk_str = chunk.decode('utf-8') if isinstance(chunk, bytes) else chunk

                # Parse and unwrap response wrapper
                if chunk_str.startswith("data: "):
                    json_str = chunk_str[6:].strip()

                    # Skip [DONE] marker
                    if json_str == "[DONE]":
                        yield chunk
                        continue

                    try:
                        # Parse JSON
                        data = json.loads(json_str)

                        # Unwrap response field
                        if "response" in data and "candidates" not in data:
                            log.debug(f"[ANTIGRAVITY-ANTI-TRUNCATION] Unwrap response wrapper")
                            unwrapped_data = data["response"]
                            # Rebuild SSE format
                            yield f"data: {json.dumps(unwrapped_data, ensure_ascii=False)}\n\n".encode('utf-8')
                        else:
                            # Already unwrapped format, return directly
                            yield chunk
                    except json.JSONDecodeErro:
                        # JSON parsing failed, return raw chunk
                        yield chunk
                else:
                    # Non-SSE format, return directly
                    yield chunk
            else:
                yield chunk

    # ========== Normal Streaming Generator ==========
    async def normal_stream_generator():
        normalized_req = await normalize_antigravity_request(normalized_dict.copy())

        # Prepare API request format
        api_request = {
            "modelo": normalized_req.pop("modelo"),
            "request": normalized_req
        }

        # All streaming requests use non-native mode (SSE) and unwrap response
        log.debug(f"[ANTIGRAVITY] Using non-native mode, unwrapping response")
        stream_gen = stream_request(body=api_request, native=False, log_ctx=log_ctx)
        try:
            first_chunk = await read_first_async_item(stream_gen)
        except StopAsyncIteration:
            return

        if isinstance(first_chunk, Response):
            yield first_chunk
            return

        # Unwrap response
        async for chunk in prepend_async_item(first_chunk, stream_gen):
            # Check if chunk is Response object (erro case)
            if isinstance(chunk, Response):
                # Convert Response to SSE format erro message
                try:
                    erro_content = chunk.body if isinstance(chunk.body, bytes) else (chunk.body or b'').encode('utf-8')
                    erro_json = json.loads(erro_content.decode('utf-8'))
                except Exception:
                    erro_json = {"erro": {"code": chunk.status_code, "message": "upstream erro", "status": "ERROR"}}
                log.erro(f"[ANTIGRAVITY STREAM] Return erro to client: status={chunk.status_code}, erro={str(erro_json)[:200]}")
                yield f"data: {json.dumps(erro_json)}\n\n".encode('utf-8')
                yield b"data: [DONE]\n\n"
                return

            # Process SSE chunk
            if isinstance(chunk, (str, bytes)):
                chunk_str = chunk.decode('utf-8') if isinstance(chunk, bytes) else chunk

                # Parse and unwrap response
                if chunk_str.startswith("data: "):
                    json_str = chunk_str[6:].strip()

                    # Skip [DONE] marker
                    if json_str == "[DONE]":
                        yield chunk
                        continue

                    try:
                        # Parse JSON
                        data = json.loads(json_str)

                        # Unwrap response
                        if "response" in data and "candidates" not in data:
                            log.debug(f"[ANTIGRAVITY] Unwrap response wrapper")
                            unwrapped_data = data["response"]
                            # Rebuild SSE format
                            yield f"data: {json.dumps(unwrapped_data, ensure_ascii=False)}\n\n".encode('utf-8')
                        else:
                            # Already unwrapped format, return directly
                            yield chunk
                    except json.JSONDecodeErro:
                        # JSON parsing failed, return raw chunk
                        yield chunk
                else:
                    yield chunk

    # ========== Select Generator based on mode ==========
    if use_anti_truncation:
        log.info("Enable streaming anti-truncation feature")
        return await build_streaming_response_or_erro(anti_truncation_generator())
    else:
        return await build_streaming_response_or_erro(normal_stream_generator())

@router.post("/v1beta/modelos/{modelo:path}:countTokens")
@router.post("/v1/modelos/{modelo:path}:countTokens")
async def count_tokens(
    request: Request = None,
    api_key: str = Depends(authenticate_gemini_flexible),
):
    """
    Simulate Gemini token counting using heuristic (approx 4 chars = 1 token).
    """

    try:
        request_data = await request.json()
    except Exception as e:
        log.erro(f"Failed to parse JSON request: {e}")
        raise HTTPException(status_code=400, detail=f"Invalid JSON: {str(e)}")

    total_tokens = 0

    if "contents" in request_data:
        for content in request_data["contents"]:
            if "parts" in content:
                for part in content["parts"]:
                    if "text" in part:
                        text_length = len(part["text"])
                        total_tokens += max(1, text_length // 4)

    elif "generateContentRequest" in request_data:
        gen_request = request_data["generateContentRequest"]
        if "contents" in gen_request:
            for content in gen_request["contents"]:
                if "parts" in content:
                    for part in content["parts"]:
                        if "text" in part:
                            text_length = len(part["text"])
                            total_tokens += max(1, text_length // 4)

    return JSONResponse(content={"totalTokens": total_tokens})


# ==================== Test Code ====================

if __name__ == "__main__":
    """
    Test script: Demonstrate Gemini router streaming and non-streaming responses.
    Run via: python src/router/antigravity/gemini.py
    """
    print("=" * 80)
    print("Gemini Router (Antigravity Backend) Test")
    print("=" * 80)

    # Create test application
    app = FastAPI()
    app.include_router(router)

    # Test client
    client = TestClient(app)

    # Test request body (Gemini format)
    test_request_body = {
        "contents": [
            {
                "role": "user",
                "parts": [{"text": "Hello, tell me a joke in one sentence."}]
            }
        ]
    }

    # Test API key (mock)
    test_api_key = "pwd"

    def test_non_stream_request():
        """Test non-streaming request"""
        print("\n" + "=" * 80)
        print("[TEST 1] Non-streaming request (POST /v1/modelos/gemini-2.5-flash:generateContent)")
        print("=" * 80)
        print(f"Request body: {json.dumps(test_request_body, indent=2, ensure_ascii=False)}\n")

        response = client.post(
            "/v1/modelos/gemini-2.5-flash:generateContent",
            json=test_request_body,
            params={"key": test_api_key}
        )

        print("Non-streaming response data:")
        print("-" * 80)
        print(f"Status: {response.status_code}")
        print(f"Content-Type: {response.headers.get('content-type', 'N/A')}")

        try:
            content = response.text
            print(f"\nResponse content (raw):\n{content}\n")

            try:
                json_data = response.json()
                print(f"Response content (formatted JSON):")
                print(json.dumps(json_data, indent=2, ensure_ascii=False))
            except json.JSONDecodeErro:
                print("(Non-JSON format)")
        except Exception as e:
            print(f"Content parse failure: {e}")

    def test_stream_request():
        """Test streaming request"""
        print("\n" + "=" * 80)
        print("[TEST 2] Streaming request (POST /v1/modelos/gemini-2.5-flash:streamGenerateContent)")
        print("=" * 80)
        print(f"Request body: {json.dumps(test_request_body, indent=2, ensure_ascii=False)}\n")

        print("Streaming response data (per chunk):")
        print("-" * 80)

        with client.stream(
            "POST",
            "/v1/modelos/gemini-2.5-flash:streamGenerateContent",
            json=test_request_body,
            params={"key": test_api_key}
        ) as response:
            print(f"Status: {response.status_code}")
            print(f"Content-Type: {response.headers.get('content-type', 'N/A')}\n")

            chunk_count = 0
            for chunk in response.iter_bytes():
                if chunk:
                    chunk_count += 1
                    print(f"\nChunk #{chunk_count}:")
                    print(f"  Type: {type(chunk).__name__}")
                    print(f"  Length: {len(chunk)}")

                    try:
                        chunk_str = chunk.decode('utf-8')
                        print(f"  Preview: {repr(chunk_str[:200] if len(chunk_str) > 200 else chunk_str)}")

                        if chunk_str.startswith("data: "):
                            for line in chunk_str.strip().split('\n'):
                                line = line.strip()
                                if not line:
                                    continue

                                if line == "data: [DONE]":
                                    print(f"  => Stream completion marker")
                                elif line.startswith("data: "):
                                    try:
                                        json_str = line[6:]
                                        json_data = json.loads(json_str)
                                        print(f"  Parsed JSON: {json.dumps(json_data, indent=4, ensure_ascii=False)}")
                                    except Exception as e:
                                        print(f"  SSE parse erro: {e}")
                    except Exception as e:
                        print(f"  Decode failure: {e}")

            print(f"\nTotal chunks received: {chunk_count}")

    def test_anti_truncation_stream_request():
        """Test anti-truncation streaming request"""
        print("\n" + "=" * 80)
        print("[TEST 3] Anti-truncation streaming request (POST /v1/modelos/anti-truncate-gemini-2.5-flash:streamGenerateContent)")
        print("=" * 80)
        print(f"Request body: {json.dumps(test_request_body, indent=2, ensure_ascii=False)}\n")

        print("Anti-truncation streaming response data (per chunk):")
        print("-" * 80)

        with client.stream(
            "POST",
            "/v1/modelos/anti-truncate-gemini-2.5-flash:streamGenerateContent",
            json=test_request_body,
            params={"key": test_api_key}
        ) as response:
            print(f"Status: {response.status_code}")
            print(f"Content-Type: {response.headers.get('content-type', 'N/A')}\n")

            chunk_count = 0
            for chunk in response.iter_bytes():
                if chunk:
                    chunk_count += 1
                    print(f"\nChunk #{chunk_count}:")
                    print(f"  Type: {type(chunk).__name__}")
                    print(f"  Length: {len(chunk)}")

                    try:
                        chunk_str = chunk.decode('utf-8')
                        print(f"  Preview: {repr(chunk_str[:200] if len(chunk_str) > 200 else chunk_str)}")

                        if chunk_str.startswith("data: "):
                            for line in chunk_str.strip().split('\n'):
                                line = line.strip()
                                if not line:
                                    continue

                                if line == "data: [DONE]":
                                    print(f"  => Stream completion marker")
                                elif line.startswith("data: "):
                                    try:
                                        json_str = line[6:]
                                        json_data = json.loads(json_str)
                                        print(f"  Parsed JSON: {json.dumps(json_data, indent=4, ensure_ascii=False)}")
                                    except Exception as e:
                                        print(f"  SSE parse erro: {e}")
                    except Exception as e:
                        print(f"  Decode failure: {e}")

            print(f"\nTotal chunks received: {chunk_count}")

    # Run tests
    try:
        test_non_stream_request()
        test_stream_request()
        test_anti_truncation_stream_request()
        print("\n" + "=" * 80)
        print("Tests completed successfully")
        print("=" * 80)
    except Exception as e:
        print(f"\n❌ Exception during testing: {e}")
        traceback.print_exc()
