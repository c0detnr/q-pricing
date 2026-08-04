"""
matching/ modülü testleri.

PRD §9 hibrit yaklaşım test senaryoları:
  - tam_eslesme_alias: alias tablosunda kayıtlı → direkt eşleşme
  - yakin_yazim_hatasi: yazım farkı → fuzzy + LLM ile eşleşme
  - kisa_ad_eslesmesi: kısaltılmış ad → fuzzy + LLM ile eşleşme
  - yeni_kayit: hiç eşleşmeyen metin → new_entity
  - bosluk_tire_farki: boşluk/tire farkı → fuzzy + LLM ile eşleşme

Tüm DB ve LLM çağrıları mock'lanmıştır.
"""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from src.matching.matcher import match_field
from src.matching.models import EntityType, MatchAction
from src.matching.normalizer import is_excluded_entity_name, normalize

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def _load_matching_cases():
    """tests/fixtures/matching_*.json dosyalarını yükle."""
    cases = []
    for path in sorted(FIXTURES_DIR.glob("matching_*.json")):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        cases.append((path.stem, data))
    return cases


# =========================================================================
# Normalizasyon testleri
# =========================================================================


class TestNormalizer:
    """normalizer.normalize fonksiyonu için birim testler."""

    @pytest.mark.parametrize(
        "input_text,expected",
        [
            ("ZA-UX Kimya", "zauxkimya"),
            ("HİCRİ ERCİLİ", "hicriercili"),
            ("Aker Kimya", "akerkimya"),
            ("Farma Gliserin", "farmagliserin"),
            ("Fosforik Asit %85 Teknik", "fosforikasit85teknik"),
            ("Formaldehit %37", "formaldehit37"),
            ("Sitrik Asit", "sitrikasit"),
            ("İstanbul", "istanbul"),
            ("Lüx Kimya", "luxkimya"),
            ("  boşluklu  ", "bosluklu"),
            ("tire-li", "tireli"),
            ("nokta.li", "noktali"),
            ("Şişecam", "sisecam"),
            ("Çukurova", "cukurova"),
            ("Ğlık", "glik"),
            ("Örnek Ürün", "ornekurun"),
        ],
    )
    def test_normalize(self, input_text: str, expected: str) -> None:
        assert normalize(input_text) == expected

    def test_normalize_empty(self) -> None:
        assert normalize("") == ""

    def test_normalize_only_ayrac(self) -> None:
        assert normalize(" - _ ") == ""


class TestExcludedEntityNames:
    """ESKİ / İPTAL entity isimlerinin eşleştirme dışı bırakılması."""

    @pytest.mark.parametrize(
        "name",
        [
            "ESKİ Kimya",
            "eski kimya",
            "İPTAL Firma",
            "iptal firma",
            "  ESKİ  Plastik  ",
            "eski-stonex",
            "İptal/Ürün",
        ],
    )
    def test_is_excluded_true(self, name: str) -> None:
        assert is_excluded_entity_name(name) is True

    @pytest.mark.parametrize(
        "name",
        [
            "Eskimo",
            "Kapalı İptal Edilmiş Değil",
            "Normal Firma",
            "Fosforik Asit",
            "",
        ],
    )
    def test_is_excluded_false(self, name: str) -> None:
        assert is_excluded_entity_name(name) is False


# =========================================================================
# Hibrit eşleştirme testleri (fixture-driven)
# =========================================================================


