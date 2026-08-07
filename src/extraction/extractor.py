"""PRD §8.3: LLM ile mesaj parse etme (OpenRouter).

OpenRouter API'ye httpx ile çağrı yapar, tenacity ile retry/backoff uygular.
"""

import json
import logging
import re
from typing import Any

import httpx
from tenacity import retry, stop_after_attempt, wait_exponential

from src.db.config import settings
from src.extraction.schema import HammaddeMesaji

logger = logging.getLogger(__name__)


# Markdown ```json ... ``` bloklarını yakala. Greedy DEĞİL — ilk '}' veya ']'
# ile biten bloğu al. "İçerikte ``` yoksa tüm metni dön" senaryosu için
# DOTALL + son fallback aşağıda.
_JSON_FENCE_RE = re.compile(
    r"```(?:json|JSON)?\s*(\{.*?\}|\[.*?\])\s*```", re.DOTALL
)
# Tek backtick ile sarılı JSON (nadir ama bazı modellerde görülüyor).
_JSON_FENCE_SINGLE_RE = re.compile(
    r"`(\{.*?\})`", re.DOTALL
)


def _extract_json_object(content: str) -> str | None:
    """LLM içeriğinden JSON object string'i çekmeye çalış.

    OpenRouter `response_format=json_object` istesek de bazı modeller
    (özellikle küçük/yönlendirilmiş varyantlar) açıklama metniyle veya
    markdown fence içinde dönebiliyor. Burada 3 strateji sırayla dener:

    1) Ham içerik zaten geçerli JSON olabilir → olduğu gibi döner.
    2) ```json ... ``` veya ``` ... ``` bloğu → içi döner.
    3) İlk '{' ile son '}' arasını döner (en geniş fallback).
    Hiçbiri bulunamazsa None döner → çağıran ExtractionError fırlatır.

    Args:
        content: LLM'den dönen ham content string.

    Returns:
        JSON parse edilebilecek string, ya da None.
    """
    if not content:
        return None
    text = content.strip()

    # Strateji 1: ham metin zaten JSON.
    if text.startswith("{") and text.endswith("}"):
        return text

    # Strateji 2a: ```json ... ``` veya ``` ... ``` bloğu.
    match = _JSON_FENCE_RE.search(text)
    if match:
        return match.group(1).strip()

    # Strateji 2b: tek backtick ile sarılı JSON.
    match = _JSON_FENCE_SINGLE_RE.search(text)
    if match:
        return match.group(1).strip()

    # Strateji 3: ilk '{' ve son eşleşen '}' arası. Basit balanced-brace scan
    # — modelin başına/sonuna açıklama eklediği durumları kurtarır.
    first = text.find("{")
    if first == -1:
        return None
    depth = 0
    in_string = False
    escape = False
    for i in range(first, len(text)):
        ch = text[i]
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
        else:
            if ch == '"':
                in_string = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return text[first : i + 1]
    return None


def _parse_json_lenient(content: str) -> Any:
    """İçerikten JSON çekip parse et.

    Args:
        content: LLM content string.

    Returns:
        Parse edilmiş Python objesi (dict/list/scalar).

    Raises:
        json.JSONDecodeError: JSON bulunamadı veya parse edilemedi.
    """
    candidate = _extract_json_object(content)
    if candidate is None:
        # Son şans: ham metni olduğu gibi parse et. Belki boşluk vs. vardır.
        candidate = content.strip()
    return json.loads(candidate)


class ExtractionError(Exception):
    """LLM extraction sırasında oluşan hata.

    Boş yanıt, geçersiz JSON, beklenmedik response shape gibi durumları
    kapsar. tenacity tarafından retry'lenebilir; tüm denemeler başarısız
    olursa pipeline staging kaydını 'failed' yapar.
    """

