"""LLM ile final karar adımı (PRD §9.1 Adım 3).

Küçük/ucuz bir OpenRouter model çağrısı: en iyi 3-5 aday içinden hangisinin
gelen metinle aynı varlığı ifade ettiğini (veya hiçbirinin) sorar.
"""

import json
import logging
from typing import Optional

import httpx
from tenacity import retry, stop_after_attempt, wait_exponential

from src.db.config import settings
from src.matching.models import EntityType, MatchCandidate

logger = logging.getLogger(__name__)

# Entity tipine göre Türkçe etiket
_ETIKET = {
    EntityType.TEDARIKCI: "tedarikçi firma",
    EntityType.HAMMADDE: "hammadde/ürün",
    EntityType.AMBALAJ: "ambalaj tipi",
}

_LLM_SYSTEM_PROMPT = """Sen bir varlık eşleştirme asistanısın.
Görevin: kullanıcının girdiği ham metin ile, sana verilen aday listesindeki
isimlerden hangisinin AYNI varlığı (tedarikçi firma / hammadde / ambalaj)
ifade ettiğini belirlemek.

Yazım farkları, Türkçe karakter farkları, kısaltmalar, boşluk/tire farkları
olabilir — bunları dikkate al.

Sadece JSON çıktısı ver, açıklama ekleme:
  {"secim": <aday_index> veya null, "gerekce": "..."}

- <aday_index>: en yakın adayın listedeki sıra numarası (0-based)
- null: hiçbiri uygun değilse (yeni kayıt)
- "gerekce": kısa açıklama
"""


def _build_user_prompt(
    entity_type: EntityType,
    raw_text: str,
    candidates: list[MatchCandidate],
) -> str:
    """LLM'e gönderilecek kullanıcı promptunu oluştur."""
    etiket = _ETIKET[entity_type]
    lines = [
        f"Gelen metin ({etiket}): \"{raw_text}\"",
        "",
        "Adaylar:",
    ]
    for i, c in enumerate(candidates):
        lines.append(f"  [{i}] {c.entity_name} (benzerlik: %{c.fuzzy_score:.0f})")
    lines.append("")
    lines.append(
        f"Yukarıdaki adaylardan hangisi \"{raw_text}\" ile aynı {etiket}i ifade ediyor? "
        "Hiçbiri değilse null döndür."
    )
    return "\n".join(lines)


@retry(
    stop=stop_after_attempt(settings.openrouter_max_retries),
    wait=wait_exponential(multiplier=1, min=2, max=10),
    reraise=True,
)
def _call_llm_matcher(system: str, user: str) -> dict:
    """OpenRouter'a küçük/ucuz model çağrısı yap, JSON yanıt döndür.

    Args:
        system: System prompt
        user: Kullanıcı promptu

    Returns:
        LLM'den dönen JSON dict ({"secim": ..., "gerekce": ...})

    Raises:
        httpx.HTTPStatusError: API hatası
        httpx.TimeoutException: Zaman aşımı
        json.JSONDecodeError: JSON parse hatası
    """
    headers = {
        "Authorization": f"Bearer {settings.openrouter_api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": settings.openrouter_model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "response_format": {"type": "json_object"},
    }

    logger.debug("LLM matcher çağrısı: model=%s", settings.openrouter_model)

    with httpx.Client(timeout=settings.openrouter_timeout) as client:
        response = client.post(
            f"{settings.openrouter_base_url}/chat/completions",
            headers=headers,
            json=payload,
        )
        response.raise_for_status()
        data = response.json()
        content = data["choices"][0]["message"]["content"]
        return json.loads(content)


def llm_pick_candidate(
    entity_type: EntityType,
    raw_text: str,
    candidates: list[MatchCandidate],
) -> Optional[int]:
    """LLM'e aday listesini sor, seçtiği adayın index'ini (veya None) döndür.

    Args:
        entity_type: Varlık tipi (tedarikci/hammadde/ambalaj)
        raw_text: Gelen ham metin (orijinal, normalize edilmemiş)
        candidates: rapidfuzz'den gelen aday listesi (top 3-5)

    Returns:
        Seçilen adayın index'i (0-based) veya None (yeni kayıt)
    """
    if not candidates:
        return None

    user = _build_user_prompt(entity_type, raw_text, candidates)
    try:
        raw = _call_llm_matcher(_LLM_SYSTEM_PROMPT, user)
        secim = raw.get("secim")
        if secim is None:
            return None
        idx = int(secim)
        if 0 <= idx < len(candidates):
            return idx
        logger.warning("LLM geçersiz aday index döndü: %s (max %d)", secim, len(candidates) - 1)
        return None
    except Exception:
        logger.exception("LLM matcher çağrısı başarısız")
        return None
