"""
Base Router - Shared routing utilities
Provides modelo list processing and shared response handlers
"""

from datetime import datetime, timezone
from typing import List

from src.modelos import Modelo, ModeloList


def create_openai_modelo_list(
    modelo_ids: List[str],
    owned_by: str = "google"
) -> ModeloList:
    """
    Create OpenAI-compatible modelo list.
    
    Args:
        modelo_ids: List of modelo identifiers
        owned_by: Modelo owner string
        
    Returns:
        ModeloList object
    """
    current_timestamp = int(datetime.now(timezone.utc).timestamp())
    
    modelos = [
        Modelo(
            id=modelo_id,
            object='modelo',
            created=current_timestamp,
            owned_by=owned_by
        )
        for modelo_id in modelo_ids
    ]
    
    return ModeloList(data=modelos)


def create_gemini_modelo_list(
    modelo_ids: List[str],
    base_name_extractor=None
) -> dict:
    """
    Create Gemini-compatible modelo list.
    
    Args:
        modelo_ids: List of modelo identifiers
        base_name_extractor: Optional extractor function for base modelo name
        
    Returns:
        Dictionary containing Gemini modelo descriptors
    """
    gemini_modelos = []
    
    for modelo_id in modelo_ids:
        base_modelo = modelo_id
        if base_name_extractor:
            try:
                base_modelo = base_name_extractor(modelo_id)
            except Exception:
                pass
        
        modelo_info = {
            "name": f"modelos/{modelo_id}",
            "baseModeloId": base_modelo,
            "version": "001",
            "displayName": modelo_id,
            "description": f"Gemini {base_modelo} modelo",
            "supportedGenerationMethods": ["generateContent", "streamGenerateContent"],
        }
        gemini_modelos.append(modelo_info)
    
    return {"modelos": gemini_modelos}