class TestMatcher:
    """match_field fonksiyonu için fixture-driven entegrasyon testleri.

    DB (get_entities, check_alias_exact_match) ve LLM (llm_pick_candidate)
    çağrıları mock'lanmıştır.
    """

    @pytest.mark.parametrize(
        "case_name,case_data",
        [(name, data) for name, data in _load_matching_cases()],
        ids=[name for name, _ in _load_matching_cases()],
    )
    def test_matching_scenario(self, case_name: str, case_data: dict) -> None:
        """Her fixture JSON'daki senaryoyu mock'larla çalıştır."""
        entity_type = EntityType(case_data["entity_type"])
        extracted_text = case_data["extracted_text"]
        mock_aliases = case_data.get("mock_aliases", {})
        mock_entities = case_data.get("mock_entities", [])
        mock_llm_choice = case_data.get("mock_llm_choice")

        # Mock'ları kur
        with (
            patch("src.matching.matcher.check_alias_exact_match") as mock_alias,
            patch("src.matching.matcher.get_entities") as mock_get_entities,
            patch("src.matching.matcher.llm_pick_candidate") as mock_llm,
        ):
            # Alias mock
            def _alias_side(e_type, norm_text):
                return mock_aliases.get(norm_text)
            mock_alias.side_effect = _alias_side

            # Entity list mock
            from src.matching.db_loader import EntityRecord
            mock_get_entities.return_value = [
                EntityRecord(id=e["id"], ad=e["ad"]) for e in mock_entities
            ]

            # LLM mock
            mock_llm.return_value = mock_llm_choice

            # Çalıştır
            result = match_field(entity_type, extracted_text)

        # Doğrulamalar
        expected_action = MatchAction(case_data["expected_action"])
        assert result.action == expected_action, (
            f"{case_name}: beklenen action={expected_action}, alınan={result.action}"
        )

        if case_data["expected_entity_id"] is not None:
            assert result.matched_entity_id == case_data["expected_entity_id"], (
                f"{case_name}: beklenen entity_id={case_data['expected_entity_id']}, "
                f"alınan={result.matched_entity_id}"
            )
        else:
            assert result.matched_entity_id is None, (
                f"{case_name}: entity_id None bekleniyordu, "
                f"alınan={result.matched_entity_id}"
            )

        # Güven skoru kontrolleri
        if "expected_confidence_min" in case_data:
            assert result.confidence >= case_data["expected_confidence_min"], (
                f"{case_name}: confidence >= {case_data['expected_confidence_min']} "
                f"bekleniyordu, alınan={result.confidence}"
            )
        if "expected_confidence_max" in case_data:
            assert result.confidence <= case_data["expected_confidence_max"], (
                f"{case_name}: confidence <= {case_data['expected_confidence_max']} "
                f"bekleniyordu, alınan={result.confidence}"
            )

    def test_alias_exact_match_bypasses_fuzzy_llm(self) -> None:
        """Alias tablosunda tam eşleşme varsa fuzzy/LLM hiç çağrılmamalı."""
        with (
            patch("src.matching.matcher.check_alias_exact_match") as mock_alias,
            patch("src.matching.matcher.get_entities") as mock_get_entities,
            patch("src.matching.matcher.llm_pick_candidate") as mock_llm,
        ):
            mock_alias.return_value = 42
            result = match_field(EntityType.TEDARIKCI, "test")

            assert result.action == MatchAction.AUTO_ACCEPT
            assert result.matched_entity_id == 42
            assert result.confidence == 1.0
            mock_get_entities.assert_not_called()
            mock_llm.assert_not_called()

    def test_unrelated_supplier_selected_by_llm_is_never_auto_accepted(self) -> None:
        """LLM ilgisiz tedarikçiyi seçse bile düşük fuzzy skor otomatik kabul edilmez."""
        from src.matching.db_loader import EntityRecord

        with (
            patch("src.matching.matcher.check_alias_exact_match", return_value=None),
            patch(
                "src.matching.matcher.get_entities",
                return_value=[EntityRecord(id=88, ad="AKAYDIN GERİ KAZANIM")],
            ),
            patch("src.matching.matcher.llm_pick_candidate", return_value=0),
        ):
            result = match_field(EntityType.TEDARIKCI, "HİCRİ ERCİLİ")

        assert result.action == MatchAction.NEW_ENTITY
        assert result.action != MatchAction.AUTO_ACCEPT
        assert result.matched_entity_id is None

    def test_llm_bonus_cannot_promote_medium_fuzzy_score_to_auto_accept(self) -> None:
        """%75 fuzzy skor, eski +0.15 bonusuyla auto_accept olmamalı."""
        from src.matching.db_loader import EntityRecord

        with (
            patch("src.matching.matcher.check_alias_exact_match", return_value=None),
            patch(
                "src.matching.matcher.get_entities",
                return_value=[EntityRecord(id=10, ad="ABC Kimya Sanayi")],
            ),
            patch("src.matching.matcher._fuzzy_candidates") as mock_candidates,
            patch("src.matching.matcher.llm_pick_candidate", return_value=0),
        ):
            from src.matching.models import MatchCandidate

            mock_candidates.return_value = [
                MatchCandidate(
                    entity_id=10,
                    entity_name="ABC Kimya Sanayi",
                    entity_name_normalized="abckimyasanayi",
                    fuzzy_score=75.0,
                )
            ]
            result = match_field(EntityType.TEDARIKCI, "ABC Kimya")

        assert result.action == MatchAction.REVIEW
        assert result.confidence == 0.75

    def test_llm_non_top_candidate_is_not_auto_accepted(self) -> None:
        """LLM ikinci adayı seçerse yüksek skorda bile insan incelemesi gerekir."""
        from src.matching.db_loader import EntityRecord
        from src.matching.models import MatchCandidate

        with (
            patch("src.matching.matcher.check_alias_exact_match", return_value=None),
            patch(
                "src.matching.matcher.get_entities",
                return_value=[EntityRecord(id=1, ad="Firma A"), EntityRecord(id=2, ad="Firma B")],
            ),
            patch("src.matching.matcher._fuzzy_candidates") as mock_candidates,
            patch("src.matching.matcher.llm_pick_candidate", return_value=1),
        ):
            mock_candidates.return_value = [
                MatchCandidate(
                    entity_id=1,
                    entity_name="Firma A",
                    entity_name_normalized="firmaa",
                    fuzzy_score=96.0,
                ),
                MatchCandidate(
                    entity_id=2,
                    entity_name="Firma B",
                    entity_name_normalized="firmab",
                    fuzzy_score=95.0,
                ),
            ]
            result = match_field(EntityType.TEDARIKCI, "Firma")

        assert result.action == MatchAction.REVIEW
        assert result.matched_entity_id == 2

    def test_empty_extracted_text(self) -> None:
        """Boş metin gelirse new_entity dönmeli."""
        with (
            patch("src.matching.matcher.check_alias_exact_match") as mock_alias,
            patch("src.matching.matcher.get_entities") as mock_get_entities,
            patch("src.matching.matcher.llm_pick_candidate") as mock_llm,
        ):
            mock_alias.return_value = None
            mock_get_entities.return_value = []
            mock_llm.return_value = None

            result = match_field(EntityType.TEDARIKCI, "")

            assert result.action == MatchAction.NEW_ENTITY
            assert result.matched_entity_id is None

    def test_excluded_entity_dropped_from_db_load(self) -> None:
        """ERP'den gelen ESKİ/İPTAL kayıtları aday listesine girmemeli."""
        from src.matching.db_loader import EntityRecord, get_entities

        fake_rows = [
            {"id": 1, "ad": "Aktif Tedarikçi"},
            {"id": 2, "ad": "ESKİ Tedarikçi"},
            {"id": 3, "ad": "İPTAL Tedarikçi"},
        ]
        with patch("src.matching.db_loader.fetch_all", return_value=fake_rows):
            records = get_entities(EntityType.TEDARIKCI)

        assert {r.id for r in records} == {1}

    def test_fuzzy_candidates_skip_excluded(self) -> None:
        """Fuzzy aday üretiminde ESKİ/İPTAL kayıtları dışlanmalı."""
        from src.matching.db_loader import EntityRecord
        from src.matching.matcher import _fuzzy_candidates

        entities = [
            EntityRecord(id=1, ad="Aktif Kimya"),
            EntityRecord(id=2, ad="ESKİ Kimya"),
        ]
        candidates = _fuzzy_candidates("Aktif Kimya", entities)
        assert {c.entity_id for c in candidates} == {1}

    def test_alias_match_to_excluded_entity_is_rejected(self) -> None:
        """Alias tablosu ESKİ/İPTAL entity'ye yönlendiyse eşleşme reddedilmeli."""
        from src.matching.db_loader import EntityRecord

        with (
            patch("src.matching.matcher.check_alias_exact_match", return_value=99),
            patch(
                "src.matching.matcher._resolve_entity_name",
                return_value="İPTAL Tedarikçi",
            ),
            patch(
                "src.matching.matcher.get_entities",
                return_value=[EntityRecord(id=1, ad="Aktif Tedarikçi")],
            ) as mock_get_entities,
            patch("src.matching.matcher.llm_pick_candidate", return_value=0) as mock_llm,
        ):
            result = match_field(EntityType.TEDARIKCI, "iptal tedarikçi")

        assert result.matched_entity_id != 99
        assert result.action != MatchAction.AUTO_ACCEPT
        # Alias reddedildiği için fuzzy ve LLM adımları çalışmalı.
        mock_get_entities.assert_called_once()
        mock_llm.assert_called_once()

    def test_fuzzy_candidates_excluded_entity_not_recommended(self) -> None:
        """Fuzzy skor yüksek olsa bile ESKİ/İPTAL kayıt aday olarak çıkmamalı."""
        from src.matching.db_loader import EntityRecord
        from src.matching.matcher import _fuzzy_candidates

        entities = [
            EntityRecord(id=11, ad="ESKİ Fosforik Asit"),
            EntityRecord(id=12, ad="Fosforik Asit"),
        ]
        candidates = _fuzzy_candidates("Fosforik Asit", entities)
        assert {c.entity_id for c in candidates} == {12}


