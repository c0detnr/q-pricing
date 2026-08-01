"""PRD §8.3: LLM ile mesaj parse etme (OpenRouter).

OpenRouter API'ye httpx ile çağrı yapar, tenacity ile retry/backoff uygular.
"""

import json
import logging

import httpx
from tenacity import retry, stop_after_attempt, wait_exponential

from src.db.config import settings
from src.extraction.schema import HammaddeMesaji

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = """Sen bir kimyasal hammadde tedarik mesajı ayrıştırıcısısın.
Aşağıdaki WhatsApp mesajını, verilen JSON şemasına göre ayrıştır.

KURALLAR:
- Şablon "checkbox" alanları içerir: "Alındı:" ve "Alınmadı:" alanlarından
  hangisinin karşısında "x" varsa durum odur. İkisi de boşsa durum "belirsiz".
- "Usd kg", "Euro kg", "TL kg" alanlarından hangisinde "x" varsa,
  "Fiyat" alanı o para birimindedir.
- Emin olmadığın veya şablonda olmayan alanları null bırak, ASLA veri uydurma.
- Ondalık sayılarda virgülü nokta olarak yorumla (1,88 -> 1.88).
- Sadece geçerli JSON döndür, başka hiçbir açıklama ekleme.

JSON ŞEMASI:
{
  "durum": "alinmadi" | "alindi" | "belirsiz",
  "tedarikci_firma_raw": string | null,
  "alici_firma_raw": string | null,
  "urun_raw": string | null,
  "marka": string | null,
  "mensei": string | null,
  "fiyat": float | null,
  "para_birimi": "USD" | "EUR" | "TRY" | null,
  "birim": "kg",
  "kdv_haric": true,
  "ambalaj_raw": string | null,
  "ambalaj_kg": float | null,
  "teslim_yeri": string | null,
  "odeme_sekli": string | null,
  "fiyat_gecerlilik_gun": int | null,
  "musteri_adi_raw": string | null,
  "belirsiz_alanlar": string[]
}"""


@retry(
    stop=stop_after_attempt(settings.openrouter_max_retries),
    wait=wait_exponential(multiplier=1, min=2, max=10),
    reraise=True,
)
def _call_openrouter(text: str) -> dict:
    """OpenRouter API'ye ham mesaji gonderip yapilandirilmis JSON doner.

    tenacity ile otomatik retry yapar (üstel backoff, 2-10sn).
    response_format=json_object ile JSON çıktı garantilenir.

    Args:
        text: Ham WhatsApp mesaj metni.

    Returns:
        LLM'den dönen JSON dict.

    Raises:
        httpx.HTTPStatusError: API hatası (4xx/5xx)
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
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": text},
        ],
        "response_format": {"type": "json_object"},
    }

    logger.info(
        "OpenRouter çağrısı: model=%s text_len=%d",
        settings.openrouter_model,
        len(text),
    )

    with httpx.Client(timeout=settings.openrouter_timeout) as client:
        response = client.post(
            f"{settings.openrouter_base_url}/chat/completions",
            headers=headers,
            json=payload,
        )
        response.raise_for_status()
        data = response.json()
        content = data["choices"][0]["message"]["content"]
        result = json.loads(content)

        logger.debug("OpenRouter yanıtı: %s", result)
        return result


def extract_from_message(text: str) -> HammaddeMesaji:
    """Ham mesaj metnini LLM ile parse edip HammaddeMesaji schema'sina doner.

    Args:
        text: Ham WhatsApp mesaj metni.

    Returns:
        Doğrulanmış HammaddeMesaji örneği.
    """
    raw = _call_openrouter(text)
    return HammaddeMesaji.model_validate(raw)