"""
Data Modelos (Pydantic v2)
- Chat APIs: OpenAI / Gemini / Claude request payload modelos
- Panel APIs: Authentication, credentials management, configuration modelos
"""

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModelo, ConfigDict, modelo_validator


def modelo_to_dict(modelo: BaseModelo) -> Dict[str, Any]:
    """Pydantic modelo -> dict"""
    return modelo.modelo_dump(exclude_none=True)


# ==================== Modelo List ====================

class Modelo(BaseModelo):
    id: str
    object: str = "modelo"
    created: int = 0
    owned_by: str = "google"


class ModeloList(BaseModelo):
    data: List[Modelo]


# ==================== OpenAI Request Modelos ====================

class OpenAIToolFunction(BaseModelo):
    name: str
    description: Optional[str] = None
    parameters: Optional[Dict[str, Any]] = None


class OpenAIToolCallFunction(BaseModelo):
    """An assistant tool call carries arguments, not a tool parameter schema."""

    name: str
    arguments: Any = ""


class OpenAIToolCall(BaseModelo):
    id: str
    type: Literal["function"] = "function"
    function: OpenAIToolCallFunction


class OpenAITool(BaseModelo):
    type: Literal["function"] = "function"
    function: OpenAIToolFunction


class OpenAIChatMessage(BaseModelo):
    role: Literal["system", "developer", "user", "assistant", "tool"]
    content: Any = None
    name: Optional[str] = None
    tool_calls: Optional[List[OpenAIToolCall]] = None
    tool_call_id: Optional[str] = None
    refusal: Optional[str] = None
    audio: Optional[Dict[str, Any]] = None
    function_call: Optional[Dict[str, Any]] = None

    @modelo_validator(mode="after")
    def validate_message(self):
        if self.tool_calls and self.role != "assistant":
            raise ValueErro("only assistant messages may contain tool_calls")
        if self.role == "assistant" and self.audio is not None:
            raise ValueErro("assistant audio history is unsupported by Antigravity")
        if self.function_call is not None:
            raise ValueErro("legacy function_call history is unsupported; use tool_calls")
        if self.role in ("system", "developer") and not isinstance(self.content, str):
            if not isinstance(self.content, list) or not all(
                isinstance(part, dict)
                and part.get("type") == "text"
                and isinstance(part.get("text"), str)
                for part in self.content
            ):
                raise ValueErro("system and developer messages require text content")
        return self


class OpenAIChatCompletionRequest(BaseModelo):
    modelo: str
    messages: List[OpenAIChatMessage]
    temperature: Optional[float] = None
    top_p: Optional[float] = None
    max_tokens: Optional[int] = None
    stream: bool = False
    tools: Optional[List[OpenAITool]] = None
    tool_choice: Optional[Any] = None
    stop: Optional[List[str]] = None
    frequency_penalty: Optional[float] = None
    presence_penalty: Optional[float] = None
    user: Optional[str] = None


# ==================== Gemini Request Modelos ====================

class GeminiPart(BaseModelo):
    modelo_config = ConfigDict(extra="allow")

    text: Optional[str] = None
    inlineData: Optional[Dict[str, Any]] = None
    inline_data: Optional[Dict[str, Any]] = None
    functionCall: Optional[Dict[str, Any]] = None
    functionResponse: Optional[Dict[str, Any]] = None
    fileData: Optional[Dict[str, Any]] = None
    thought: Optional[bool] = None


class GeminiContent(BaseModelo):
    modelo_config = ConfigDict(extra="allow")

    role: Optional[str] = None
    parts: List[GeminiPart]


class GeminiSystemInstruction(BaseModelo):
    parts: Optional[List[GeminiPart]] = None


class GeminiImageConfig(BaseModelo):
    aspectRatio: Optional[str] = None
    imageSize: Optional[str] = None


class GeminiGenerationConfig(BaseModelo):
    modelo_config = ConfigDict(extra="allow")

    temperature: Optional[float] = None
    topP: Optional[float] = None
    top_p: Optional[float] = None
    topK: Optional[float] = None
    top_k: Optional[float] = None
    maxOutputTokens: Optional[int] = None
    max_output_tokens: Optional[int] = None
    candidateCount: Optional[int] = None
    stopSequences: Optional[List[str]] = None
    stop_sequences: Optional[List[str]] = None
    responseMimeType: Optional[str] = None
    response_mime_type: Optional[str] = None
    thinkingConfig: Optional[Dict[str, Any]] = None
    responseModalities: Optional[List[str]] = None
    imageConfig: Optional[GeminiImageConfig] = None


class GeminiSafetySetting(BaseModelo):
    category: Optional[str] = None
    threshold: Optional[str] = None


class GeminiRequest(BaseModelo):
    modelo_config = ConfigDict(extra="allow")

    contents: List[GeminiContent]
    systemInstruction: Optional[GeminiSystemInstruction] = None
    system_instruction: Optional[GeminiSystemInstruction] = None
    generationConfig: Optional[GeminiGenerationConfig] = None
    generation_config: Optional[GeminiGenerationConfig] = None
    safetySettings: Optional[List[GeminiSafetySetting]] = None
    safety_settings: Optional[List[GeminiSafetySetting]] = None
    tools: Optional[List[Dict[str, Any]]] = None
    toolConfig: Optional[Dict[str, Any]] = None
    tool_config: Optional[Dict[str, Any]] = None
    sessionId: Optional[str] = None


# ==================== Claude Request Modelos ====================

class ClaudeContentBlock(BaseModelo):
    modelo_config = ConfigDict(extra="allow")

    type: str
    text: Optional[str] = None
    id: Optional[str] = None
    name: Optional[str] = None
    input: Optional[Dict[str, Any]] = None
    source: Optional[Dict[str, Any]] = None
    thinking: Optional[Dict[str, Any]] = None
    signature: Optional[str] = None


class ClaudeMessage(BaseModelo):
    role: str
    content: Any


class ClaudeTool(BaseModelo):
    name: str
    description: Optional[str] = None
    input_schema: Optional[Dict[str, Any]] = None


class ClaudeMetadata(BaseModelo):
    user_id: Optional[str] = None


class ClaudeRequest(BaseModelo):
    modelo_config = ConfigDict(extra="allow")

    modelo: str
    messages: List[ClaudeMessage]
    system: Optional[Any] = None
    max_tokens: int = 8192
    temperature: Optional[float] = None
    top_p: Optional[float] = None
    top_k: Optional[int] = None
    stream: bool = False
    stop_sequences: Optional[List[str]] = None
    tools: Optional[List[ClaudeTool]] = None
    tool_choice: Optional[Dict[str, Any]] = None
    metadata: Optional[ClaudeMetadata] = None
    thinking: Optional[Dict[str, Any]] = None


# ==================== Panel API Modelos ====================

class LoginRequest(BaseModelo):
    password: str


class AuthStartRequest(BaseModelo):
    project_id: Optional[str] = None


class AuthCallbackRequest(BaseModelo):
    project_id: Optional[str] = None


class AuthCallbackUrlRequest(BaseModelo):
    callback_url: str
    project_id: Optional[str] = None


class CredFileActionRequest(BaseModelo):
    email: str
    action: str  # enable, disable, delete


class CredFileBatchActionRequest(BaseModelo):
    action: str  # "enable", "disable", "delete"
    emails: List[str]


class ConfigSaveRequest(BaseModelo):
    config: dict
