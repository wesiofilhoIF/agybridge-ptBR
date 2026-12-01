import asyncio

import src.converter.antigravity_fix as antigravity_fix


def _normalize(monkeypatch, request):
    async def no_rewrite_rules():
        return False, []

    async def no_sensitive_words():
        return False, []

    async def no_returned_thoughts():
        return False

    monkeypatch.setattr(antigravity_fix, "get_model_rewrite_filter", no_rewrite_rules)
    monkeypatch.setattr(antigravity_fix, "get_sensitive_word_filter", no_sensitive_words)
    monkeypatch.setattr(antigravity_fix, "get_return_thoughts_to_frontend", no_returned_thoughts)
    return asyncio.run(antigravity_fix.normalize_antigravity_request(request))


def test_normalizer_preserves_lower_client_output_limit(monkeypatch):
    request = {
        "model": "gemini-4-hydrogen-high",
        "contents": [{"role": "user", "parts": [{"text": "OK"}]}],
        "generationConfig": {"maxOutputTokens": 2048},
    }

    result = _normalize(monkeypatch, request)

    assert result["generationConfig"]["maxOutputTokens"] == 2048


def test_normalizer_uses_bounded_default_when_client_omits_output_limit(monkeypatch):
    request = {
        "model": "gemini-4-hydrogen-high",
        "contents": [{"role": "user", "parts": [{"text": "OK"}]}],
    }

    result = _normalize(monkeypatch, request)

    assert result["generationConfig"]["maxOutputTokens"] == antigravity_fix.DEFAULT_OUTPUT_TOKENS


def test_normalizer_caps_output_limit_at_gateway_maximum(monkeypatch):
    request = {
        "model": "gemini-4-hydrogen-high",
        "contents": [{"role": "user", "parts": [{"text": "OK"}]}],
        "generationConfig": {"maxOutputTokens": antigravity_fix.MAX_OUTPUT_TOKENS + 1},
    }

    result = _normalize(monkeypatch, request)

    assert result["generationConfig"]["maxOutputTokens"] == antigravity_fix.MAX_OUTPUT_TOKENS
