# Plan: q-pricing Açık İşler ve Temizlik

**Tarih:** 2026-08-01
**Kapsam:** Mevcut test/analiz sonucu tespit edilen tüm açık maddeler
**Strateji:** Minimum müdahale ile gerçek sorunları çöz, temiz başlangıç → refactor → yeni özellik.

---

## Öncelik Matrisi

| # | Madde | Etki | Risk | Efor |
|---|---|---|---|---|
| P0 | `message_detail.html` bozuk CSS (satır 17) | UI kırık | Düşük | 5 dk |
| P0 | `tests/test_pipeline.py` uzun satır (242) | Lint | Düşük | 2 dk |
| P1 | Ruff lint temizliği (46 → 0, 29'u otomatik) | Kod kalitesi | Çok düşük | 5 dk |
| P1 | `web/app.py` kullanılmayan import'lar (`datetime`, `write_to_erp`) | Bakım | Düşük | 2 dk |
| P1 | `erp/writer.py` kullanılmayan `json`, `Any`, `ambalaj_id` | Bakım | Düşük | 3 dk |
| P1 | `pipeline.py` kullanılmayan `fetch_one` | Bakım | Düşük | 1 dk |
| P2 | `review/` klasörü yanlış yerde (logic `web/app.py` içinde) | Mimari karışıklık | Orta | 30 dk |
| P2 | `test_memory.py` 4× kullanılmayan `result` değişkeni | Test kalitesi | Çok düşük | 3 dk |
| P3 | mem0 chromadb eksik → aktifleştirme | Öğrenen bellek | Orta | 20 dk |
| P3 | `kayit_tarihi` kolon yazımı doğrulama | Veri bütünlüğü | Düşük | 15 dk |
| P4 | Web UI uçtan uca manuel test | Doğrulama | – | 30 dk |
| P4 | PRD Faz 2 özellikleri (WhatsApp API, polling cron) | Yeni özellik | Yüksek | büyük |

---

## Aşama 1 — Hızlı Kazanımlar (≤ 30 dk)

### 1.1 `message_detail.html` CSS bug
**Sorun:** `body` stil bloğunda satır 17 bozuk:
```css
var(--surface); background: var(--bg); color: var(--text); line-height: 1.6;
```
**Dosya:** `q-pricing/src/web/templates/message_detail.html`
**Eylem:** Bu satırı tamamen sil (zaten üst satırda `background`, `color`, `line-height` doğru tanımlı).
**Doğrulama:** Sayfa `/messages/{id}`'de görsel olarak temiz açılıyor.

### 1.2 Ruff lint — otomatik temizlik
**Komut:**
```bash
uv run ruff check --fix src/ tests/
```
Beklenen: 29 hata otomatik çözülür (W292, F401 büyük çoğunluk, I001 import sıralama).
**Kalan manuel düzeltmeler:**
- `src/matching/db_loader.py:57` — satır uzunluğu (104 > 100)
- `src/memory/store.py:10` — satır uzunluğu (104 > 100)
- `src/web/app.py:49, 95, 248, 265, 287, 300, 371` — uzun satırlar (log stringleri, formatter kullanılabilir)
- `tests/test_memory.py:68` — `mock_init` kullanılmıyor; ya `# noqa: F841` ya da testi sil (yorumuyla zaten "Bu test sadece pattern'i doğrular" diyor → sil)
- `tests/test_memory.py:176, 186, 204, 220, 255, 264, 269, 294, 299` — `result`/`results` değişkeni atanıp kullanılmıyor; `_` ile değiştir veya `assert_called_once()` direkt kullan
- `src/erp/writer.py:87` — `ambalaj_id` local'i kullanılmıyor; ya sil ya da `logger.debug`'a ekle

**Doğrulama:** `uv run ruff check src/ tests/` → 0 hata.

### 1.3 `web/app.py` kullanılmayan import temizliği
- `datetime` import'u (7. satır) → sil
- `write_to_erp` import'u (22. satır) → sadece `write_to_erp_fiyat_alma` kullanılıyor; kaldır

### 1.4 `erp/writer.py` temizlik
- `import json` ve `from typing import Any` → sil (kullanılmıyor)
- `ambalaj_id` local'i → sil veya `logger.debug`'a `ambalaj_id=%s` ekle

### 1.5 `pipeline.py` temizlik
- `fetch_one` import'u listeden çıkar (15. satır)

**Doğrulama:** `uv run pytest` → 126/126 yeşil.

---

## Aşama 2 — Mimari Düzenleme (30-60 dk)

### 2.1 `src/review/` klasörünün akıbeti
**Mevcut durum:** `src/review/__init__.py` sadece TODO içeriyor; gerçek review logic `src/web/app.py:221-322` içinde.

**Karar (3 seçenek):**

| Seçenek | Açıklama | Tavsiye |
|---|---|---|
| A. `review/`'yu tamamen sil | Logic `web/app.py`'de kalır, klasör kalabalığı önlenir | ✓ Tavsiye |
| B. Logic'i `src/review/service.py`'ye taşı, `web/app.py` import etsin | Separation of concerns | Alternatif |
| C. Olduğu gibi bırak, TODO'yu sil | TODO stale | Minimum |

**Tavsiye edilen eylem (Seçenek A):**
1. `delete_path q-pricing/src/review`
2. TODO yorumu kalmaz, dokümantasyon `AGENTS.md`'de zaten web altında

**Doğrulama:** `uv run uvicorn src.web.app:app --reload` → `/review` sayfası hâlâ çalışıyor.

### 2.2 (Opsiyonel) Refactor: Review service'i dışarı çıkar
Eğer ileride review logic'i CLI/cron'dan tetiklemek istenirse → `src/review/service.py` oluştur, `resolve_review()` fonksiyonunu taşı, test ekle.

---

## Aşama 3 — Doğrulama & Veri Bütünlüğü (≤ 1 saat)

### 3.1 ERP.fiyat_alma gerçek INSERT testi
**Amaç:** `kayit_tarihi` kolonunun SQL default (CURRENT_TIMESTAMP) ile doğru yazıldığını, NOT NULL alanların default'larla dolduğunu doğrula.

**Eylem:**
1. `uv run python -c "from src.db.config import settings; print(settings.model_dump())"` → bağlantı kontrol
2. Staging'e test mesajı ekle → pipeline → ERP'ye yazıldığını doğrula
3. ERP.fiyat_alma'dan yeni satırı SELECT et:
   ```sql
   SELECT fid, kayit_tarihi, marka, mensei, kdv_status, kdv_oran, amkg, user, hangi_firma
   FROM ERP.fiyat_alma ORDER BY fid DESC LIMIT 1;
   ```
4. Tüm NOT NULL alanlar dolu mu kontrol et.

**Beklenen:** `kayit_tarihi` = INSERT anı, diğer default'lar AGENTS.md'deki listeyle uyumlu.

### 3.2 Web UI uçtan uca manuel test
**Akış:**
1. `uv run uvicorn src.web.app:app --reload`
2. `/` → bir test mesajı yapıştır → gönder
3. `/messages/{id}` → LLM çıktısı + match sonucu + ERP detay kartı görünüyor mu?
4. `/review` → düşük güvenli kayıt varsa → onay/reddet
5. Onay sonrası ERP'ye yazıldığını logdan doğrula

---

## Aşama 4 — mem0 Aktifleştirme (≤ 30 dk, Opsiyonel)

**Sorun:** `mem0ai` kurulu ama `chromadb` yok → `MemoryStore._memory = None` kalıyor.

**Seçenekler:**

| Seçenek | Eylem | Risk |
|---|---|---|
| A. chromadb kur | `uv add chromadb` | Çalışırsa in-memory Chroma çalışır |
| B. Qdrant ekle | `uv add qdrant-client`, config'i değiştir | Ek bağımlılık |
| C. Bellek katmanını devre dışı bırak (AGENTS.md'deki gibi) | `MEM0_ENABLED=false` | Öğrenen bellek yok |

**Tavsiye (A):** `uv add chromadb`, sonra `memory_store.available = True` olmalı.

**Doğrulama:**
```python
from src.memory.store import memory_store
print(memory_store.available)  # True
memory_store.save_extraction(999, "test", {"fiyat": 1.88})
results = memory_store.search_similar("test")
print(len(results))
```

---

## Sıralı Çalışma Planı (Toplam ~2 saat)

```
[Aşama 1]  ~30 dk
  ├─ 1.1 message_detail.html CSS bug  [2 dk]
  ├─ 1.2 ruff --fix + manuel temizlik  [15 dk]
  ├─ 1.3-1.5 import/dead code temizliği  [5 dk]
  └─ pytest çalıştır, yeşil doğrula  [5 dk]

[Aşama 2]  ~15 dk
  └─ 2.1 src/review/ klasörünü sil  [5 dk] + pytest [5 dk] + smoke test [5 dk]

[Aşama 3]  ~45 dk
  ├─ 3.1 ERP INSERT doğrulama  [15 dk]
  └─ 3.2 Web UI manuel test  [30 dk]

[Aşama 4]  ~30 dk (opsiyonel)
  └─ chromadb kur + smoke test
```

---

## Kabul Kriterleri

- [ ] `uv run ruff check src/ tests/` → 0 hata, 0 uyarı
- [ ] `uv run pytest` → 126 passed
- [ ] `uv run uvicorn src.web.app:app --reload` → `/`, `/messages/{id}`, `/review`, `/memory` hepsi 200
- [ ] Yeni staging mesajı → pipeline → ERP'ye yazılma uçtan uca çalışıyor
- [ ] (Opsiyonel) `memory_store.available == True`

---

## Dokümantasyon Güncellemesi (Sonda)

`AGENTS.md` "Aktif Görevler / Bilinen Sorunlar" bölümü:
- Tüm maddeler `[x]` yapılır veya silinir
- "Tamamlanan Görevler" bölümüne bu oturumda yapılanlar eklenir:
  - `[x] Lint temizliği (ruff 46 → 0)`
  - `[x] message_detail.html CSS bug düzeltildi`
  - `[x] src/review/ klasörü kaldırıldı (review logic zaten web/app.py'de)`
  - `[x] Kullanılmayan import ve dead code temizliği`
  - `[x] Web UI uçtan uca doğrulandı` (varsa)

---

## Kapsam DIŞı (sonraki sprint)

- WhatsApp Business API entegrasyonu (PRD §6 Seçenek A/B)
- Pipeline cron scheduler (PRD §10 polling)
- ERP API üzerinden alias tablosuna toplu seed
- Prometheus/metrics endpoint
- Docker + production deployment