class TestDbLoader:
    """ERP entity sorgularında doğru referans ID kolonunu doğrular."""

    def test_supplier_entities_use_tid_as_id(self) -> None:
        """Tedarikçi aday ID'si ERP.tedarikciler.tid alanından gelmeli."""
        from src.matching.db_loader import get_entities

        with patch("src.matching.db_loader.fetch_all", return_value=[]) as mock_fetch_all:
            get_entities(EntityType.TEDARIKCI)

        sql = mock_fetch_all.call_args.args[0]
        assert "SELECT tid AS id" in sql
        assert "FROM ERP.tedarikciler" in sql

    def test_supplier_alias_name_is_resolved_by_tid(self) -> None:
        """Alias ID'sinden firma adı aranırken tid kullanılmalı."""
        with (
            patch("src.matching.matcher.check_alias_exact_match", return_value=737),
            patch(
                "src.matching.matcher.fetch_one",
                return_value={"ad": "HİCRİ ERCİLİ"},
            ) as mock_fetch,
        ):
            result = match_field(EntityType.TEDARIKCI, "HİCRİ ERCİLİ")

        sql, params = mock_fetch.call_args.args
        assert "WHERE tid = %s" in sql
        assert params == (737,)
        assert result.matched_entity_id == 737
        assert result.matched_entity_name == "HİCRİ ERCİLİ"
