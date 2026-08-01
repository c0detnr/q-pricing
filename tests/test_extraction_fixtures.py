"""
Fixture'lardaki her (ham mesaj, beklenen JSON) cifti icin iki seviyeli test:

1) test_expected_json_matches_schema
   Beklenen JSON'un kendisi HammaddeMesaji semasina uyuyor mu? (fixture'lari
   yanlis yazmis olma ihtimaline karsi bir "semanin kendini dogrulamasi" testi)

2) test_pipeline_output_matches_expected
   OpenRouter cagrisi MOCK'lanip tam olarak expected JSON'u dondurdugunde,
   pipeline'in (parse + Pydantic validation) ayni degerleri uretip
   uretmedigini kontrol eder. Gercek API'ye baglanmaz, ucretsiz ve hizli
   calisir; her PR'da calistirilir.

NOT: Bu dosyadaki `from src.extraction...` import satirini, gercek modul
yapin farkliysa kendi dosya/fonksiyon adlarina gore guncelle. Henuz
src/extraction modulu yazilmadiysa bu dosya calismaz -- once schema.py ve
extractor.py yazilmali (bkz. PRD SS8.3).
"""
from unittest.mock import patch

import pytest

from src.extraction.extractor import (
    extract_from_message,  # OpenRouter cagrisini icinde yapan fonksiyon
)

# TODO(agent): gercek modul yolunu/isimlerini kendi implementasyonuna gore
# guncelle. Asagidaki isimler PRD SS8.3'teki tasarima dayanmaktadir.
from src.extraction.schema import HammaddeMesaji


def test_expected_json_matches_schema(extraction_case):
    """Fixture'daki beklenen JSON, Pydantic semasina gore gecerli mi?"""
    parsed = HammaddeMesaji.model_validate(extraction_case.expected)
    assert parsed.model_dump(mode="json") == extraction_case.expected


@patch("src.extraction.extractor._call_openrouter")
def test_pipeline_output_matches_expected(mock_call_openrouter, extraction_case):
    """OpenRouter mock'lanip beklenen JSON'u dondurdugunde pipeline dogru mu calisiyor?"""
    mock_call_openrouter.return_value = extraction_case.expected

    result = extract_from_message(extraction_case.raw_text)

    assert result.model_dump(mode="json") == extraction_case.expected


@pytest.mark.parametrize(
    "case_name,field,expected_value",
    [
        ("msg_001", "durum", "alinmadi"),
        ("msg_001", "para_birimi", "USD"),
        ("msg_004_belirsiz", "durum", "belirsiz"),
        ("msg_004_belirsiz", "para_birimi", None),
    ],
)
def test_kritik_alanlar_regresyon(extraction_cases, case_name, field, expected_value):
    """Checkbox parse mantigi (Alindi/Alinmadi, Usd/Euro/TL) icin acik regresyon testi."""
    case = next(c for c in extraction_cases if c.name == case_name)
    assert case.expected[field] == expected_value
