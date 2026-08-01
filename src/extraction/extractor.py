"""PRD §8.3: LLM ile mesaj parse etme (OpenRouter)."""

from src.extraction.schema import HammaddeMesaji


def _call_openrouter(text: str) -> dict:
    """OpenRouter API'ye ham mesaji gonderip yapilandirilmis JSON doner.

    Not: Gercek API cagrisi implementasyonu henuz yapilmadi.
    Testler bu fonksiyonu mock'layarak calisir.
    """
    raise NotImplementedError("OpenRouter cagrisi henuz implemente edilmedi.")


def extract_from_message(text: str) -> HammaddeMesaji:
    """Ham mesaj metnini LLM ile parse edip HammaddeMesaji schema'sina doner."""
    raw = _call_openrouter(text)
    return HammaddeMesaji.model_validate(raw)
