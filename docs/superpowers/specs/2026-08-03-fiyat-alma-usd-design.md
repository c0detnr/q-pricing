# fiyat_alma: Fiyat Kolonlarını USD Standardına Çevirme

**Tarih:** 2026-08-03
**Durum:** Onaylandı
**Kapsam:** WhatsApp pipeline → ERP.fiyat_alma yazım katmanı

---

## Problem

`ERP.fiyat_alma` tablosu 67 kolonlu; fiyatla ilgili 5 alan var:

| Kolon | Anlam |
|---|---|
| `fiyat` | Ondalık fiyat |
| `para_birimi` | `usd` / `eur` / `tl` / `tr` / `euro` |
| `orj_fiyat` | Orijinal fiyat (mesajdaki ham değer) |
| `eur_kur`, `usd_kur` | Dönüşümde kullanılan kurlar |

**Mevcut durum (writer.py → `write_to_erp_fiyat_alma`):**
- `fiyat` = mesajdaki ham fiyat (USD/EUR/TL neyse)
- `para_birimi` = mesajdaki ham para birimi
- `orj_fiyat` = `None` (yazılmıyor)
- `eur_kur` = `usd_kur` = `0.0000` (yazılmıyor)

**Sorun:** Fiyatlar karışık para birimleriyle duruyor; raporlamada ve karşılaştırmalarda manuel kur çevirmek gerekiyor. Tabloda eski doğru kullanım örnekleri var (fid 20716, 20838 vb.) ama yeni yazılan kayıtlar (20878-20884) bu alanları boş bırakıyor — standart tutarsız.

**Talep:** `fiyat` daima USD; `para_birimi` daima `"usd"`; `orj_fiyat` mesajdaki ham fiyat; `eur_kur` / `usd_kur` dönüşümde kullanılan kur.

---

## Çözüm

### Akış

```
WhatsApp mesajı
    ↓ LLM extract → HammaddeMesaji (fiyat, para_birimi)
    ↓ write_to_erp_fiyat_alma()
        ├─ para_birimi normalize
        ├─ kur çek (apiKur → günlük cache, 1 saat TTL)
        ├─ dönüşüm:
        │   usd → fiyat_usd = fiyat
        │   tl  → fiyat_usd = fiyat / usd_kur
        │   eur → fiyat_usd = (fiyat / eur_kur) * (eur_kur / usd_kur)
        └─ INSERT:
              orj_fiyat   = ham fiyat
              fiyat       = fiyat_usd
              para_birimi = "usd"
              eur_kur     = kur_dict["eur"]
              usd_kur     = kur_dict["usd"]
```

### Kur Endpoint

URL: `http://192.168.1.66/erp/cron/apiKur`

Response (ham haliyle):
```json
{
  "usd": {"0": "47.4305"},
  "eur": {"0": "54.5822"},
  "x":   {"0": "1.1508"},
  "kur_id": 0
}
```

Bu format (pandas `to_dict()` çıktısı) olduğu gibi kullanılır:
- `data["usd"]["0"]` → string → `float()` → USD kuru (TL bazında)
- `data["eur"]["0"]` → string → `float()` → EUR kuru (TL bazında)

### Cache Stratejisi

- Key: `YYYY-MM-DD` (bugünün tarihi, lokal)
- Value: `(usd_kur, eur_kur, fetched_at)`
- TTL: 1 saat
- Aynı gün içinde 2. mesaj → cache'den döner, API çağrılmaz
- 1 saat sonra → API tekrar çağrılır (muhtemelen aynı kur döner)
- Gece 00:00'yi geçince → yeni gün key'i, yeni kur
- Cache modül düzeyinde (`_kur_cache` global dict), process lifetime

### Kur Çekme — Hata Yönetimi

```
httpx.get(url, timeout=5) → JSON parse → float()
  ├─ HTTP hatası → logger.warning, usd_kur=0, eur_kur=0
  ├─ Timeout → logger.warning, usd_kur=0, eur_kur=0
  ├─ KeyError / ValueError → logger.warning, usd_kur=0, eur_kur=0
  └─ Başarılı → cache'e yaz, döndür
```

**Kur=0 ise:** dönüşüm formülü `kur > 0` kontrolüyle kendini korur, `fiyat_usd = orj_fiyat` (ham değer USD sütununa yazılır). `logger.warning` ile loglanır, pipeline crash olmaz.

### Para Birimi Normalizasyonu

| Gelen | Normalize | Davranış |
|---|---|---|
| `USD` enum / `usd` | `usd` | Dönüşüm yok, fiyat_usd = fiyat |
| `TRY` enum / `tl` / `tr` | `tl` | `fiyat_usd = fiyat / usd_kur` |
| `EUR` enum / `eur` / `euro` | `eur` | `fiyat_usd = (fiyat / eur_kur) * (eur_kur / usd_kur)` |
| `None` / bilinmeyen | `""` | Dönüşüm yok, fiyat_usd = fiyat, log warning |

