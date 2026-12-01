"""
Antigravity Modelo List Router - Handles modelo list requests
"""

import sys
from pathlib import Path

project_root = Path(__file__).resolve().parent.parent.parent.parent
if str(project_root) not in sys.path:
    sys.path.insert(0, str(project_root))

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from src.utils import (
    get_base_modelo_from_feature_modelo,
    authenticate_flexible
)
from src.api.antigravity import fetch_available_modelos
from src.router.base_router import create_gemini_modelo_list, create_openai_modelo_list
from src.modelos import modelo_to_dict
from log import log

router = APIRouter()


async def get_antigravity_modelos_with_features():
    """
    Retrieve Antigravity modelo list with feature prefixes.
    
    Returns:
        List of modelos including anti-truncate- prefixed variants.
    """
    base_modelos_data = await fetch_available_modelos()
    
    if not base_modelos_data:
        log.warning("[ANTIGRAVITY MODEL LIST] Unable to fetch modelos, returning empty list")
        return []
    
    base_modelo_ids = [modelo['id'] for modelo in base_modelos_data if 'id' in modelo]
    
    modelos = []
    for base_modelo in base_modelo_ids:
        modelos.append(base_modelo)
        modelos.append(f"anti-truncate-{base_modelo}")
    
    log.info(f"[ANTIGRAVITY MODEL LIST] Generated {len(modelos)} modelos (including feature prefixes)")
    return modelos


@router.get("/v1beta/modelos")
async def list_gemini_modelos(token: str = Depends(authenticate_flexible)):
    """
    Return modelo list in Gemini format with anti-truncation prefixes.
    """
    modelos = await get_antigravity_modelos_with_features()
    log.info("[ANTIGRAVITY MODEL LIST] Returning Gemini format")
    return JSONResponse(content=create_gemini_modelo_list(
        modelos,
        base_name_extractor=get_base_modelo_from_feature_modelo
    ))


@router.get("/v1/modelos")
async def list_openai_modelos(token: str = Depends(authenticate_flexible)):
    """
    Return modelo list in OpenAI format with anti-truncation prefixes.
    """
    modelos = await get_antigravity_modelos_with_features()
    log.info("[ANTIGRAVITY MODEL LIST] Returning OpenAI format")
    modelo_list = create_openai_modelo_list(modelos, owned_by="google")
    return JSONResponse(content={
        "object": "list",
        "data": [modelo_to_dict(modelo) for modelo in modelo_list.data]
    })