_SYSTEM_PROMPT = """Sen bir kimyasal hammadde tedarik mesajı ayrıştırıcısısın.
Aşağıdaki WhatsApp mesajını, verilen JSON şemasına göre ayrıştır.

KURALLAR:
- Şablon "checkbox" alanları içerir: "Alındı:", "Alınmadı:" ve "Alındı Yolda:"
  alanlarından hangisinin karşısında "x" varsa durum odur:
    * "Alındı: x"      → "alindi" (irsaliye var, stok şimdi girecek)
    * "Alındı Yolda: x" → "alindi_yolda" (satın alındı ama henüz yolda; irsaliye yok)
    * "Alınmadı: x"    → "alinmadi" (sadece fiyat teklifi)
    * Hiçbiri işaretli değilse "belirsiz" (insan onayına düşer)
  "Alındı" ve "Alındı Yolda" aynı anda işaretliyse öncelik "alindi"dadır.
- "Usd kg", "Euro kg", "TL kg" (veya "Usd lt", "Euro lt", "TL lt" gibi)
  alanlarından hangisinde "x" varsa, "Fiyat" alanı o para birimindedir.
  Bu satırdaki birim (kg/lt/adet/m3) aynı zamanda ürünün miktar birimidir;
  "birim" alanına yaz.
- "Alındı: x" veya "Alındı Yolda: x" işaretliyse "Alınan Miktar" değerini
  alinan_miktar, "Alınan Adet" değerini alinan_adet alanına yaz.
  "Alınmadı: x" veya ikisi de boşsa bu alanları null bırak.
- Örnek: "Alınan Miktar: 165" -> 165.0; "Alınan Adet: 4" -> 4.
  Emin değilsen null bırak, ASLA veri uydurma.
- Emin olmadığın veya şablonda olmayan alanları null bırak, ASLA veri uydurma.
- Ondalık sayılarda virgülü nokta olarak yorumla (1,88 -> 1.88).
- Sadece geçerli JSON döndür, başka hiçbir açıklama ekleme.

JSON ŞEMASI:
{
  "durum": "alinmadi" | "alindi" | "alindi_yolda" | "belirsiz",
  "tedarikci_firma_raw": string | null,
  "alici_firma_raw": string | null,
  "urun_raw": string | null,
  "marka": string | null,
  "mensei": string | null,
  "fiyat": float | null,
  "para_birimi": "USD" | "EUR" | "TRY" | null,
  "birim": "kg" | "lt" | "adet" | "m3" | null,  // Usd/Euro/TL satırındaki birim; yoksa null
  "kdv_haric": true,
  "ambalaj_raw": string | null,
  "ambalaj_kg": float | null,
  "alinan_miktar": float | null,
  "alinan_adet": int | null,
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
        ExtractionError: Boş içerik, geçersiz JSON veya beklenmedik response shape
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

        # Yanıt şekli doğrulama: choices/mesaj/content mevcut ve dolu olmalı.
        # Model bazen boş content döner (refusal, content_filter, rate-limit,
        # upstream kesinti); bu durumda json.loads("") JSONDecodeError fırlatır.
        choices = data.get("choices") or []
        if not choices:
            raise ExtractionError(
                f"OpenRouter yanıtında 'choices' yok: {str(data)[:300]}"
            )

        message = choices[0].get("message") or {}
        content = message.get("content")
        if not content or not isinstance(content, str) or not content.strip():
            finish_reason = choices[0].get("finish_reason")
            refusal = message.get("refusal")
            logger.warning(
                "OpenRouter boş içerik döndü: finish_reason=%s refusal=%r",
                finish_reason, refusal,
            )
            raise ExtractionError(
                f"OpenRouter içerik boş (finish_reason={finish_reason}, "
                f"refusal={refusal!r})"
            )

        try:
            result = _parse_json_lenient(content)
        except json.JSONDecodeError as e:
            # Geçersiz JSON — model bazen bozuk çıktı verir; retry'lenebilir.
            # _parse_json_lenient zaten markdown fence / açıklama temizliği yaptı,
            # buraya geldiyse içerik gerçekten parse edilemez.
            logger.warning(
                "OpenRouter JSON parse hatası: %s | content[:200]=%r",
                e, content[:200],
            )
            raise ExtractionError(
                f"OpenRouter JSON parse hatası: {e} | "
                f"content[:200]={content[:200]!r}"
            ) from e

        if not isinstance(result, dict):
            raise ExtractionError(
                f"OpenRouter JSON object yerine {type(result).__name__} döndürdü"
            )

        logger.debug("OpenRouter yanıtı: %s", result)
        return result


def extract_from_message(text: str) -> HammaddeMesaji:
    """Ham mesaj metnini LLM ile parse edip HammaddeMesaji schema'sina doner.

    Pydantic validation basarisiz olursa (model sema disi alan dondururse,
    enum uyumsuzlugu vs.) bir kez "sadece gecerli JSON" diye re-prompt atar.
    Bu fallback normal LLM hatalarini sessizce gecirmez; sadece sema uyumsuzlugu
    durumunda tek bir sans verir.

    Args:
        text: Ham WhatsApp mesaj metni.

    Returns:
        Doğrulanmış HammaddeMesaji örneği.

    Raises:
        ExtractionError: İlk deneme + re-prompt da başarısız olursa.
    """
    try:
        raw = _call_openrouter(text)
        return HammaddeMesaji.model_validate(raw)
    except Exception as first_err:
        # Pydantic ValidationError veya beklenmedik shape — son şans: re-prompt.
        # Ağ/parse hatası zaten _call_openrouter içinde ExtractionError olarak
        # fırlatılır; burada onları YUTMA, sadece validation hatalarını yakala.
        if not _is_schema_validation_error(first_err):
            raise

        logger.warning(
            "İlk yanıt şemayla uyumsuz, re-prompt deneniyor: %s | raw=%r",
            first_err, str(first_err)[:200],
        )
        raw2 = _call_openrouter_with_repair(text)
        return HammaddeMesaji.model_validate(raw2)


def _is_schema_validation_error(exc: BaseException) -> bool:
    """Sadece Pydantic validation hataları re-prompt'a değer.

    JSON parse / network hataları zaten _call_openrouter içinde ExtractionError
    olarak fırlatılıp retry'leniyor; onları burada yakalayıp tekrar LLM
    çağırmak anlamsız.
    """
    # Pydantic v2 ValidationError
    try:
        from pydantic import ValidationError

        return isinstance(exc, ValidationError)
    except ImportError:
        return False


def _call_openrouter_with_repair(text: str) -> dict:
    """İlk deneme başarısız olduktan sonra 'sadece JSON' diye tekrar çağır.

    Ana extraction döngüsünün retry/backoff'unu bypass eder — bu tek seferlik
    bir kurtarma, çıkmazsa orijinal hata yukarı fırlatılır.
    """
    headers = {
        "Authorization": f"Bearer {settings.openrouter_api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": settings.openrouter_model,
        "messages": [
            {
                "role": "system",
                "content": (
                    "Sen bir JSON dönüştürücüsüsün. Sana verilen kullanıcı "
                    "mesajını ve önceki yanıtı değerlendirip SADECE geçerli "
                    "bir JSON object döndür. Açıklama, markdown, ```json``` "
                    "bloğu YOK. Sadece ham JSON. Anahtarlar Türkçe olacak."
                ),
            },
            {"role": "user", "content": text},
        ],
        "response_format": {"type": "json_object"},
    }

    logger.info("OpenRouter re-prompt (schema repair) deneniyor")
    with httpx.Client(timeout=settings.openrouter_timeout) as client:
        response = client.post(
            f"{settings.openrouter_base_url}/chat/completions",
            headers=headers,
            json=payload,
        )
        response.raise_for_status()
        data = response.json()

    choices = data.get("choices") or []
    if not choices:
        raise ExtractionError("Re-prompt yanıtında choices yok")
    content = (choices[0].get("message") or {}).get("content") or ""
    if not content.strip():
        raise ExtractionError("Re-prompt içerik boş döndü")

    try:
        result = _parse_json_lenient(content)
    except json.JSONDecodeError as e:
        raise ExtractionError(
            f"Re-prompt JSON parse hatası: {e} | content[:200]={content[:200]!r}"
        ) from e
    if not isinstance(result, dict):
        raise ExtractionError(
            f"Re-prompt JSON object yerine {type(result).__name__} döndürdü"
        )
    return result
