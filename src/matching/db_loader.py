"""Veritabanından entity verilerini çekme ve alias tablosu sorgulama.

PRD §9.1 Adım 2 için entity önbelleği + PRD §9.2 için alias tam eşleşme.
Tüm DB çağrıları src.db.connection üzerinden yapılır.
"""

import logging
from dataclasses import dataclass
from typing import Optional

from src.db.connection import execute_insert, fetch_all, fetch_one
from src.matching.models import EntityType
from src.matching.normalizer import is_excluded_entity_name

logger = logging.getLogger(__name__)


@dataclass
class EntityRecord:
    """Bir entity satırı (id + ad)."""
    id: int
    ad: str


# ERP tablo eşlemesi: (full_table_name, ERP referans ID kolonu, name_column)
# Tedarikçi için ERP.fiyat_alma.tedarikci alanının beklediği değer `tid`'dir.
_TABLE_MAP = {
    EntityType.TEDARIKCI: ("ERP.tedarikciler", "tid", "firma_adi"),
    EntityType.HAMMADDE: ("ERP.urunler", "urun_id", "isim"),
    EntityType.AMBALAJ: ("ERP.ambalajlar", "ambalaj_id", "isim"),
}

# Ek filtre: sadece aktif/sil_inmemiş kayıtları getir
_FILTER_MAP = {
    EntityType.TEDARIKCI: " AND sil = 0",
    EntityType.HAMMADDE: " AND sil = 0 AND onay = 1 AND recete = 0",
    EntityType.AMBALAJ: "",  # ambalajlarda sil/onay yok
}


def _fetch_all_from_table(table_info: tuple[str, str, str]) -> list[EntityRecord]:
    """Belirtilen ERP tablosundaki tüm id, name çiftlerini çek.

    Args:
        table_info: (full_table_name, id_column, name_column)

    Returns:
        EntityRecord listesi
    """
    full_table, id_col, name_col = table_info
    # Aktif/kullanılabilir kayıtları filtrele
    filter_sql = _FILTER_MAP.get(EntityType.TEDARIKCI, "")
    # entity_type'ı doğru bulmak için _TABLE_MAP'i ters çevir
    for etype, tinfo in _TABLE_MAP.items():
        if tinfo[0] == full_table:
            filter_sql = _FILTER_MAP.get(etype, "")
            break
    query = f"SELECT {id_col} AS id, {name_col} AS ad FROM {full_table} WHERE 1=1{filter_sql}"
    if full_table == "ERP.urunler":
        query += (
            " AND NOT EXISTS (SELECT 1 FROM product_match_exclusions AS excluded "
            "WHERE excluded.product_id = urunler.urun_id)"
        )
    rows = fetch_all(query)
    return [
        EntityRecord(id=row["id"], ad=row["ad"])
        for row in rows
        if not is_excluded_entity_name(row["ad"])
    ]


def _fetch_aliases(entity_type: EntityType) -> dict[str, int]:
    """entity_aliases tablosundaki tüm kayıtları çek.

    Args:
        entity_type: Varlık tipi (tedarikci / hammadde / ambalaj)

    Returns:
        {normalize_edilmiş_alias: entity_id} sözlüğü
    """
    rows = fetch_all(
        "SELECT alias_text_normalized, entity_id FROM entity_aliases WHERE entity_type = %s",
        (entity_type.value,),
    )
    return {row["alias_text_normalized"]: row["entity_id"] for row in rows}


def _insert_alias(entity_type: EntityType, alias_normalized: str, entity_id: int) -> None:
    """entity_aliases tablosuna yeni alias ekle (upsert).

    Aynı (entity_type, alias_text_normalized) varsa güncelleme yapmaz
    (UNIQUE constraint + IGNORE ile sessizce atlar).

    Args:
        entity_type: Varlık tipi
        alias_normalized: normalize edilmiş alias metni
        entity_id: Eşleşen entity ID
    """
    execute_insert(
        "INSERT IGNORE INTO entity_aliases (entity_type, alias_text_normalized, entity_id) "
        "VALUES (%s, %s, %s)",
        (entity_type.value, alias_normalized, entity_id),
    )
    logger.debug(
        "Alias kaydedildi (veya zaten vardı): type=%s alias=%s -> entity_id=%d",
        entity_type.value, alias_normalized, entity_id,
    )


def get_entities(entity_type: EntityType) -> list[EntityRecord]:
    """Bir entity tipindeki tüm kayıtları ERP veritabanından çek.

    Args:
        entity_type: tedarikci / hammadde / ambalaj

    Returns:
        EntityRecord listesi
    """
    table_info = _TABLE_MAP[entity_type]
    return _fetch_all_from_table(table_info)


def check_alias_exact_match(
    entity_type: EntityType,
    normalized_text: str,
) -> Optional[int]:
    """entity_aliases tablosunda tam eşleşme ara.

    PRD §9.2: Önce alias tablosunda tam eşleşmeye bak.
    Bulunursa direkt entity_id döndür, fuzzy/LLM adımına gerek kalmaz.

    Args:
        entity_type: Varlık tipi
        normalized_text: normalize edilmiş metin

    Returns:
        Eşleşen entity_id veya None
    """
    query = (
        "SELECT entity_id FROM entity_aliases "
        "WHERE entity_type = %s AND alias_text_normalized = %s"
    )
    if entity_type == EntityType.HAMMADDE:
        query += (
            " AND NOT EXISTS (SELECT 1 FROM product_match_exclusions AS excluded "
            "WHERE excluded.product_id = entity_aliases.entity_id)"
        )
    row = fetch_one(query, (entity_type.value, normalized_text))
    if row:
        logger.debug(
            "Alias tam eşleşme: type=%s text=%s -> entity_id=%d",
            entity_type.value, normalized_text, row["entity_id"],
        )
        return row["entity_id"]
    return None


def save_alias(entity_type: EntityType, alias_normalized: str, entity_id: int) -> None:
    """İnsan onayı sonrası alias tablosuna kaydet (öğrenme döngüsü).

    PRD §9.2: Bir insan bir kez onayladığında, bu eşleşme alias tablosunda
    saklanır. Bir sonraki sefer anında eşleşir.

    Args:
        entity_type: Varlık tipi
        alias_normalized: normalize edilmiş alias metni
        entity_id: Eşleşen entity ID
    """
    _insert_alias(entity_type, alias_normalized, entity_id)
    logger.info(
        "Alias kaydedildi: type=%s alias=%s -> entity_id=%d",
        entity_type.value, alias_normalized, entity_id,
    )
