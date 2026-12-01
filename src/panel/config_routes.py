"""
Configuration Route Module - Handles /config/* HTTP requests
"""

import re

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse

import config
from log import log
from src.models import ConfigSaveRequest
from src.storage.database import get_database
from src.utils import verify_panel_token
from .utils import get_env_locked_keys


router = APIRouter(prefix="/config", tags=["config"])


@router.get("/get")
async def get_config(token: str = Depends(verify_panel_token)):
    """Retrieve current runtime configuration merging database and environment overrides."""
    try:
        current_config = {}

        current_config["credentials_dir"] = await config.get_credentials_dir()
        current_config["proxy"] = await config.get_proxy_config() or ""

        current_config["oauth_proxy_url"] = await config.get_oauth_proxy_url()
        current_config["googleapis_proxy_url"] = await config.get_googleapis_proxy_url()
        current_config["antigravity_api_url"] = await config.get_antigravity_api_url()

        current_config["auto_ban_enabled"] = await config.get_auto_ban_enabled()
        current_config["auto_ban_error_codes"] = await config.get_auto_ban_error_codes()

        current_config["retry_429_max_retries"] = await config.get_retry_429_max_retries()
        current_config["retry_429_enabled"] = await config.get_retry_429_enabled()
        current_config["retry_429_interval"] = await config.get_retry_429_interval()
        current_config["anti_truncation_max_attempts"] = await config.get_anti_truncation_max_attempts()

        current_config["return_thoughts_to_frontend"] = await config.get_return_thoughts_to_frontend()

        current_config["sensitive_words_enabled"] = await config.get_sensitive_words_enabled()
        current_config["sensitive_words"] = await config.get_sensitive_words()

        current_config["ip_whitelist_enabled"] = await config.get_ip_whitelist_enabled()
        current_config["ip_whitelist"] = await config.get_ip_whitelist()

        current_config["model_rewrite_enabled"] = await config.get_model_rewrite_enabled()
        current_config["model_rewrite_rules"] = await config.get_model_rewrite_rules_config()

        current_config["usage_log_enabled"] = await config.get_usage_log_enabled()

        current_config["request_log_enabled"] = await config.get_request_log_enabled()
        current_config["request_log_error_codes"] = await config.get_request_log_error_codes()

        current_config["credential_select_mode"] = await config.get_credential_select_mode()

        current_config["host"] = await config.get_server_host()
        current_config["port"] = await config.get_server_port()
        current_config["api_password"] = await config.get_api_password()
        current_config["panel_password"] = await config.get_panel_password()

        database = await get_database()
        storage_config = await database.get_all_config()

        env_locked_keys = get_env_locked_keys()

        for key, value in storage_config.items():
            if key not in env_locked_keys:
                current_config[key] = value

        return JSONResponse(content={"config": current_config, "env_locked": list(env_locked_keys)})

    except Exception as e:
        log.error(f"Failed to retrieve configuration: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/save")
