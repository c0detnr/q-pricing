"""Modül 4: Varlık eşleştirme (Entity Matching).

PRD §9 hibrit yaklaşım:
  - normalizer: Türkçe karakter + ayraç normalizasyonu
  - models: MatchResult, MatchCandidate, MatchAction
  - db_loader: entity verisi çekme, alias tablosu sorgulama
  - llm_matcher: LLM ile aday seçtirme
  - matcher: ana orchestrator (4 adımlı akış)
"""

from src.matching.matcher import match_field
from src.matching.models import (
    EntityType,
    MatchAction,
    MatchCandidate,
    MatchResult,
)
from src.matching.normalizer import normalize

__all__ = [
    "match_field",
    "normalize",
    "EntityType",
    "MatchAction",
    "MatchCandidate",
    "MatchResult",
]