### Edge Case'ler

- **`extracted.fiyat` None ise:** `orj_fiyat = None`, `fiyat_usd = None`, `para_birimi = ""`. Kur çekme atlanır.
- **Kur API başarısız:** Dönüşüm atlanır, fiyat_usd = fiyat, `eur_kur = usd_kur = 0`, log warning.
- **Bilinmeyen para birimi:** Dönüşüm atlanır, fiyat_usd = fiyat, log warning.

---

## Etkilenen Dosyalar

### `src/erp/writer.py`

**Eklenenler:**

1. Modül düzeyinde cache:
   ```python
   _kur_cache: dict[str, tuple[float, float, datetime.datetime]] = {}
   KUR_CACHE_TTL = datetime.timedelta(hours=1)
   ```

2. Yeni fonksiyon:
   ```python
   def _fetch_kur() -> tuple[float, float]:
       """apiKur'dan (usd_kur, eur_kur) çek, günlük cache'le, 1 saat sonra invalidate."""
   ```

3. `write_to_erp_fiyat_alma()` içinde INSERT tuple'ından önce:
   - Para birimi normalizasyonu
   - Kur çekme (fiyat None değilse)
   - Dönüşüm hesabı
   - `orj_fiyat`, `eur_kur`, `usd_kur` hazırlığı

**Değişen INSERT tuple sırası** (kolon listesi zaten bu 5 alanı içeriyor):
- `orj_fiyat` → `orj_fiyat` (None → ham fiyat)
- `fiyat` → `fiyat_usd`
- `para_birimi` → `"usd"` (hardcoded)
- `eur_kur` → `eur_kur` (eklenen)
- `usd_kur` → `usd_kur` (eklenen)

**Eklenen import:** `httpx` (projede zaten var).

### `tests/test_writer.py` (yeni veya genişletme)

- `_fetch_kur()` başarılı → cache'ler, ikinci çağrıda HTTP yok
- `_fetch_kur()` HTTP hatası → 0 döner
- `_fetch_kur()` timeout → 0 döner
- `_fetch_kur()` TTL aşımı → API tekrar çağrılır
- Dönüşüm: USD mesaj → fiyat_usd = fiyat, para_birimi = "usd"
- Dönüşüm: TL mesaj → fiyat_usd = fiyat / usd_kur
- Dönüşüm: EUR mesaj → fiyat_usd = (fiyat / eur_kur) * (eur_kur / usd_kur)
- None fiyat → orj_fiyat ve fiyat_usd None
- Kur=0 senaryosu → fiyat_usd = fiyat (ham)

---

## Test Stratejisi

- LLM ve DB çağrıları mock'lanır
- `httpx.get` mock'lanır (gerçek ERP'ye istek atılmaz)
- `_fetch_kur()` testleri `datetime.datetime.now()` monkeypatch ile TTL kontrolü yapar
- INSERT testleri `execute_insert` mock'lanır, tuple değerleri doğrulanır

---

## Dışarıdan Etkiler

- **Schema değişmiyor:** Kolonlar zaten tabloda mevcut.
- **Local `fiyat_kayitlari` tablosu değişmiyor:** Sadece ERP writer etkilenir.
- **Diğer modüller değişmiyor:** `extraction`, `matching`, pipeline, web.

---

## Kabul Kriterleri

- [ ] `tests/test_writer.py` yeni testler yeşil
- [ ] `uv run pytest` mevcut testler yeşil
- [ ] Manuel: staging → pipeline → ERP.fiyat_alma INSERT → SELECT ile `orj_fiyat`, `fiyat`, `para_birimi="usd"`, `eur_kur`, `usd_kur` dolu
- [ ] Manuel: TL mesaj → fiyat orijinal TL, fiyat_usd küçük değer (örn: 200 TL → ~4.2 USD)
- [ ] Manuel: EUR mesaj → fiyat_usd = EUR / (USD/EUR parite)
- [ ] Manuel: Kur API kapatılırsa → log warning, kayıt yine yazılır (kur=0)

---

## Riskler / Bilinen Sınırlar

- **Kur API tek endpoint'e bağımlı:** apiKur çökerse 1 saat boyunca stale kur kullanılabilir. Kabul edilebilir — günlük raporlar zaten küçük volatiliteyi tolere eder.
- **TTL = 1 saat, günlük key:** Aynı gün 2. saatte cache miss olur, API tekrar çağrılır. Maliyet: günde en fazla ~24 çağrı (her saat bir tane). Kabul edilebilir.
- **Cache process-scoped:** Pipeline restart'ta cache kaybolur, ilk mesajda API tekrar çağrılır. Kabul edilebilir.