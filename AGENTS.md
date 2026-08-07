# AGENTS.md

Use /caveman skill in every session of start

## Proje
WhatsApp hammadde fiyat mesajlarını OpenRouter LLM ile parse edip **aynı MySQL sunucusundaki ERP veritabanına** (`ERP.fiyat_alma`) yazan otomasyon.

- Entity matching (tedarikçi/ürün/ambalaj) doğrudan **ERP.tedarikciler**, **ERP.urunler**, **ERP.ambalajlar** tablolarını sorgular.
- q-pricing'in kendi local tabloları (tedarikciler, hammaddeler, ambalajlar) sadece FK referansı için kullanılır.
- Aynı anda 2 hedefe yazar: `q-pricing.fiyat_kayitlari` (local FK ile) + `ERP.fiyat_alma` (ERP ID'leri ile).
- Aynı MySQL sunucusu, aynı bağlantı havuzu.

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
  db/          # config + MySQL connection pool (q-pricing DB + ERP DB aynı havuz)
  extraction/  # LLM extraction (OpenRouter → DeepSeek V4 Flash)
  matching/    # entity matching — ERP tablolarını sorgular
    db_loader.py   # ERP.tedarikciler / ERP.urunler / ERP.ambalajlar
    matcher.py     # alias → fuzzy → LLM final karar
    normalizer.py  # Türkçe karakter normalize
    llm_matcher.py # OpenRouter ile aday seçimi
  erp/         # ERP'ye yazma
    writer.py      # fiyat_kayitlari + ERP.fiyat_alma çift yazım
  web/         # Web arayüzü (ingestion + review UI)
  pipeline.py  # orchestration
  main.py      # giriş noktası
tests/fixtures/  # örnek mesaj + beklenen JSON çiftleri
```

## .env
```
OPENROUTER_API_KEY=
OPENROUTER_MODEL=deepseek/deepseek-v4-flash
MYSQL_HOST=192.168.1.66
MYSQL_PORT=3306
MYSQL_USER=
MYSQL_PASSWORD=
MYSQL_DATABASE=q-pricing
PIPELINE_POLL_INTERVAL_SECONDS=60
AUTO_ACCEPT_THRESHOLD=0.85

# mem0 (öğrenen bellek katmanı)
MEM0_ENABLED=true
MEM0_API_KEY=
MEM0_EMBEDDING_API_KEY=
MEM0_VECTOR_STORE_PATH=
```
Commit etme.

## Kritik İş Mantığı

### Mesaj Extraction (PRD §8)
- Şablonda 3 checkbox var: `Alındı`, `Alınmadı`, `Alındı Yolda`. Hangisinde `x` varsa durum odur:
  - `Alındı: x` → `alindi` (irsaliye var, stok girişi yapılır)
  - `Alındı Yolda: x` → `alindi_yolda` (satın alındı ama henüz yolda; stok girişi yapılmaz)
  - `Alınmadı: x` → `alinmadi` (sadece fiyat teklifi)
  - Hiçbiri işaretli değilse → `belirsiz` (insan onayına düşer)
- `Usd kg`/`Euro kg`/`TL kg`: hangisinde `x` varsa geçerli.
- Ondalık virgül: `1,88` → `1.88`.
- Türkçe karakter normalize edilmeden karşılaştırma yapma.
- LLM emin değilse alan `null` kalsın, uydurma.

### Entity Matching — ERP Tabloları (PRD §9, Değiştirildi)
**Kritik:** Artık ERP veritabanındaki gerçek tablolar sorgulanıyor.

Aynı tablo eşlemesi **3 yerde** kullanılır — biri güncellenirse diğer ikisi de güncellenmeli:
- `src/matching/db_loader.py` (`_TABLE_MAP` + `_FILTER_MAP`) — pipeline matching
- `src/web/app.py` (`_ENTITY_SEARCH_MAP`) — onay kuyruğu AJAX search
- `src/ingestion/prefilter.py` (`_ENTITY_CHECK_MAP`) — ön filtre

| Entity | ERP Tablosu | ID Kolonu | İsim Kolonu | Filtre |
|---|---|---|---|---|
| tedarikci | `ERP.tedarikciler` | `tid` | `firma_adi` | `sil=0` |
| hammadde | `ERP.urunler` | `urun_id` | `isim` | `sil=0 AND onay=1` |
| ambalaj | `ERP.ambalajlar` | `ambalaj_id` | `isim` | (yok) |
| firma (alıcı) | `ERP.firma_isimleri` | `firma_isim_id` | `firma_isim` + `unvan` | `firma_isim_id IS NOT NULL` |

**Not:** `firma` entity'si sadece onay kuyruğu AJAX search'te aranır; pipeline matching'de `_get_erp_firma_id()` writer içinde normalize + cache ile çözülür, review kuyruğuna düşmez.

Akış:
1. Normalize et (`normalizer.py` — Türkçe karakter + ayraç)
2. `entity_aliases` tablosunda tam eşleşme ara (PRD §9.2)
3. Bulunamazsa rapidfuzz + LLM (OpenRouter) final karar

- Tedarikçi eşleştirmelerinde `matched_entity_id`, `ERP.tedarikciler.tid` değeridir; `tedarikci_id` kullanılmaz.
- `ERP.fiyat_alma.tedarikci` alanına tedarikçi `tid` değeri yazılır.
- Alias tablosundaki tedarikçi `entity_id` değerleri de `tid` semantiğindedir.

### ESKİ / İPTAL Entity Dışlama Kuralı
- ERP’deki `tedarikçi` / `ürün` / `ambalaj` isimleri `"ESKİ"` ya da `"İPTAL"` kelimesiyle başlıyorsa (büyük-küçük harf, baştaki boşluk, Türkçe karakter ve ayraç farklarına bakılmaksızın) eşleştirme adayı **asla** olamaz.
- Uygulama 3 savunma katmanıyla korunur:
  1. `db_loader.get_entities()` — ERP’den gelen liste filtrelenir (`is_excluded_entity_name`).
  2. `matcher._fuzzy_candidates()` — fuzzy aday üretiminden önce ikinci kez filtrelenir.
  3. `matcher.match_field()` — alias eşleşmesinin adreslediği entity `ESKİ/İPTAL` ise eşleşme reddedilir, fuzzy/LLM akışına düşer.
- "Eskimo" gibi başında `eski` alt dizisi olup kelime olarak farklı olan isimler hariç tutulur (kelime sınırı kontrol edilir).

### ERP.fiyat_alma Yazımı
- `ERP.fiyat_alma` tablosu 67 sütunlu, birçok NOT NULL alan var.
- Writer (`writer.py`) tüm NOT NULL alanları default değerlerle doldurur:
  - varchar → `""`
  - int/decimal → `0`
  - date → `datetime.date.today()`
  - `kayit_tarihi` → SQL default CURRENT_TIMESTAMP kullanılsın diye kolon listesinden çıkarıldı
- `al_sat_tarih` NOT NULL → bugünün tarihi yazılır
- **Fiyat USD standardı (2026-08-03):**
  - `fiyat` (decimal) + `para_birimi` = daima `"usd"` (lowercase)
  - `orj_fiyat` = mesajdaki ham fiyat (USD/EUR/TL neyse)
  - `eur_kur`, `usd_kur` = `apiKur`'dan çekilen değerler (günlük cache + 1 saat TTL)
  - Kur API başarısızsa `eur_kur=usd_kur=0`, fiyat ham yazılır, `logger.warning` atar
  - `_convert_to_usd()` saf fonksiyon: USD passthrough, TL=`fiyat/usd_kur`, EUR=`fiyat*(eur_kur/usd_kur)`
- `satin_alindi`: alici_firma_raw'dan çözülür (mega→1, rex→8, vs)
- `kim_icin`: musteri_adi_raw
- `amkg`: ambalaj_kg string
- `tedarikci_isim` / `urun_isim`: matched entity name
- `to_mus`: alici_firma_raw
- `user`: `ERP_AI_USER_ID = 100` (ERP.users.nick='ai', isim='AI') — tüm insert'ler daima bu kullanıcı adına yazılır
- **`satin_alindi` ve `ayol` kolonları** (PRD'de yok, ERPJS'ten geldi — `erp.fiyat-al.AGENTS.md`):
  - `satin_alindi="1"`: ürün satın alındı (`alindi` veya `alindi_yolda`)
  - `ayol="1"`: yolda (henüz irsaliye yok, `_stok_girisi_yap` atlanır)
  - `alindi` → `satin_alindi="1"`, `ayol="0"`, stok girişi tetiklenir
  - `alindi_yolda` → `satin_alindi="1"`, `ayol="1"`, stok girişi **yapılmaz**
  - `alinmadi` → `satin_alindi="0"`, `ayol="0"`
  - Her iki alındı durumu da `alinan_miktar`/`alinan_adet` zorunlu kılar (writer erken `ValueError` fırlatır)

### Kur API
- URL: `http://192.168.1.66/erp/cron/apiKur`
- Response: `{"usd":{"0":"47.4305"}, "eur":{"0":"54.5822"}, "x":{"0":"1.1508"}, "kur_id":0}`
- Pandas `to_dict()` formatı (key="0" + string value) olduğu gibi kullanılır
- `_fetch_kur()` modül düzeyinde `_kur_cache` dict tutar, key = bugünün tarihi
- TTL = 1 saat; aynı gün içinde API tekrar çağrılmaz
- Hata: `logger.warning` + `(0.0, 0.0)` döner

## Kod Kalitesi
- Logging: `print()` değil `logging` modülü — her pipeline adımını `source_message_id` ile logla, hata ayıklamayı kolaylaştırır.
- Config: env değişkenlerini dağınık `os.getenv()` yerine tek bir `config.py`'de topla (`pydantic-settings` önerilir).
- Dış çağrılarda (OpenRouter, MySQL) timeout + retry/backoff kullan (`tenacity`) — ağ hatasında pipeline çökmesin.
- Genel `except Exception` ile hata yutma; anlamlı custom exception'lar tanımla (`ExtractionError`, `MatchingError`).
- Her public fonksiyon/sınıfa kısa docstring (ne yapar, ne döner).
- DB şema değişiklikleri versiyonlu migration dosyalarıyla yapılır (`migrations/0001_....sql`) — elle `ALTER TABLE` atılmaz.
- Git commit mesajları Conventional Commits formatında (`feat:`, `fix:`, `refactor:`).

## Tamamlanan Görevler
- [x] Entity matching ERP tablolarına yönlendirildi (`db_loader.py`)
- [x] ERP.fiyat_alma double-writer eklendi (`writer.py` — local + ERP çift yazım)
- [x] entity_aliases tablosu yaygın eşleşmelerle dolduruldu (tedarikçi, ürün, ambalaj)
- [x] Alıcı firma çözümleme: mega→MZ(1), REX(8) vb.
- [x] Manual INSERT ile 5 ERP kaydı test edildi (fid 20878-20882)
- [x] Web arayüzü ERP entegrasyonu tamamlandı:
  - `/messages` POST → pipeline + ERP arama sonuçlarını loglar (`_enrich_staging_with_erp_info`)
  - `/messages/{id}` → sayfasında ERP eşleşme detay kartı gösterilir
  - `/review/{id}/resolve` → onaylanınca `write_to_erp_fiyat_alma` ile ERP'ye yazar
- [x] Web arayüzü tüm importları güncellendi (HammaddeMesaji, MatchResult, EntityType, write_to_erp_fiyat_alma)
- [x] Evolution API webhook entegrasyonu eklendi (`src/ingestion/evolution.py` + `evolution_setup.py`)
  - `POST /evolution/webhook` → MESSAGES_UPSERT al → staging → pipeline
  - Grup JID filtresi, secret doğrulama, idempotent INSERT, arka plan pipeline tetikleme
  - `is_evolution_enabled()` korumasıyla config doluysa otomatik mount
  - 27 yeni test (text extraction, payload şeması, filtre, secret, idempotency, setup)
- [x] OpenRouter JSON parse kurtarma katmanı eklendi (`extractor.py`)
  - `_extract_json_object`: ```json``` fence + açıklama metni + balanced-brace scan
  - `_call_openrouter_with_repair`: Pydantic validation hatasında tek seferlik re-prompt
  - `_is_schema_validation_error`: network/parse hatasını re-prompt'tan ayırır
  - 15 yeni unit test (fence, escape, re-prompt akışı)
- [x] ERP `ESKİ` / `İPTAL` ile başlayan entity kayıtları eşleştirme dışına çıkarıldı (`matching/normalizer.py:is_excluded_entity_name` + `db_loader.get_entities` + `matcher._fuzzy_candidates` + alias post-check). 12 yeni matching testi (kelime sınırı, db filtresi, fuzzy filtresi, alias reddi).
- [x] Entity alias kalıcı önbelleği tamamlandı: AUTO_ACCEPT sonuçları `pipeline._save_match_result` içinde `entity_aliases`'a yazılır; review onayı `web.app.resolve_review` approve branch'inde yine `save_alias` çağırır. Yeni mesaj aynı (normalize eşdeğer) metinle geldiğinde `check_alias_exact_match` anında AUTO_ACCEPT döner, fuzzy/LLM atlanır, review kuyruğuna düşmez. `save_alias` hata toleranslı: DB hatası pipeline'ı çökertmez. 8 yeni test (`tests/test_review_persistence.py`), full suite 227 yeşil.

## Aktif Görevler / Bilinen Sorunlar
- [ ] Pipeline'daki NOT NULL ERP kolonları (`kayit_tarihi`, `marka`, `mensei`, vs.) çözüldü — writer default değerler atar
- [ ] Local `fiyat_kayitlari` FK'sı local tablolara referans verir → matched_entity_name ile _get_or_create yapılır
- [ ] mem0 devre dışı (chromadb eksik) — zararsız uyarı
- [ ] Web arayüzü test edilecek
- [ ] `tests/test_matching.py` 4 fixture testi önceden başarısızdı (LLM/fuzzy beklentileri değişti) — reprodüksiyonu teyit edildi, bilinen sorun
- [x] OpenRouter JSON parse hatası kökü çözüldü (`extractor.py`): `_extract_json_object` markdown fence / açıklama metni / balanced-brace scan ile içerikten JSON çeker; Pydantic validation hatasında `_call_openrouter_with_repair` ile tek seferlik "sadece JSON" re-prompt atar. Network/parse hataları re-prompt'a düşmez, propagate. 22 unit test + 28 fixture regression testi yeşil.
- [x] `ERP.fiyat_alma` USD standardı (writer.py): `fiyat` daima USD, `para_birimi` daima `"usd"`, `orj_fiyat` mesajdaki ham fiyat, `eur_kur`/`usd_kur` `apiKur`'dan günlük cache + 1 saat TTL ile çekilir. `_convert_to_usd()` + `_fetch_kur()` + 22 yeni unit test (`tests/test_writer.py`). Spec: `docs/superpowers/specs/2026-08-03-fiyat-alma-usd-design.md`.
- [x] ERP `ESKİ` / `İPTAL` entity dışlama kuralı uygulandı: db_loader + fuzzy + alias olmak üzere 3 savunma katmanı. 12 yeni test, toplam matching test sayısı 52 (49 öncesi), full suite 197 yeşil.

## Evolution API Entegrasyonu (PRD §6 — Webhook Modu)

Evolution API, WhatsApp instance'ı üzerinden yeni mesajları webhook ile bu projeye yollar. `src/ingestion/evolution.py` FastAPI router'ı, `src/web/app.py` içine `is_evolution_enabled()` true ise otomatik mount edilir.

### Akış
```
Evolution /chat instance
   └─ POST /evolution/webhook (MESSAGES_UPSERT)
       ├─ secret doğrula (opsiyonel, EVOLUTION_WEBHOOK_SECRET)
       ├─ group JID filtresi (EVOLUTION_GROUP_JIDS, boş = tümü)
       ├─ fromMe / boş metin / farklı event → ignored
       ├─ INSERT staging_messages (UNIQUE source_message_id ile idempotent)
       └─ BackgroundTasks: _process_staging_record → LLM → ERP.fiyat_alma
```

### `.env` alanları
| Değişken | Zorunlu | Varsayılan | Açıklama |
|---|---|---|---|
| `EVOLUTION_ENABLED` | hayır | `false` | `true` ise router mount edilir |
| `EVOLUTION_URL` | evet | – | `http://192.168.1.205` |
| `EVOLUTION_API_KEY` | evet | – | Instance API key |
| `EVOLUTION_INSTANCE_NAME` | evet | – | Evolution'daki instance adı |
| `EVOLUTION_GROUP_JIDS` | hayır | boş | virgülle ayrılmış; boşsa tüm gruplar |
| `EVOLUTION_WEBHOOK_SECRET` | hayır | boş | `x-webhook-secret` header doğrulaması |

### Webhook kayıt (bir kez)
```
uv run python -m src.ingestion.evolution_setup http://<q-pricing-host>:8000/evolution/webhook
```
Bu komut `POST /webhook/set/{instance}` çağrısı yapar; 4 event (`MESSAGES_UPSERT`, `MESSAGES_UPDATE`, `MESSAGES_DELETE`, `CONNECTION_UPDATE`) için webhook aktifleşir.

### Idempotency
`staging_messages.source_message_id` Evolution `key.id` ile dolar; tekrarı gelirse `execute_insert` UNIQUE ihlaline düşer, mevcut satır döndürülür, pipeline yeniden çalışmaz.

### Ön filtre korunur
Mesaj içeriği pipeline'a gelince mevcut `src/ingestion/prefilter.py` (keyword + checkbox) çalışır; uyumsuz mesajlar `ignored` yapılır.

### WhatsApp Reply (quoted message)
Evolution API v2 uzerinden kaynak WhatsApp mesajina gercek quoted reply atilir.
`POST {EVOLUTION_URL}/message/sendText/{instance}` body:
`{"number": "<remoteJid>", "text": "...", "quoted": {"key": {"id": "<message_id>"}, "message": {"conversation": "<raw_text>"}}}`.
`staging_messages.source_remote_jid`, gercek `source_message_id` ve `raw_text`
staging_rows kolonunda saklanir; sentetik `remoteJid:timestamp` ID ile reply
calistirilmaz, gercek ID veya raw_text yoksa `quoted` set edilmez (sade normal
mesaj). Bildirim noktalari:
- `_run_pipeline` (webhook → auto insert)
- `src.web.app.resolve_review` (review onayi → ERP insert)
- `src.web.api.resolve_review_api` (API review onayi → ERP insert)
Public helper: `src.ingestion.evolution.reply_to_staging_message(staging_id,
text)` ve CLI: `python -m src.ingestion.whatsapp_reply <staging_id> "<text>"`.
Agent skill: `.agents/skills/whatsapp-reply/SKILL.md`.

## Oturum Sonu AGENTS.md Güncelleme Promptu

Kullanıcı bu promptu çalıştırdığında, sohbet boyunca gerçekleştirilen tüm güncellemeleri, alınan kararları, kod değişikliklerini ve mimari kuralları analiz et.

Varsa mevcut `AGENTS.md` içeriğine yeni bilgileri entegre et; dosya yoksa sıfırdan oluştur. Mevcut, hâlâ geçerli bilgileri koru; çelişen veya artık geçersiz kalan bilgileri yeni kararlarla güncelle. Tahmin veya doğrulanmamış bilgi ekleme.

Güncellemede şunları eksiksiz işle:

1. **Mimari & Kurallar:** Yeni eklenen veya değişen prensipleri; stil, fonksiyon yapısı, veri işleme mantığı, entegrasyonlar ve diğer teknik kararlar için uygulanabilir direktifler hâlinde ekle.
2. **Tamamlananlar:** Bu oturumda çözülen veya yazılan işleri `Tamamlanan Görevler` bölümüne liste öğeleri olarak ekle ya da mevcut maddeleri güncelle.
3. **Mevcut Durum & Sonraki Adımlar:** Açık işleri, bilinen sorunları, doğrulama durumunu ve bir sonraki yeni sohbet/context açıldığında nereden devam edileceğini `Aktif Görevler / Bilinen Sorunlar` bölümünde açık ve öncelikli biçimde güncelle.

Güncelleme sırasında şu filtreleri uygula:

- Yalnızca gelecekteki oturumlarda işe yarayacak, kalıcı ve doğrulanmış bilgileri ekle.
- Geçici debug adımlarını, tek seferlik komut çıktılarını ve sohbet anlatımını ekleme.
- Tamamlanan görevleri kısa tut; ayrıntılı değişiklik günlüğü oluşturma.
- Bir bilgi mevcut kodla doğrulanamıyorsa bunu kesin kural olarak yazma.
- Artık geçerli olmayan maddeleri sil veya açıkça güncelle; aynı bilgiyi tekrar ekleme.
- Aktif görevlerde her madde için mümkünse bir sonraki somut adımı belirt.

Çıktı istendiğinde, doğrudan `AGENTS.md` dosyasına yapıştırılabilecek temiz bir Markdown bloğu ver. Kullanıcı özellikle dosyayı güncellemeni isterse, yalnızca çıktı üretmek yerine mevcut `AGENTS.md` dosyasını doğrudan düzenle.

## API Dokümantasyonu

Tüm backend işlemleri `/api/v1/` altında programatik erişime açıktır.
Detaylı dokümantasyon: `docs/api-docs.md`

**Kural:** Yeni bir backend işlemi ekleyen her değişiklikte:
1. `src/web/api.py`'ye endpoint ekle (APIRouter, prefix=/api/v1)
2. `docs/api-docs.md`'yi güncelle (endpoint tablosu + detay + JSON örnekleri)
3. Mevcut endpoint değişirse dokümantasyonu da güncelle

Mevcut endpoint'ler (18 adet):

| Metot | Path | Açıklama |
|---|---|---|
| GET | `/api/v1/health` | Sistem sağlık kontrolü |
| GET | `/api/v1/messages` | Staging mesajlarını listele |
| GET | `/api/v1/messages/{id}` | Tek staging mesajı |
| POST | `/api/v1/messages` | Mesaj ekle + pipeline tetikle |
| POST | `/api/v1/pipeline/run` | Bekleyen mesajları işle |
| GET | `/api/v1/pipeline/status/{id}` | Pipeline durum sorgula |
| POST | `/api/v1/extract` | LLM ile mesaj parse et |
| GET | `/api/v1/entities/search` | ERP'de entity ara |
| POST | `/api/v1/match` | Entity eşleştirme yap |
| GET | `/api/v1/review` | Onay kuyruğunu listele |
| POST | `/api/v1/review/{id}/resolve` | Review kaydını çözümle |
| GET | `/api/v1/aliases` | Alias tablosunu listele |
| POST | `/api/v1/aliases` | Yeni alias ekle |
| POST | `/api/v1/erp/write` | Staging mesajını ERP'ye yaz |
| GET | `/api/v1/fiyat-kayitlari` | Local fiyat kayıtlarını listele |
| GET | `/api/v1/memory/search` | Bellekte ara |
| GET | `/api/v1/memory` | Belleği listele |

Swagger UI: `http://<host>:8000/docs` (FastAPI otomatik)

## Yapılmaması Gerekenler
- API key kodda değil, sadece `.env`'de.
- LLM JSON'u Pydantic doğrulaması olmadan SQL'e yazılmaz; parametreli sorgu kullan.
- Düşük güvenli eşleşme sessizce otomatik kabul edilmez — review kuyruğuna düşer.
