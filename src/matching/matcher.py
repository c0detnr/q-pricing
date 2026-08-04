"""Modül 4: Varlık Eşleştirme (Entity Matching) — Hibrit Yaklaşım.

PRD §9.1 akışı:
  1. Normalizasyon (normalizer.normalize)
  2. entity_aliases tablosunda tam eşleşme (db_loader.check_alias_exact_match)
  3. rapidfuzz ile aday listesi (top 3-5)
  4. LLM ile final karar (llm_matcher.llm_pick_candidate)
  5. Güven eşiği stratejisi → MatchResult
"""

import logging
from typing import Optional

from rapidfuzz import fuzz
from rapidfuzz import process as fuzz_process

from src.db.connection import fetch_one
from src.matching.db_loader import EntityRecord, check_alias_exact_match, get_entities
from src.matching.llm_matcher import llm_pick_candidate
from src.matching.models import (
    EntityType,
    MatchAction,
    MatchCandidate,
    MatchResult,
)
from src.matching.normalizer import is_excluded_entity_name, normalize

logger = logging.getLogger(__name__)

# rapidfuzz eşik değerleri
FUZZY_MIN_SCORE = 40       # Bu skorun altındaki adayları listeye alma
FUZZY_TOP_N = 5            # LLM'e gönderilecek maksimum aday sayısı

# Güven eşikleri (PRD §9.1 tablosu)
HIGH_CONFIDENCE_THRESHOLD = 0.90   # Seçilen adayın fuzzy skoru doğrudan ≥ 90 olmalı
MEDIUM_CONFIDENCE_THRESHOLD = 0.60  # ≥ 60 → review (öneri ile)
AUTO_ACCEPT_MIN_MARGIN = 10.0       # İkinci adaya en az 10 puan fark atmalı
# < 60 → new_entity önerisi


def _resolve_entity_name(entity_type: EntityType, entity_id: int) -> str:
    """Alias eşleşmesinde entity adını ERP'den çek."""
    from src.matching.db_loader import _TABLE_MAP
    table_info = _TABLE_MAP.get(entity_type)
    if not table_info:
        return "(alias ile eşleşti)"
    full_table, id_col, name_col = table_info
    row = fetch_one(f"SELECT {name_col} AS ad FROM {full_table} WHERE {id_col} = %s", (entity_id,))
    if row:
        return row["ad"]
    return "(alias ile eşleşti)"


def _fuzzy_candidates(
    normalized_text: str,
    entities: list[EntityRecord],
) -> list[MatchCandidate]:
    """rapidfuzz ile en yakın 3-5 adayı bul.

    PRD §9.1 Adım 2: Tüm entity'lerin normalize edilmiş adları üzerinde
    fuzzy search yap, en yakın adayları skorlarıyla döndür.
    """
    # Entity adlarını normalize et (önbellek)
    # ESKİ/İPTAL kayıtları çift savunma olarak burada da dışlanır.
    eligible = [e for e in entities if not is_excluded_entity_name(e.ad)]
    normalized_names = [normalize(e.ad) for e in eligible]

    # rapidfuzz ile en iyi eşleşmeleri bul
    results = fuzz_process.extract(
        normalized_text,
        normalized_names,
        scorer=fuzz.partial_ratio,
        limit=FUZZY_TOP_N,
        score_cutoff=FUZZY_MIN_SCORE,
    )

    candidates = []
    for name_norm, score, idx in results:
        entity = eligible[idx]
        candidates.append(
            MatchCandidate(
                entity_id=entity.id,
                entity_name=entity.ad,
                entity_name_normalized=name_norm,
                fuzzy_score=float(score),
            )
        )
    return candidates


def _compute_confidence(fuzzy_score: float, llm_approved: bool) -> float:
    """Nihai güven skorunu hesapla.

    Tedarikçi dışındaki mevcut eşleştirme davranışı için LLM onay bonusunu korur.
    Tedarikçi güveni ``match_field`` içinde doğrudan fuzzy skorundan hesaplanır.
    """
    base = fuzzy_score / 100.0
    if llm_approved:
        return min(base + 0.15, 1.0)
    return base


