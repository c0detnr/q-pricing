# fiyat_alma: Stok Giriş Entegrasyonu + Alınan Miktar/Adet Alanları

**Tarih:** 2026-08-04
**Durum:** Onaylandı
**Kapsam:** WhatsApp pipeline → ERP.fiyat_alma + ERP.stok + ERP.urun_hareketler + ERP.ambalajlar yan etkileri

---

## Problem

WhatsApp şablonu güncellendi: `Alındı: x` işaretli mesajlar artık sadece fiyat teklifi değil,
**gerçek bir satın alımı** ifade ediyor. Bu durumda ERP'ye sadece `fiyat_alma` satırı yazılmak
yetmez — aynı zamanda **stoğa giriş** de yapılmalıdır (PHP ERP'deki `Api::fiyat_ekle()` içindeki
trigger davranışı).

Yeni şablonda ayrıca iki ek alan var:

| Alan | Tip | Karşılığı (PHP) |
|---|---|---|
| `Alınan Miktar` | kg (ambalaj başına) | `min_ambalaj` ve `alinan_miktar` kolonları |
| `Alınan Adet` | ambalaj adedi | `alinan_adet` kolonu |
| `Ambalaj × Adet` | toplam kg | `amkg` kolonu (`alinan_miktar * alinan_adet`) |

Şu an `write_to_erp_fiyat_alma()` bu kolonlara hiç yazmıyor ve stok yan etkilerini tetiklemiyor.

---

## Hedef

`durum == "alindi"` olan mesajlarda:
1. `ERP.fiyat_alma`'ya INSERT sırasında `min_ambalaj`, `alinan_miktar`, `alinan_adet`, `amkg` dolu yazılsın.
2. **Aynı transaction** içinde ERP'nin stok yan etkileri tetiklensin:
   - `ERP.ambalajlar.stok` artışı (ambalaj adedi)
   - `ERP.stoklar` (INSERT veya UPDATE)
   - `ERP.stoklar_har` INSERT
   - `ERP.urun_hareketler` INSERT (tur=`ted`)
   - Birim `lt` ise `ERP.urunler.yogunluk` ile kg'ya çevirme
3. `alinan_miktar` veya `alinan_adet` boş/sıfır ise ERP.fiyat_alma INSERT yine yapılsın ama **stoğa giriş yapılmasın**; WhatsApp'a `⛔ Miktar verisi olmadığı için giriş yapılamadı` reply atılsın.

---

## Çözüm

### Veri Akışı

```
WhatsApp mesajı
   ↓ Evolution webhook → staging_messages
   ↓ LLM extract (HammaddeMesaji: yeni alanlar alinan_miktar, alinan_adet)
   ↓ Entity matching (tedarikçi / ürün / ambalaj)
   ↓ AUTO_ACCEPT veya review onayı
   ↓ write_to_erp_fiyat_alma() — TEK TRANSACTION
       ├─ 1. ERP.fiyat_alma INSERT
       │     - min_ambalaj, alinan_miktar, alinan_adet, amkg (yeni 4 kolon)
       │     - satin_alindi = "1" (zaten durum alindi ise)
       ├─ 2. durum == "alindi" ve miktar/adet varsa:
       │     ├─ ERP.ambalajlar UPDATE stok + adet
       │     ├─ ERP.urunler SELECT yogunluk (lt→kg dönüşümü)
       │     ├─ ERP.stoklar INSERT veya UPDATE (stok + muhtemel + imalat)
       │     ├─ ERP.stoklar_har INSERT (source=irsaliye, fid=yeni_fid)
       │     └─ ERP.urun_hareketler INSERT (tur=ted, giris=kg)
       └─ 3. miktar/adet eksikse: log warning + outcome.error flag set
   ↓ staging_messages.status = 'inserted'
   ↓ WhatsApp reply (✅ Eklendi veya ⛔ Miktar verisi olmadığı için giriş yapılamadı)
```

### LLM Extraction Şeması

`HammaddeMesaji` (yeni alanlar):

