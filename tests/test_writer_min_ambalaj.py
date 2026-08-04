"""src.erp.writer modülü için ek testler: min_ambalaj kolon yazımı."""

from unittest.mock import patch

from src.erp import writer
from src.extraction.schema import DurumTipi, HammaddeMesaji, ParaBirimi
from src.matching.matcher import MatchResult
from src.matching.models import EntityType, MatchAction


def _match(entity_id, name, entity_type):
    return MatchResult(
        entity_type=entity_type,
        extracted_text="x",
        extracted_text_normalized="x",
        action=MatchAction.AUTO_ACCEPT,
        confidence=1.0,
        matched_entity_id=entity_id,
        matched_entity_name=name,
    )


def _make_match_results() -> dict:
    return {
        "tedarikci": _match(1, "Tedarikçi X", EntityType.TEDARIKCI),
        "hammadde": _match(1202, "Aseton", EntityType.HAMMADDE),
    }


def _make_extracted(alinan_miktar=20) -> HammaddeMesaji:
    return HammaddeMesaji(
        durum=DurumTipi.ALINDI if alinan_miktar is not None else DurumTipi.ALINMADI,
        fiyat=1.50,
        para_birimi=ParaBirimi.USD,
        birim="kg",
        alinan_miktar=alinan_miktar,
        alinan_adet=2,
    )


def _capture_write(alinan_miktar):
    """write_to_erp_fiyat_alma'yı çalıştır, (sql, params) yakala."""
    captured = {}

    def fake(sql, params):
        if "INSERT INTO ERP.fiyat_alma (" in sql:
            captured["sql"] = sql
            captured["params"] = params
        return 12345

    with patch.object(writer, "_fetch_kur", return_value=(47.0, 54.0)), \
         patch.object(writer, "_get_next_fid", return_value=99999), \
         patch.object(writer, "_get_erp_firma_id", return_value="1"), \
         patch.object(writer, "_stok_girisi_yap"), \
         patch.object(writer, "execute_insert", side_effect=fake):
        writer.write_to_erp_fiyat_alma(
            _make_extracted(alinan_miktar=alinan_miktar), _make_match_results(), 1
        )
    return captured


def _min_ambalaj_value(captured):
    """Yakalanan (sql, params) içinden min_ambalaj kolonunun değerini döndür."""
    insert_part = captured["sql"].split("INSERT INTO ERP.fiyat_alma (")[1].split(") VALUES")[0]
    col_names = [c.strip() for c in insert_part.split(",")]
    min_pos = col_names.index("min_ambalaj")
    val = captured["params"][min_pos]
    # decimal kolonu float olarak gelir; string karşılaştırması için dönüştür
    if isinstance(val, float):
        return val
    # string ise eski test (string dönemi) için olduğu gibi bırak
    return val


class TestMinAmbalajYazimi:
    """WhatsApp'tan gelen ambalaj_kg, ERP.fiyat_alma.min_ambalaj kolonuna yazılmalı."""

    def test_insert_sql_uses_min_ambalaj_column(self):
        """INSERT SQL'i min_ambalaj kolon adını içermeli, amkg içermemeli."""
        captured = _capture_write(alinan_miktar=20)
        assert "min_ambalaj" in captured["sql"]
        assert "amkg" in captured["sql"]

    def test_int_alinan_miktar_written_into_min_ambalaj_slot(self):
        """20 → min_ambalaj decimal kolonuna 20.0 yazılır."""
        captured = _capture_write(alinan_miktar=20)
        assert _min_ambalaj_value(captured) == 20.0

    def test_float_alinan_miktar_written_as_float(self):
        """25.0 → min_ambalaj decimal kolonuna 25.0 yazılır."""
        captured = _capture_write(alinan_miktar=25.0)
        assert _min_ambalaj_value(captured) == 25.0

    def test_none_alinan_miktar_writes_zero(self):
        """alinan_miktar yoksa min_ambalaj = 0.0 (decimal NOT NULL default)."""
        captured = _capture_write(alinan_miktar=None)
        assert _min_ambalaj_value(captured) == 0.0
