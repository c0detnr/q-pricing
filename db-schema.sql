-- ============================================================================
-- q-pricing Veritabanı Şeması
-- Kaynak: PRD §12 — WhatsApp Hammadde Fiyat Otomasyonu
-- ============================================================================

-- ---------------------------------------------------------------------------
-- ERP Mevcut Tablolar (PRD §12 — "sizde muhtemelen zaten var")
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS tedarikciler (
    id INT AUTO_INCREMENT PRIMARY KEY,
    ad VARCHAR(255) NOT NULL UNIQUE,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS hammaddeler (
    id INT AUTO_INCREMENT PRIMARY KEY,
    ad VARCHAR(255) NOT NULL UNIQUE,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS ambalajlar (
    id INT AUTO_INCREMENT PRIMARY KEY,
    ad VARCHAR(255) NOT NULL UNIQUE,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS fiyat_kayitlari (
    id INT AUTO_INCREMENT PRIMARY KEY,
    tedarikci_id INT NOT NULL,
    hammadde_id INT NOT NULL,
    ambalaj_id INT NULL,
    fiyat DECIMAL(12,4) NOT NULL,
    para_birimi ENUM('USD','EUR','TL') NOT NULL,
    birim VARCHAR(20) DEFAULT 'kg',
    durum ENUM('alinmadi','alindi','alindi_yolda','belirsiz') NOT NULL,
    mensei VARCHAR(100),
    marka VARCHAR(100),
    kdv_haric BOOLEAN DEFAULT TRUE,
    ambalaj_kg DECIMAL(10,2),
    teslim_yeri VARCHAR(255),
    odeme_sekli VARCHAR(100),
    fiyat_gecerlilik_gun INT,
    alici_firma_raw VARCHAR(255),
    musteri_adi_raw VARCHAR(255),
    kaynak_message_id VARCHAR(255),
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (tedarikci_id) REFERENCES tedarikciler(id),
    FOREIGN KEY (hammadde_id) REFERENCES hammaddeler(id),
    FOREIGN KEY (ambalaj_id) REFERENCES ambalajlar(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------------
-- Yeni Tablolar (PRD §12 — "Yeni Eklenmesi Gerekenler")
-- ---------------------------------------------------------------------------

-- Ham mesajların ve işlem durumunun tutulduğu tablo
CREATE TABLE IF NOT EXISTS staging_messages (
    id INT AUTO_INCREMENT PRIMARY KEY,
    source_message_id VARCHAR(255) UNIQUE,
    source_remote_jid VARCHAR(255) NULL,
    raw_text TEXT NOT NULL,
    received_at DATETIME,
    status ENUM('ignored','pending','extracted','matched','review','inserted','failed') DEFAULT 'pending',
    llm_extraction_json JSON,
    match_result_json JSON,
    erp_record_id INT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Öğrenen eşanlamlı isim tablosu (PRD §9.2)
CREATE TABLE IF NOT EXISTS entity_aliases (
    id INT AUTO_INCREMENT PRIMARY KEY,
    entity_type ENUM('tedarikci','hammadde','ambalaj') NOT NULL,
    alias_text_normalized VARCHAR(255) NOT NULL,
    entity_id INT NOT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uq_alias (entity_type, alias_text_normalized)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Q-Pricing otomatik eşleştirmesinden çıkarılan ERP ürünleri
CREATE TABLE IF NOT EXISTS product_match_exclusions (
    product_id INT PRIMARY KEY
) ENGINE=InnoDB;

-- Düşük güvenli / yeni kayıt gerektiren durumlar için onay kuyruğu (PRD §10)
CREATE TABLE IF NOT EXISTS match_review_queue (
    id INT AUTO_INCREMENT PRIMARY KEY,
    staging_message_id INT NOT NULL,
    field_type ENUM('tedarikci','hammadde','ambalaj') NOT NULL,
    extracted_text VARCHAR(255),
    candidate_matches_json JSON,
    resolved_entity_id INT NULL,
    resolved_by VARCHAR(100) NULL,
    resolved_at DATETIME NULL,
    FOREIGN KEY (staging_message_id) REFERENCES staging_messages(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------------
-- Örnek ERP verisi (geliştirme/test için)
-- ---------------------------------------------------------------------------
INSERT INTO tedarikciler (ad) VALUES
    ('ZA-UX Kimya'),
    ('Hicri Ercili'),
    ('Aker Kimya'),
    ('Mega Kimya'),
    ('Lüx Kimya')
ON DUPLICATE KEY UPDATE ad = ad;

INSERT INTO hammaddeler (ad) VALUES
    ('Farma Gliserin'),
    ('Fosforik Asit %85 Teknik'),
    ('Formaldehit %37'),
    ('Sitrik Asit'),
    ('Üre')
ON DUPLICATE KEY UPDATE ad = ad;

INSERT INTO ambalajlar (ad) VALUES
    ('IBC'),
    ('IBX'),
    ('Torba'),
    ('Varil'),
    ('Big Bag')
ON DUPLICATE KEY UPDATE ad = ad;
