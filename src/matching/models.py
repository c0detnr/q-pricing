"""Eşleştirme sonuçları için Pydantic modelleri."""

from enum import Enum
from typing import Optional

from pydantic import BaseModel


class EntityType(str, Enum):
    """Eşleştirilecek varlık tipi."""
    TEDARIKCI = "tedarikci"
    HAMMADDE = "hammadde"
    AMBALAJ = "ambalaj"


class MatchAction(str, Enum):
    """Eşleştirme sonucunda yapılacak aksiyon."""
    AUTO_ACCEPT = "auto_accept"          # Yüksek güven → direkt kabul
    REVIEW = "review"                    # Orta güven → onay kuyruğu
    NEW_ENTITY = "new_entity"            # Hiç eşleşme yok → yeni kayıt önerisi


class MatchCandidate(BaseModel):
    """Bir aday eşleşme."""
    entity_id: int
    entity_name: str
    entity_name_normalized: str
    fuzzy_score: float                   # rapidfuzz skoru (0-100)
    llm_approved: bool = False           # LLM bu adayı onayladı mı?


class MatchResult(BaseModel):
    """Tek bir alan (tedarikçi/hammadde/ambalaj) için eşleştirme sonucu."""
    entity_type: EntityType
    extracted_text: str
    extracted_text_normalized: str
    action: MatchAction
    confidence: float                    # 0.0 - 1.0
    matched_entity_id: Optional[int] = None
    matched_entity_name: Optional[str] = None
    candidates: list[MatchCandidate] = []
    reason: str = ""