```python
class HammaddeMesaji(BaseModel):
    # ... mevcut alanlar ...
    alinan_miktar: Optional[float] = None  # ambalaj başına kg (yeni)
    alinan_adet:   Optional[int]   = None  # ambalaj adedi (yeni)
```

`_SYSTEM_PROMPT` güncelleme:

```text
- "Alındı: x" işaretliyse: "alinan_miktar" ve "alinan_adet" alanlarını da çıkar.
- "Alınmadı: x" veya boş ise: bu iki alanı null bırak.
- "Alınan Miktar: 165" → alinan_miktar = 165.0
- "Alınan Adet: 4" → alinan_adet = 4
- Emin değilsen null bırak, uydurma.
```

### ERP.fiyat_alma INSERT — Yeni Kolonlar

Mevcut INSERT tuple'ına 4 sütun eklenir:

| Kolon | Değer | Hesaplama |
|---|---|---|
| `min_ambalaj` | `str(alinan_miktar)` veya `""` | None güvenli |
| `alinan_miktar` | `str(alinan_miktar)` veya `""` | None güvenli |
| `alinan_adet` | `str(alinan_adet)` veya `""` | None güvenli |
| `amkg` | `str(alinan_miktar * alinan_adet)` veya `""` | None güvenli (0.0 → "0") |

Sıralama: `amkg` kolonundan **önce** `alinan_miktar`, `alinan_adet`, `min_ambalaj` gelir; `amkg` sonradan hesaplanır. ERP'nin INSERT sırasıyla uyumlu olmalı, schema kontrol edilecek.

### Stok Girişi — `_stok_girisi_yap()` Helper'ı

Aynı `with get_connection()` context içinde, INSERT tuple'ından hemen sonra çağrılır.