async def save_config(request: ConfigSaveRequest, token: str = Depends(verify_panel_token)):
    """Validate and persist modified configuration keys into the database."""
    try:
        new_config = request.config
        log.debug(f"Configuration payload keys: {list(new_config.keys())}")

        if "retry_429_max_retries" in new_config:
            if (
                not isinstance(new_config["retry_429_max_retries"], int)
                or new_config["retry_429_max_retries"] < 0
            ):
                raise HTTPException(status_code=400, detail="O número máximo de tentativas para 429 deve ser um inteiro >= 0")

        if "retry_429_enabled" in new_config:
            if not isinstance(new_config["retry_429_enabled"], bool):
                raise HTTPException(status_code=400, detail="A configuração de novas tentativas para 429 deve ser um valor booleano")

        if "retry_429_interval" in new_config:
            try:
                interval = float(new_config["retry_429_interval"])
                if interval < 0 or interval > 3600:
                    raise HTTPException(status_code=400, detail="O intervalo de novas tentativas para 429 deve estar entre 0 e 3600 segundos")
            except (ValueError, TypeError):
                raise HTTPException(status_code=400, detail="O intervalo de novas tentativas para 429 deve ser um número válido")

        if "anti_truncation_max_attempts" in new_config:
            if (
                not isinstance(new_config["anti_truncation_max_attempts"], int)
                or new_config["anti_truncation_max_attempts"] < 1
                or new_config["anti_truncation_max_attempts"] > 10
            ):
                raise HTTPException(
                    status_code=400, detail="O número máximo de tentativas anti-truncamento deve ser um inteiro entre 1 e 10"
                )

        if "return_thoughts_to_frontend" in new_config:
            if not isinstance(new_config["return_thoughts_to_frontend"], bool):
                raise HTTPException(status_code=400, detail="A configuração de tokens de raciocínio deve ser booleana")

        if "sensitive_words_enabled" in new_config:
            if not isinstance(new_config["sensitive_words_enabled"], bool):
                raise HTTPException(status_code=400, detail="A configuração do filtro de palavras sensíveis deve ser booleana")

        if "sensitive_words" in new_config:
            words = new_config["sensitive_words"]
            if not isinstance(words, list):
                raise HTTPException(status_code=400, detail="A lista de palavras sensíveis deve ser uma lista")

            cleaned_words = []
            for word in words:
                if not isinstance(word, str):
                    raise HTTPException(status_code=400, detail=f"A palavra sensível deve ser um texto: {word!r}")
                word = word.strip()
                if not word:
                    continue
                try:
                    re.compile(re.escape(word), re.IGNORECASE | re.UNICODE)
                except re.error:
                    raise HTTPException(status_code=400, detail=f"Palavra sensível inválida: {word!r}")
                cleaned_words.append(word)
            new_config["sensitive_words"] = cleaned_words

        if "ip_whitelist_enabled" in new_config:
            if not isinstance(new_config["ip_whitelist_enabled"], bool):
                raise HTTPException(status_code=400, detail="A configuração da lista de permissões de IP deve ser booleana")

        if "ip_whitelist" in new_config:
            entries = new_config["ip_whitelist"]
            if not isinstance(entries, list):
                raise HTTPException(status_code=400, detail="A lista de permissões de IP deve ser uma lista")
            cleaned_entries = []
            for entry in entries:
                if not isinstance(entry, str):
                    raise HTTPException(status_code=400, detail=f"A entrada da lista de permissões de IP deve ser um texto: {entry!r}")
                entry = entry.strip()
                if not entry:
                    continue
                try:
                    config.parse_ip_whitelist_line(entry)
                except ValueError:
                    raise HTTPException(status_code=400, detail=f"Entrada inválida na lista de permissões de IP: {entry!r}")
                cleaned_entries.append(entry)
            new_config["ip_whitelist"] = cleaned_entries

        if "model_rewrite_enabled" in new_config:
            if not isinstance(new_config["model_rewrite_enabled"], bool):
                raise HTTPException(status_code=400, detail="A configuração de reescrita de modelos deve ser booleana")

        if "model_rewrite_rules" in new_config:
            rules = new_config["model_rewrite_rules"]
            if not isinstance(rules, list):
                raise HTTPException(status_code=400, detail="As regras de reescrita de modelos devem ser uma lista [regex, replacement]")
            cleaned_rules = []
            for rule in rules:
                if not (isinstance(rule, (list, tuple)) and len(rule) == 2 and all(isinstance(x, str) for x in rule)):
                    raise HTTPException(
                        status_code=400,
                        detail=f"Cada regra deve ser um par de textos [regex, replacement]: {rule!r}",
                    )
                pattern, replacement = rule[0].strip(), rule[1].strip()
                if not pattern or not replacement:
                    raise HTTPException(status_code=400, detail=f"A expressão regular e o nome do modelo substituto não podem ficar vazios: {rule!r}")
                try:
                    re.compile(pattern)
                except re.error:
                    raise HTTPException(status_code=400, detail=f"Expressão regular inválida: {pattern!r}")
                cleaned_rules.append([pattern, replacement])
            new_config["model_rewrite_rules"] = cleaned_rules

        if "usage_log_enabled" in new_config:
            if not isinstance(new_config["usage_log_enabled"], bool):
                raise HTTPException(status_code=400, detail="A configuração do registro de solicitações deve ser booleana")

        if "request_log_enabled" in new_config:
            if not isinstance(new_config["request_log_enabled"], bool):
                raise HTTPException(status_code=400, detail="A configuração do registro detalhado do payload deve ser booleana")

        if "request_log_error_codes" in new_config:
            codes = new_config["request_log_error_codes"]
            if not isinstance(codes, list):
                raise HTTPException(status_code=400, detail="Os códigos de erro do registro detalhado devem ser uma lista, por exemplo: [400, 429]")
            cleaned_codes = []
            for code in codes:
                if isinstance(code, bool) or not isinstance(code, int) or code < 100 or code > 599:
                    raise HTTPException(status_code=400, detail=f"O código de erro deve ser um inteiro entre 100 e 599: {code!r}")
                if code not in cleaned_codes:
                    cleaned_codes.append(code)
            new_config["request_log_error_codes"] = sorted(cleaned_codes)

        if "credential_select_mode" in new_config:
            mode = new_config["credential_select_mode"]
            if mode not in ("random", "cache", "sticky"):
                raise HTTPException(status_code=400, detail="O modo de seleção de credenciais deve ser um destes: random / cache / sticky")

        if "host" in new_config:
            if not isinstance(new_config["host"], str) or not new_config["host"].strip():
                raise HTTPException(status_code=400, detail="O host do servidor não pode ficar vazio")

        if "port" in new_config:
            if (
                not isinstance(new_config["port"], int)
                or new_config["port"] < 1
                or new_config["port"] > 65535
            ):
                raise HTTPException(status_code=400, detail="A porta deve ser um inteiro entre 1 e 65535")

        if "api_password" in new_config:
            if not isinstance(new_config["api_password"], str):
                raise HTTPException(status_code=400, detail="A senha da API deve ser um texto")

        if "panel_password" in new_config:
            if not isinstance(new_config["panel_password"], str):
                raise HTTPException(status_code=400, detail="A senha do painel deve ser um texto")

        env_locked_keys = get_env_locked_keys()

        database = await get_database()
        for key, value in new_config.items():
            if key not in env_locked_keys:
                await database.set_config(key, value)
                if key in ("api_password", "panel_password"):
                    log.debug(f"Updated {key}")

        await config.reload_config()

        response_data = {
            "message": "Configuração salva com sucesso",
            "saved_config": {k: v for k, v in new_config.items() if k not in env_locked_keys},
        }

        return JSONResponse(content=response_data)

    except HTTPException:
        raise
    except Exception as e:
        log.error(f"Gagal menyimpan konfigurasi: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/presets")
