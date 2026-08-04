-- settings tablosu: key/value JSON yapısı, web UI üzerinden
-- Evolution API ayarlarını saklamak için kullanılır.
-- .env değerlerini override eder, restart gerekmez.
CREATE TABLE IF NOT EXISTS settings (
    `key` VARCHAR(100) PRIMARY KEY,
    `value` JSON NOT NULL,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
);

-- Evolution ayarları için ön tanımlı key'ler:
--   evolution.instance_name   -> "emir" (string)
--   evolution.group_jids      -> ["jid1@c.us", "jid2@c.us"] (JSON array)
--   evolution.url             -> "http://192.168.1.205" (string)
--   evolution.api_key         -> "..." (string)