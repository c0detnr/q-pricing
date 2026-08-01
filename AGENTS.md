# AGENTS.md

## Proje
WhatsApp hammadde fiyat mesajlarını OpenRouter LLM ile parse edip MySQL ERP'ye yazan otomasyon. Mimari/veri akışı detayları: `whatsapp-erp-entegrasyon-prd.md`.

## Ortam & Komutlar
- Windows, `uv` paket yönetimi, `.venv` sanal ortam
- Kurulum: `uv sync`
- Pipeline çalıştırma: `uv run python -m src.main`
- Web arayüzü: `uv run uvicorn src.web.app:app --reload`
- Bağımlılık: `uv add <paket>` · dev: `uv add --dev pytest ruff`

## Test
- Yazılan her fonksiyon/modül için aynı işte pytest testi de yazılmalı — testsiz kod tamamlanmış sayılmaz.
- LLM ve DB çağrıları mock'lanmalı, testler gerçek API/DB'ye bağlanmadan çalışmalı.
- Extraction/matching testleri `tests/fixtures/`'daki örnek mesaj + beklenen JSON çiftlerini kullanmalı.
- Çalıştırma: `uv run pytest`

## Windows Tuzağı
`mysqlclient` **kullanma** — C derleyici gerektirir, Windows'ta kurulum sorunu çıkarır. Bunun yerine `mysql-connector-python` veya `PyMySQL` kullan.

## Yapı
```
src/
  db/          # config + MySQL connection pool
  extraction/  # LLM extraction (OpenRouter)
  matching/    # fuzzy + LLM entity matching
  erp/         # ERP'ye yazma
  web/         # Web arayüzü (ingestion + review UI)
  pipeline.py  # orchestration
  main.py      # giriş noktası
tests/fixtures/  # örnek mesaj + beklenen JSON çiftleri
```

## .env
```
OPENROUTER_API_KEY=
OPENROUTER_MODEL=google/gemini-2.0-flash-lite-001
MYSQL_HOST=localhost
MYSQL_PORT=3306
MYSQL_USER=
MYSQL_PASSWORD=
MYSQL_DATABASE=q_pricing
PIPELINE_POLL_INTERVAL_SECONDS=60
AUTO_ACCEPT_THRESHOLD=0.85
```
Commit etme.

## Kritik İş Mantığı (PRD §8-9)
- `Alındı`/`Alınmadı` ve `Usd kg`/`Euro kg`/`TL kg`: hangisinde `x` varsa geçerli olan odur.
- Ondalık virgül: `1,88` → `1.88`.
- Türkçe karakterler normalize edilmeden string karşılaştırma yapma (İ/I, ş/s, ç/c, ğ/g, ü/u, ö/o).
- Eşleştirmede önce `entity_aliases` tablosunda tam eşleşmeye bak, yoksa rapidfuzz + LLM final-karar akışına geç.
- LLM emin değilse alan `null` kalsın, uydurma.

## Kod Kalitesi
- Logging: `print()` değil `logging` modülü — her pipeline adımını `source_message_id` ile logla, hata ayıklamayı kolaylaştırır.
- Config: env değişkenlerini dağınık `os.getenv()` yerine tek bir `config.py`'de topla (`pydantic-settings` önerilir).
- Dış çağrılarda (OpenRouter, MySQL) timeout + retry/backoff kullan (`tenacity`) — ağ hatasında pipeline çökmesin.
- Genel `except Exception` ile hata yutma; anlamlı custom exception'lar tanımla (`ExtractionError`, `MatchingError`).
- Her public fonksiyon/sınıfa kısa docstring (ne yapar, ne döner).
- DB şema değişiklikleri versiyonlu migration dosyalarıyla yapılır (`migrations/0001_....sql`) — elle `ALTER TABLE` atılmaz.
- Git commit mesajları Conventional Commits formatında (`feat:`, `fix:`, `refactor:`).

## Yapılmaması Gerekenler
- API key kodda değil, sadece `.env`'de.
- LLM JSON'u Pydantic doğrulaması olmadan SQL'e yazılmaz; parametreli sorgu kullan.
- Düşük güvenli eşleşme sessizce otomatik kabul edilmez — review kuyruğuna düşer.
