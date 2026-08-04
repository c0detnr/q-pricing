-- Migration 0002: Tedarikçi eşleştirme ID'lerini ERP.tedarikciler.tid değerine çevir
-- entity_aliases.entity_id daha önce ERP.tedarikciler.tedarikci_id tutuyordu.
-- ERP.fiyat_alma.tedarikci alanı tid beklediği için mevcut aliaslar dönüştürülür.

UPDATE entity_aliases AS ea
JOIN ERP.tedarikciler AS t
  ON t.tedarikci_id = ea.entity_id
SET ea.entity_id = t.tid
WHERE ea.entity_type = 'tedarikci';