async def get_agent_presets(token: str = Depends(verify_panel_token)):
    """Retrieve pre-built integration configurations for Cursor, Claude Code, Cline, Continue.dev, etc."""
    try:
        api_password = await config.get_api_password()
        port = await config.get_server_port()
        host = await config.get_server_host()
        base_url = f"http://127.0.0.1:{port}/"

        recommended_models = [
            {"id": "gemini-4-hydrogen-medium", "name": "Gemini 4 Hydrogen Medium", "desc": "Modelo mais recente do Google, rápido e eficiente (Hydrogen padrão)", "badge": "Novo"},
            {"id": "gemini-4-hydrogen-high", "name": "Gemini 4 Hydrogen High", "desc": "Gemini 4 Hydrogen com raciocínio avançado para tarefas complexas", "badge": "Destaque"},
            {"id": "gemini-3.8-flash-high", "name": "Gemini 3.8 Flash High", "desc": "Velocidade ultrarrápida e raciocínio avançado", "badge": "Recomendado"},
            {"id": "argon-4", "name": "Argon 4", "desc": "Modelo de raciocínio de próxima geração (Gemini 4 / Argon)", "badge": "Alias"},
            {"id": "claude-sonnet-4-6", "name": "Claude Sonnet 4.6", "desc": "Precisão de programação para refatorações complexas", "badge": "Programação Pro"},
            {"id": "gemini-2.5-pro", "name": "Gemini 2.5 Pro", "desc": "Janela de contexto ampla e resolução de problemas complexos", "badge": "Arquitetura"},
            {"id": "gemini-2.5-flash", "name": "Gemini 2.5 Flash", "desc": "Leve e muito responsivo para tarefas do dia a dia", "badge": "Rápido"},
            {"id": "anti-truncate-gemini-4-hydrogen-high", "name": "Anti-Truncate Gemini 4 Hydrogen", "desc": "Continua respostas longas automaticamente, sem truncamento", "badge": "Respostas longas"}
        ]

        return JSONResponse(content={
            "api_password": api_password,
            "port": port,
            "host": host,
            "default_local_base_url": base_url,
            "models": recommended_models
        })
    except Exception as e:
        log.error(f"Gagal memuat preset: {e}")
        raise HTTPException(status_code=500, detail=str(e))