**Girdi parametreleri:**
- `urun_id` (hammadde matched_entity_id)
- `ambalaj_id` (matched_entity_id veya None)
- `alinan_adet` (int)
- `alinan_miktar` (float)
- `birim` (string: "kg" / "lt" / "adet" / "m3")
- `tedarikci_id` (tedarikçi matched_entity_id)
- `alinma_tarihi` (date — şimdilik bugün)
- `next_fid` (yeni eklenen fiyat_alma satırının fid'si)

**Akış:**

```python
def _stok_girisi_yap(
    urun_id: int,
    ambalaj_id: int | None,
    alinan_adet: int,
    alinan_miktar: float,
    birim: str,
    tedarikci_id: int,
    alinma_tarihi: date,
    next_fid: int,
) -> None:
    # 1) ERP.ambalajlar.stok artışı (ambalaj varsa)
    if ambalaj_id:
        execute_update(
            "UPDATE ERP.ambalajlar SET stok = stok + %s, last_stok_update = NOW() "
            "WHERE ambalaj_id = %s",
            (alinan_adet, ambalaj_id),
        )

    # 2) kg hesabı — lt ise yogunlukla çarp
    kg = alinan_miktar * alinan_adet
    if (birim or "").strip().lower() == "lt":
        row = fetch_one(
            "SELECT IF(yogunluk = '', 'NO', "
            "ROUND(REPLACE(yogunluk, ',', '.') * %s, 2)) AS kg "
            "FROM ERP.urunler WHERE urun_id = %s",
            (kg, urun_id),
        )
        kg = float(row["kg"]) if row and row["kg"] != "NO" else kg

    # 3) ERP.stoklar INSERT veya UPDATE (PHP'deki Stok->gir muadili)
    mevcut = fetch_one(
        "SELECT urun_id FROM ERP.stoklar WHERE urun_id = %s", (urun_id,),
    )
    if not mevcut:
        execute_insert(
            "INSERT INTO ERP.stoklar (urun_id, stok, muhtemel, imalat) "
            "VALUES (%s, %s, %s, %s)",
            (urun_id, kg, kg, kg),
        )
    else:
        execute_update(
            "UPDATE ERP.stoklar SET stok = stok + %s, muhtemel = muhtemel + %s, "
            "imalat = imalat + %s WHERE urun_id = %s",
            (kg, kg, kg, urun_id),
        )

    # 4) ERP.stoklar_har INSERT
    execute_insert(
        "INSERT INTO ERP.stoklar_har (tarih, source, fid, arti, urun_id, user) "
        "VALUES (%s, 'irsaliye', %s, %s, %s, %s)",
        (alinma_tarihi, next_fid, kg, urun_id, ERP_AI_USER_ID),
    )

    # 5) ERP.urun_hareketler INSERT
    note = f"fid:{next_fid}"
    execute_insert(
        "INSERT INTO ERP.urun_hareketler "
        "(urun, tur, islem_tarih, ted, note, giris, user, fid) "
        "VALUES (%s, 'ted', %s, %s, %s, %s, %s, %s)",
        (urun_id, alinma_tarihi, tedarikci_id, note, kg, ERP_AI_USER_ID, next_fid),
    )
```

**Tüm sorgular** `with get_connection()` içinde olduğu için `execute_update`/`execute_insert` zaten context manager'a bağlı. Fonksiyon `_stok_girisi_yap` içinde çağrılan tüm `execute_*` aynı transaction'ı paylaşır.

### Hata Akışı — Miktar/Adet Eksik

```python
miktar_ok = (
    alinan_miktar is not None and alinan_miktar > 0
    and alinan_adet is not None and alinan_adet > 0
)
stok_atlandi = False

if extracted.durum == DurumTipi.ALINDI and not miktar_ok:
    logger.warning(
        "Stok girişi atlandı — alinan_miktar veya alinan_adet eksik: "
        "staging_id=%d miktar=%s adet=%s",
        staging_id, alinan_miktar, alinan_adet,
    )
    stok_atlandi = True
elif extracted.durum == DurumTipi.ALINDI and miktar_ok:
    _stok_girisi_yap(...)
```

`write_to_erp_fiyat_alma` artık `tuple[int, bool]` döner: `(next_fid, stok_atlandi)`. Çağıran (`write_to_erp`, `resolve_review`, `resolve_review_api`) bu flag'i outcome'a yazar; `pipeline._format_outcome_message` reply metnini uyarlar.

### Reply Metni — `pipeline._format_outcome_message`

Durum `inserted` ama `stok_atlandi=True` ise:

```
✅ Eklendi  id:#20883  ⛔ Miktar verisi olmadığı için giriş yapılamadı
```

Normal `inserted` (durum `alindi` ve stok girildi veya `alinmadi`) ise mevcut davranış:

```
✅ Eklendi  id:#20883
```

### Dosya / Satır Değişiklikleri

| Dosya | Değişiklik |
|---|---|
| `src/extraction/schema.py` | `HammaddeMesaji`'ye 2 yeni alan: `alinan_miktar`, `alinan_adet` |
| `src/extraction/extractor.py` | `_SYSTEM_PROMPT`'a yeni alan çıkarma kuralları |
| `src/erp/writer.py` | `write_to_erp_fiyat_alma`: INSERT tuple'a 4 kolon + yeni `_stok_girisi_yap()` çağrısı + `(fid, stok_atlandi)` dönüşü |
| `src/erp/writer.py` | Yeni private helper: `_stok_girisi_yap()` |
| `src/pipeline.py` | `_format_outcome_message`: `stok_atlandi=True` için ek metin |
| `src/pipeline.py` | `_process_staging_record`: outcome'a `stok_atlandi` flag'i ekle |
| `src/web/api.py` | `resolve_review_api`: outcome flag'i, reply metni |
| `src/web/app.py` | `resolve_review`: outcome flag'i, reply metni |
| `tests/test_writer.py` | Yeni testler: stok girişi, lt yoğunluk, miktar eksik hata akışı |
| `tests/test_pipeline.py` | Yeni testler: outcome format + stok_atlandi |
| `tests/test_extraction_fixtures.py` | Yeni fixture: alindi mesajı + alinan_miktar/adet |

---

## Edge-Case'ler

1. **`durum == alindi` ama ambalaj yok:** `_stok_girisi_yap` içinde `ambalaj_id None` ise ambalaj UPDATE atlanır; diğer INSERT'ler yine yapılır.
2. **`birim == "lt"` ama yogunluk boş/yok:** PHP davranışı (`yogunluk = ''` → `'NO'`). Python'da `'NO'` gelirse kg olduğu gibi kalır, log warning.
3. **`alinan_miktar == alinan_adet == 0`:** `miktar_ok` False olur, stok atlanır. Sıfır geçerli mı? WhatsApp'tan gelen template büyük olasılıkla > 0 olur; ama güvenli tarafta kalmak için sıfırı da hata sayıyoruz.
4. **`durum == alinmadi` (sadece teklif):** `alinan_miktar`/`alinan_adet` LLM tarafından null bırakılır; ERP.fiyat_alma INSERT yapılır ama stok tetiklenmez. Mevcut davranışla uyumlu.
5. **`alinan_miktar` 165, `alinan_adet` 4 → amkg = 660:** Standart örnek. Doğru hesaplanmalı.

---

## Test Stratejisi

- **Unit (`tests/test_writer.py`):**
  - `_stok_girisi_yap`: tüm INSERT/UPDATE'lerin sırası ve parametreleri
  - lt + yogunluk hesabı (yogunluk='0.9' → kg = 0.9 * miktar)
  - lt + yogunluk boş → kg aynen kalır, log warning
  - Miktar/adet None → `stok_atlandi=True`, ERP.fiyat_alma yine INSERT edilir
- **Unit (`tests/test_pipeline.py`):**
  - `_format_outcome_message`: stok_atlandi=True için emoji'li metin
- **Fixture (`tests/fixtures/`):**
  - `messages/alindi_with_miktar_adet.txt` + `expected/alindi_with_miktar_adet.json`
  - LLM'in yeni alanları doğru çıkardığını doğrular

---

## Dışarıdan Etkiler

- **Schema değişikliği yok:** `ERP.fiyat_alma`'da 4 kolon zaten var (boş bırakılıyordu), `ERP.ambalajlar.stok`, `ERP.stoklar`, `ERP.stoklar_har`, `ERP.urun_hareketler` tabloları zaten var.
- **`HammaddeMesaji` schema değişikliği:** Geriye dönük uyumlu — 2 yeni Optional alan, eski mesajlar etkilenmez.
- **LLM prompt değişikliği:** Sadece yeni kurallar, mevcut kurallar korunur.

---

## Kabul Kriterleri

- [ ] `tests/test_writer.py` yeni testler yeşil (stok girişi, lt yoğunluk, miktar eksik)
- [ ] `tests/test_pipeline.py` yeni testler yeşil (outcome format)
- [ ] `tests/test_extraction_fixtures.py` yeni fixture yeşil
- [ ] Manuel: "Alındı: x, Alınan Miktar: 165, Alınan Adet: 4" → ERP.fiyat_alma INSERT + ERP.stoklar güncellenir + ERP.stoklar_har + ERP.urun_hareketler INSERT
- [ ] Manuel: lt birimli mesaj → kg'ya dönüşür
- [ ] Manuel: "Alındı: x" ama miktar/adet boş → ERP.fiyat_alma INSERT edilir, reply'te ⛔ hata mesajı, staging 'inserted' kalır
- [ ] `uv run pytest` tüm suite yeşil

---

## Riskler / Bilinen Sınırlar

- **Transaction'da partial state:** PHP'de ayrı INSERT'ler partial state bırakabiliyordu; bizde transaction ile bu risk ortadan kalkıyor. Hata olursa hepsi rollback olur, staging `failed` set edilir.
- **Yoğunluk alanı:** `ERP.urunler.yogunluk` kolonunun varlığı ERP tarafında doğrulanmalı. Yoksa `SELECT` sırasında hata → transaction rollback → staging `failed`. Bu durumda loglama kritik.
- **LLM hata toleransı:** LLM bazen yeni alanları yanlış çıkarabilir (özellikle Türkçe karakterli sayılar). Pydantic schema `float` ve `int` ile type kontrolü yapar, hatalıysa re-prompt tetiklenir.
- **`alinma_tarihi` kaynağı:** Şimdilik bugünün tarihi (`datetime.date.today()`). İleride ERP'nin gerçek irsaliye tarihi ayrı bir WhatsApp alanı olarak gelirse (ör. `İrsaliye Tarihi`), bu parametreye bağlanır.