def _decide_action(
    confidence: float,
    candidates: list[MatchCandidate],
    llm_idx: Optional[int],
    entity_type: EntityType,
) -> tuple[MatchAction, Optional[int], str]:
    """Güven eşiği stratejisi (PRD §9.1 tablosu).

    | Durum | Aksiyon |
    |---|---|
    | Tek net eşleşme, yüksek skor (≥ 90 VE LLM onayı) | AUTO_ACCEPT |
    | Birden fazla yakın aday, skor orta seviyede | REVIEW |
    | Hiçbir aday eşleşmiyor (skor düşük) | NEW_ENTITY |
    """
    selected = candidates[llm_idx] if llm_idx is not None else None
    runner_up_score = max(
        (candidate.fuzzy_score for idx, candidate in enumerate(candidates) if idx != llm_idx),
        default=0.0,
    )
    score_margin = selected.fuzzy_score - runner_up_score if selected else 0.0
    is_clear_winner = (
        entity_type != EntityType.TEDARIKCI
        or (llm_idx == 0 and score_margin >= AUTO_ACCEPT_MIN_MARGIN)
    )

    if (
        selected is not None
        and confidence >= HIGH_CONFIDENCE_THRESHOLD
        and is_clear_winner
    ):
        return (
            MatchAction.AUTO_ACCEPT,
            selected.entity_id,
            f"Yüksek güven: fuzzy=%{selected.fuzzy_score:.0f}, "
            f"aday farkı={score_margin:.0f}, LLM onaylı",
        )

    if llm_idx is not None and confidence >= MEDIUM_CONFIDENCE_THRESHOLD:
        return (
            MatchAction.REVIEW,
            candidates[llm_idx].entity_id,
            f"Orta güven: fuzzy=%{candidates[llm_idx].fuzzy_score:.0f}, LLM onaylı, "
            f"öneri olarak göster",
        )

    if llm_idx is not None:
        return (
            MatchAction.REVIEW,
            candidates[llm_idx].entity_id,
            f"Düşük güven: fuzzy=%{candidates[llm_idx].fuzzy_score:.0f}, "
            f"LLM en yakın adayı seçti ama güven düşük",
        )

    # LLM hiçbir adayı onaylamadı
    if candidates:
        return (
            MatchAction.NEW_ENTITY,
            None,
            "LLM hiçbir adayın eşleşmediğini belirtti — yeni kayıt önerisi",
        )

    return (
        MatchAction.NEW_ENTITY,
        None,
        "Hiçbir aday bulunamadı — yeni kayıt önerisi",
    )


def match_field(
    entity_type: EntityType,
    extracted_text: str,
) -> MatchResult:
    """Bir alan (tedarikçi/hammadde/ambalaj) için hibrit eşleştirme yap.

    PRD §9.1'deki 4 adımı sırayla çalıştırır:
      1. Normalizasyon
      2. Alias tablosunda tam eşleşme kontrolü
      3. rapidfuzz ile aday listesi
      4. LLM ile final karar
      5. Güven eşiği stratejisi

    Args:
        entity_type: Varlık tipi
        extracted_text: LLM extraction'dan gelen ham metin

    Returns:
        MatchResult: eşleştirme sonucu + aksiyon
    """
    normalized = normalize(extracted_text)

    # Adım 2: Alias tablosunda tam eşleşme (PRD §9.2)
    alias_match_id = check_alias_exact_match(entity_type, normalized)
    if alias_match_id is not None:
        # Alias tablosunda eşleşen entity adını çekip ESKİ/İPTAL ise reddet.
        alias_entity_name = _resolve_entity_name(entity_type, alias_match_id)
        if is_excluded_entity_name(alias_entity_name):
            logger.info(
                "Alias eşleşmesi ESKİ/İPTAL olduğu için reddedildi: type=%s text=%s "
                "entity_id=%d name=%s",
                entity_type.value, extracted_text, alias_match_id, alias_entity_name,
            )
        else:
            logger.info(
                "Alias tam eşleşme: type=%s text=%s -> entity_id=%d",
                entity_type.value, extracted_text, alias_match_id,
            )
            return MatchResult(
                entity_type=entity_type,
                extracted_text=extracted_text,
                extracted_text_normalized=normalized,
                action=MatchAction.AUTO_ACCEPT,
                confidence=1.0,
                matched_entity_id=alias_match_id,
                matched_entity_name=alias_entity_name,
                reason="Alias tablosunda tam eşleşme bulundu",
            )

    # Adım 3: Tüm entity'leri çek ve fuzzy aday listesi oluştur
    entities = get_entities(entity_type)
    candidates = _fuzzy_candidates(normalized, entities)

    # Adım 4: LLM ile final karar
    llm_idx = None
    if candidates:
        llm_idx = llm_pick_candidate(entity_type, extracted_text, candidates)
        if llm_idx is not None:
            candidates[llm_idx].llm_approved = True

    # Adım 5: Güven skoru ve aksiyon
    fuzzy_score = candidates[llm_idx].fuzzy_score if (llm_idx is not None and candidates) else 0
    confidence = _compute_confidence(fuzzy_score, llm_idx is not None)
    if entity_type == EntityType.TEDARIKCI:
        # LLM yanlış bir firma seçtiğinde düşük fuzzy skoru auto_accept'e yükseltmesin.
        confidence = fuzzy_score / 100.0
    action, matched_id, reason = _decide_action(
        confidence, candidates, llm_idx, entity_type
    )

    matched_name = None
    if matched_id is not None and candidates:
        matched_name = next(
            (c.entity_name for c in candidates if c.entity_id == matched_id),
            None,
        )

    logger.info(
        "Eşleştirme: type=%s text=%s action=%s confidence=%.2f matched_id=%s",
        entity_type.value, extracted_text, action.value, confidence, matched_id,
    )

    return MatchResult(
        entity_type=entity_type,
        extracted_text=extracted_text,
        extracted_text_normalized=normalized,
        action=action,
        confidence=confidence,
        matched_entity_id=matched_id,
        matched_entity_name=matched_name,
        candidates=candidates,
        reason=reason,
    )
