# Onay Kuyruğu (Approval Queue) — Teknik Döküman

Bu doküman, **q-pricing** projesindeki `/review` sayfasının uçtan uca nasıl çalıştığını anlatır. Başka bir projede, farklı bir entity tipi için benzer bir insan-onaylı eşleşme kuyruğu sayfası kurmak isteyen bir agent bu dokümanı okuyup **aynı kalıbı** uygulayabilmelidir.

---

## 1. Amaç ve Kavramsal Model

**Onay kuyruğu**, otomatik pipeline'ın **düşük güvenle** veya **hiç eşleştiremediği** alanları insan kararına bıraktığı bir tablodur. Tipik iş akışı:

```
Ham mesaj (WhatsApp / web formu)
    │
    ▼
LLM Extraction         → ürün / tedarikçi / ambalaj metni
    │
    ▼
Entity Matching        → ERP'deki gerçek kayıtlarla eşleştirme
    │
    ├─ YÜKSEK güven (alias veya LLM onaylı) → ERP'ye otomatik yaz
    │
    └─ DÜŞÜK güven / aday bulunamadı  → match_review_queue tablosuna INSERT
                                              │
                                              ▼
                                          /review sayfası
                                              │
                                ┌─────────────┴─────────────┐
                                ▼                           ▼
                          Aday chip seç /                Reddet
                          AJAX arama yap
                                │
                                ▼
                     POST /review/{id}/resolve
                                │
                                ├─ approve → ERP'ye yaz, status="inserted"
                                └─ reject  → sadece kapat, status yine "review"
```

Yani sayfa **hem eşleştirme önerisi sunar (adaylar + fuzzy skor)** hem de **kullanıcının seçtiği entity'yi ERP'ye yazma kapısı** işlevi görür.

---

## 2. Veritabanı Şeması

Onay kuyruğunun kalbi `match_review_queue` tablosudur. PRD §10'dan gelir, gerçek migration dosyası:

**`migrations/0001_initial_schema.sql` → SOURCE ../db-schema.sql:**

```sql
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
```

### Kolonların Rolü

| Kolon | Tip | Anlam |
|---|---|---|
| `id` | INT PK | Review kaydının benzersiz ID'si; URL'de `/review/{id}` olarak kullanılır |
| `staging_message_id` | INT FK | Hangi ham mesajdan üretildiği; bir mesajdan 1-3 kayıt (tedarikçi + hammadde + ambalaj) çıkabilir |
| `field_type` | ENUM | Hangi entity için beklediğimiz: `tedarikci` / `hammadde` / `ambalaj` |
| `extracted_text` | VARCHAR | LLM'in mesajdan çıkardığı ham metin (örn. `"lux kimya"` veya `"ibc"`); kullanıcıya gösterilir |
| `candidate_matches_json` | JSON | Matching'in ürettiği aday listesi (`MatchCandidate` Pydantic modelinin JSON hali); her biri `{entity_id, entity_name, fuzzy_score, llm_approved}` içerir |
| `resolved_entity_id` | INT NULL | Kullanıcının onayladığı ERP entity'sinin ID'si (örn. `tid`, `urun_id`, `ambalaj_id`) |
| `resolved_by` | VARCHAR | Çözen kişi/kaynak: şu an `"webui"` sabit; ileride kullanıcı adı eklenebilir |
| `resolved_at` | DATETIME NULL | NULL ise **hâlâ kuyrukta**; dolu ise çözülmüş (onay veya red) |

### Staging Tablosuyla İlişki

Sayfa şu sorguyu kullanır:

```sql
SELECT rq.*, sm.raw_text, sm.llm_extraction_json
FROM match_review_queue rq
JOIN staging_messages sm ON rq.staging_message_id = sm.id
WHERE rq.resolved_at IS NULL
ORDER BY rq.id ASC
```

- `resolved_at IS NULL` → sadece açık kayıtlar gösterilir (queue).
- `ORDER BY rq.id ASC` → eski mesajlar üstte, kullanıcı sırayla çözer.
- `sm.raw_text` ve `sm.llm_extraction_json` sayfada **kullanılmıyor** (şu an join edilmiş ama gösterilmiyor); debugging için bırakılmış.

---

## 3. Veriyi Üreten Pipeline

Onay kuyruğu **otomatik** dolar; kimse elle INSERT yapmaz. Akış:

### 3.1 Pipeline Modülü: `src/pipeline.py`

`_process_staging_record(row)` içinde:

```python
# 1. Ön filtre (keyword/checkbox kontrolü)
filter_result = prefilter_and_update(raw_text, staging_id)
if filter_result == "ignored":
    return ProcessOutcome(staging_id=staging_id, status="ignored")

# 2. LLM extraction
extracted = extract_from_message(raw_text)

# 3. Her alan için entity matching (tedarikci / hammadde / ambalaj)
match_results: dict[str, MatchResult] = {}
if extracted.tedarikci_firma_raw:
    match_results["tedarikci"] = match_field(EntityType.TEDARIKCI, extracted.tedarikci_firma_raw)
if extracted.urun_raw:
    match_results["hammadde"]   = match_field(EntityType.HAMMADDE, extracted.urun_raw)
if extracted.ambalaj_raw:
    match_results["ambalaj"]    = match_field(EntityType.AMBALAJ, extracted.ambalaj_raw)

# 4. _save_match_result: review kuyruğuna INSERT
_save_match_result(staging_id, match_results)

# 5. Auto-accept mi?
all_auto = all(r.action == MatchAction.AUTO_ACCEPT for r in match_results.values())

if all_auto and tedarikci_ok and hammadde_ok:
    erp_id = write_to_erp(extracted, match_results, staging_id)  # ERP'ye yaz
    return ProcessOutcome(staging_id=staging_id, status="inserted", erp_record_id=erp_id, ...)

# Auto-accept değilse review'a düşür
execute_update("UPDATE staging_messages SET status = 'review' WHERE id = %s", (staging_id,))
return ProcessOutcome(staging_id=staging_id, status="review", ...)
```

### 3.2 Kuyruğa Yazma: `_save_match_result()`

```python
def _save_match_result(staging_id, match_results):
    # match_result_json'ı staging_messages'e yaz
    match_json = {et: r.model_dump(mode="json") for et, r in match_results.items()}
    execute_update(
        "UPDATE staging_messages SET status='matched', match_result_json=%s WHERE id=%s",
        (json.dumps(match_json), staging_id),
    )

    # Düşük güvenli alanlar için review kuyruğuna INSERT
    for result in match_results.values():
        if result.action in (MatchAction.REVIEW, MatchAction.NEW_ENTITY):
            execute_insert(
                """INSERT INTO match_review_queue
                   (staging_message_id, field_type, extracted_text, candidate_matches_json)
                   VALUES (%s, %s, %s, %s)""",
                (
                    staging_id,
                    result.entity_type.value,
                    result.extracted_text,
                    json.dumps([c.model_dump(mode="json") for c in result.candidates],
                               ensure_ascii=False),
                ),
            )

        # mem0 belleğe de kaydet (öğrenen katman)
        memory_store.save_match_decision(...)
```

### 3.3 Eşleşme Aksiyonları (`src/matching/models.py`)

```python
class MatchAction(str, Enum):
    AUTO_ACCEPT = "auto_accept"   # Yüksek güven → ERP'ye direkt yaz
    REVIEW      = "review"        # Orta güven → kuyruğa INSERT (insana sor)
    NEW_ENTITY  = "new_entity"    # Hiç eşleşme yok → kuyruğa INSERT (yeni kayıt önerisi)
```

### 3.4 Matching Akışı (Özet)

`match_field(entity_type, extracted_text)` sırası:

1. **Normalize** (`normalizer.py`) — Türkçe karakter + ayraç temizliği (`"Lüx Kimya"` → `"lux kimya"`).
2. **Alias lookup** (`entity_aliases` tablosu) — Tam eşleşme varsa → `AUTO_ACCEPT`.
3. **Fuzzy adaylar** (`rapidfuzz`) — `db_loader.get_entities()` ERP'den çekilir, normalize edilir, ESKİ/İPTAL filtrelenir, top-N aday üretilir.
4. **LLM final karar** (`OpenRouter`) — Adaylardan hangisinin doğru olduğuna LLM karar verir; `llm_approved=True` olanlar chip olarak gösterilir.
5. **Threshold değerlendirme**:
   - `confidence >= AUTO_ACCEPT_THRESHOLD (0.85)` → `AUTO_ACCEPT`
   - Aday var ama onay yok → `REVIEW`
   - Aday yok → `NEW_ENTITY`

**Her iki durumda da** (`REVIEW` ve `NEW_ENTITY`) review kuyruğuna INSERT atılır; sadece `AUTO_ACCEPT` kuyruğa düşmez.

### 3.5 ESKİ / İPTAL Dışlama (Çok Katmanlı Savunma)

`"ESKİ"` veya `"İPTAL"` ile başlayan ERP kayıtları **asla** aday olamaz. Üç savunma katmanı:
1. `db_loader.get_entities()` — DB'den çekerken filtreler
2. `matcher._fuzzy_candidates()` — Aday üretirken ikinci kez filtreler
3. `matcher.match_field()` — Alias eşleşmesinin hedef entity'si ESKİ/İPTAL ise eşleşmeyi reddeder

Kelime sınırı kontrolü uygulanır: `"Eskimo"` gibi `eski` alt dizisi içeren ama kelime olarak farklı isimler hariç tutulur.

---

## 4. Web Endpoint'leri

`src/web/app.py` içinde tanımlı FastAPI rotaları:

### 4.1 `GET /review` — Kuyruk Sayfası

```python
@app.get("/review", response_class=HTMLResponse)
async def review_queue(request: Request):
    queue = fetch_all(
        """SELECT rq.*, sm.raw_text, sm.llm_extraction_json
           FROM match_review_queue rq
           JOIN staging_messages sm ON rq.staging_message_id = sm.id
           WHERE rq.resolved_at IS NULL
           ORDER BY rq.id ASC"""
    )
    html = _render("review.html", queue=queue)
    return HTMLResponse(html)
```

`review.html` Jinja2 template'i queue listesini renderlar.

### 4.2 `POST /review/{queue_id}/resolve` — Çözümleme

`action` ya `"approve"` ya `"reject"` (form gizli alanı). `resolved_entity_id` sadece approve'da zorunlu.

**Approve akışı:**
```python
if action == "approve" and resolved_entity_id:
    # 1. Review kaydını kapat
    execute_update(
        "UPDATE match_review_queue SET resolved_entity_id=%s, resolved_at=NOW(), "
        "resolved_by='webui' WHERE id=%s",
        (resolved_entity_id, queue_id),
    )

    # 2. staging'ten LLM extraction + match_result çek
    staging = fetch_one(
        "SELECT llm_extraction_json, match_result_json, status "
        "FROM staging_messages WHERE id=%s", (staging_id,)
    )

    # 3. JSON'ları Pydantic modellerine geri parse et
    extracted = HammaddeMesaji(...)
    match_results = {key: MatchResult(...) for key in field_mapping}

    # 4. Kullanıcının seçtiği entity_id'yi ilgili field'e yaz
    for key, etype in field_mapping.items():
        mr = match_dict.get(key)
        matched_id = (
            resolved_entity_id
            if key == row["field_type"]          # bu alan onaylandı
            else mr.get("matched_entity_id")     # diğer alanlar aynen kalsın
        )
        match_results[key] = MatchResult(
            entity_type=etype,
            ...,
            matched_entity_id=matched_id,
            ...,
            confidence=1.0,
            action="auto_accept",
        )

    # 5. ERP.fiyat_alma'ya yaz
    write_to_erp_fiyat_alma(extracted, match_results, staging_id)

    # 6. staging status'u güncelle
    execute_update("UPDATE staging_messages SET status='inserted' WHERE id=%s", (staging_id,))
```

**Reject akışı:**
```python
elif action == "reject":
    execute_update(
        "UPDATE match_review_queue SET resolved_entity_id=NULL, "
        "resolved_at=NOW(), resolved_by='webui' WHERE id=%s",
        (queue_id,),
    )
    # ERP'ye yazılmaz; staging status'u değişmez ("review" kalır)
```

### 4.3 `GET /api/entities/search` — AJAX Arama

Onay kuyruğundaki input kutusu için ERP'de LIKE araması yapar. **Pipeline'dan bağımsız**, sadece kullanıcı manuel aradığında tetiklenir.

```python
_ENTITY_SEARCH_MAP = {
    "tedarikci": ("ERP.tedarikciler", "tid", "firma_adi", "AND sil = 0"),
    "hammadde":  ("ERP.urunler",     "urun_id", "isim", "AND sil = 0 AND onay = 1"),
    "ambalaj":   ("ERP.ambalajlar",  "ambalaj_id", "isim", ""),
    "firma":     ("ERP.firma_isimleri", "firma_isim_id",
                  "firma_isim,unvan", "AND firma_isim_id IS NOT NULL"),
}

@app.get("/api/entities/search", response_class=JSONResponse)
async def search_entities(
    field_type: str = Query(...),
    q: str = Query(..., min_length=1),
    limit: int = Query(10, ge=1, le=50),
):
    table_info = _ENTITY_SEARCH_MAP.get(field_type)
    full_table, id_col, name_cols, extra_filter = table_info
    like_pattern = f"%{q}%"
    name_conditions = [f"{c} LIKE %s" for c in name_cols.split(",")]
    where_clause = " OR ".join(name_conditions)
    params = tuple([like_pattern] * len(name_cols.split(",")))
    rows = fetch_all(
        f"SELECT {id_col} AS id, {name_cols.split(',')[0]} AS name FROM {full_table} "
        f"WHERE ({where_clause}) {extra_filter} ORDER BY name ASC LIMIT %s",
        params + (limit,),
    )
    return [{"id": r["id"], "name": r["name"]} for r in rows]
```

**Dikkat:**
- `field_type` bilinmiyorsa 400 döner (`{"error": "Geçersiz field_type: ..."}`).
- `name_cols` virgülle ayrılmış birden çok kolon olabilir (örn. firma için `firma_isim,unvan`) → her birine OR ile LIKE uygulanır, ama dönüşte sadece **ilk kolon** `name` olarak yansıtılır.
- Filtre cümlesi sabit; parametreli sorgu **name** için, filter string'i whitelist'ten geldiği için doğrudan format'la gömülür.

---

## 5. Frontend: `review.html` Yapısı

`src/web/templates/review.html` — Jinja2 template, vanilla JS, custom CSS (framework yok).

### 5.1 Layout

```html
<div class="container">
    <nav><a href="/">← Ana Sayfa</a></nav>
    <h1>📋 Onay Kuyruğu</h1>
    <p class="subtitle">Düşük güvenli eşleşmeler — insan onayı bekliyor</p>

    {% if queue %}
        {% for item in queue %}
            <div class="card">
                <!-- Her review kaydı bir card -->
            </div>
        {% endfor %}
    {% else %}
        <div class="empty">
            <h2>✅ Onay bekleyen kayıt yok</h2>
            <p>Tüm eşleşmeler otomatik kabul edilmiş veya henüz mesaj işlenmemiş.</p>
        </div>
    {% endif %}
</div>
```

### 5.2 Card Yapısı (Her Review Kaydı İçin)

```
┌──────────────────────────────────────────────────────────────┐
│ #42 — [tedarikci]                              Mesaj #137   │  ← card-header
├──────────────────────────────────────────────────────────────┤
│ Çıkarılan Metin │ lux kimya                                  │  ← bilgi tablosu
│ Adaylar         │ Lux Kimya (skor: %87)                      │
│                 │ Lüx Kimya (skor: %74)                      │
├──────────────────────────────────────────────────────────────┤
│ Entity Seç:                                                   │  ← entity-selector
│                                                               │
│ [Lux Kimya %87 #5]  [Lüx Kimya %74 #12]   ← aday chips       │
│                                                               │
│ 🔍 [Ara (en az 2 karakter)...]   ← AJAX search input          │
│      ▼ sonuçlar (absolute pozisyonlu dropdown)               │
├──────────────────────────────────────────────────────────────┤
│ [✅ Onayla]  [❌ Reddet]                  ← form actions       │
└──────────────────────────────────────────────────────────────┘
```

### 5.3 Aday Chip'leri

Pipeline'ın `candidates` listesinden gelir. Her chip:

```html
<div class="candidate-chip"
     data-entity-id="{{ c.entity_id }}"
     data-entity-name="{{ c.entity_name }}">
    {{ c.entity_name }}
    <span class="score">%{{ "%.0f" | format(c.fuzzy_score) }}</span>
    <span class="entity-id">#{{ c.entity_id }}</span>
</div>
```

**JS seçim davranışı** (kart başına 1 seçim):
- Tıklanınca `.selected` class'ı eklenir (yeşil border + box-shadow)
- Aynı karttaki diğer chip'lerin seçimi kaldırılır
- Gizli input `resolved_entity_id` doldurulur
- "Onayla" butonu enable edilir
- AJAX search input temizlenir

### 5.4 AJAX Search Davranışı

- Input'a her `input` event'inde **300 ms debounce** (`searchTimers[queueId]`)
- En az 2 karakter → `GET /api/entities/search?field_type=...&q=...`
- Sonuçlar `.ajax-results` div'ine `.result-item` olarak eklenir
- Sonuç tıklanınca `resolved_entity_id` doldurulur, buton enable, chip seçimleri kaldırılır
- Input `blur` → 200 ms sonra sonuç dropdown'u kapatılır (tıklama fırsatı bırakır)
- Input `focus` → doluysa dropdown'u tekrar aç
- Hata durumunda `.search-status` span'ına kısa mesaj yazılır

### 5.5 Form Aksiyonları

```html
<form action="/review/{{ item.id }}/resolve" method="POST" class="resolve-form">
    <input type="hidden" name="action" value="approve">
    <input type="hidden" name="resolved_entity_id" class="resolved-entity-id" required>
    <button type="submit" class="btn-approve" disabled>✅ Onayla</button>
</form>
<form action="/review/{{ item.id }}/resolve" method="POST">
    <input type="hidden" name="action" value="reject">
    <button type="submit" class="btn-reject">❌ Reddet</button>
</form>
```

- **Approve butonu** başlangıçta `disabled`. Sadece chip/AJAX seçim sonrası enable.
- **Reject butonu** her zaman aktif — hiçbir şey seçmeden reddetmek mümkün.
- Submit sonrası `POST /review/{id}/resolve` → 303 redirect → `/review` (kuyruk sayfası yenilenir, çözülen kayıt artık görünmez).

### 5.6 Stiller (Özet)

- Container max-width 960px, padding 2rem
- Beyaz kart (#fff) + border + radius 8px, kart arası 1rem gap
- Renk paleti: accent mavi (`#2563eb`), success yeşil (`#16a34a`), danger kırmızı (`#dc2626`)
- Badge renkleri: tedarikci mavi, hammadde yeşil, ambalaj sarı
- Chip'ler 2px border + radius, hover'da açık mavi arka plan
- Sonuç dropdown absolute pozisyonlu, z-index 100, max-height 200px scroll
- Türkçe UI (tüm metin Türkçe)

---

## 6. Tam Akış (Mutlu Yol Örneği)

```
1. Personel WhatsApp'tan mesaj alır:
   "Mega Kimya
    Farma Gliserin %99.7
    Alındı
    Usd kg x  1,88
    IBC 1000 kg
    to_mus: rex müşteri"

2. Evolution webhook → staging_messages INSERT (status='pending')

3. Pipeline çalışır:
   a. prefilter_and_update → geçerli
   b. extract_from_message → HammaddeMesaji (tedarikci='Mega Kimya', urun='Farma Gliserin %99.7',
                                              ambalaj='IBC', fiyat=1.88, para_birimi='USD')
   c. match_field('tedarikci', 'Mega Kimya')
      → alias tablosunda 'mega kimya' normalize edilir → tam eşleşme: tid=1
      → AUTO_ACCEPT, confidence=1.0
   d. match_field('hammadde', 'Farma Gliserin %99.7')
      → alias yok → fuzzy adaylar → 'Farma Gliserin' (skor 95) LLM onayladı
      → AUTO_ACCEPT, confidence=0.95
   e. match_field('ambalaj', 'IBC')
      → alias tablosunda 'ibc' → ambalaj_id=1
      → AUTO_ACCEPT, confidence=1.0

4. Hepsi AUTO_ACCEPT olduğu için ERP.fiyat_alma'ya yazılır (fid=21000)
   → staging status='inserted'
   → match_review_queue'ya INSERT yok

5. Kuyruk sayfası boş: "✅ Onay bekleyen kayıt yok"
```

### Düşük Güven Örneği

```
1. Mesaj: "Lüx Kimya, gliserin, 2 USD/kg, IBC"
2. Pipeline:
   a. match_field('tedarikci', 'Lüx Kimya')
      → fuzzy adaylar: 'Lux Kimya' (skor 87), 'Lüks Kimya' (skor 74)
      → LLM 'Lux Kimya'yı onayladı ama confidence=0.87 (threshold 0.85'in altında)
      → REVIEW aksiyonu, candidates=[Lux Kimya, Lüks Kimya]
   b. match_field('hammadde', 'gliserin')
      → fuzzy aday yok, hiçbir şey eşleşmedi
      → NEW_ENTITY, candidates=[]

3. match_review_queue'ya 2 INSERT:
   - (staging_id=X, field_type='tedarikci', extracted_text='Lüx Kimya',
      candidate_matches_json=[{Lux Kimya,87,llm_approved=true}, {Lüks Kimya,74,false}])
   - (staging_id=X, field_type='hammadde', extracted_text='gliserin',
      candidate_matches_json=[])

4. /review sayfası 2 kart gösterir

5. Kullanıcı tedarikçi kartında 'Lux Kimya' chip'ini seçer → Onayla
   → staging'teki 'tedarikci' alanı matched_entity_id=5 (Lux Kimya tid)
   → write_to_erp_fiyat_alma çağrılır ama 'hammadde' için resolved_entity_id yok
   → Hata loglanır, status='review' kalır

6. (İyileştirme önerisi: tüm alanlar onaylanmadan ERP yazımı yapılmamalı;
   mevcut kod partial approve'u kabul eder ama ERP writer hammadde olmadan yazamaz.)
```

---

## 7. Veri Modeli Detayları (Pydantic)

### `MatchCandidate`

```python
class MatchCandidate(BaseModel):
    entity_id: int
    entity_name: str
    entity_name_normalized: str
    fuzzy_score: float       # 0-100, rapidfuzz
    llm_approved: bool       # LLM bu adayı uygun buldu mu?
```

### `MatchResult`

```python
class MatchResult(BaseModel):
    entity_type: EntityType
    extracted_text: str              # LLM'in çıkardığı ham metin
    extracted_text_normalized: str   # Normalize edilmiş hali
    action: MatchAction              # AUTO_ACCEPT / REVIEW / NEW_ENTITY
    confidence: float                # 0.0-1.0
    matched_entity_id: Optional[int]
    matched_entity_name: Optional[str]
    candidates: list[MatchCandidate] # REVIEW/NEW_ENTITY için dolu
    reason: str                      # debug için
```

Bu Pydantic objeleri `model_dump(mode="json")` ile JSON'a çevrilip DB'ye yazılır ve `fromjson` Jinja2 filter'ı ile HTML'de parse edilir.

---

## 8. Önemli Tasarım Kararları

| Karar | Neden |
|---|---|
| **Her alan için ayrı review kaydı** (tedarikçi/hammadde/ambalaj) | Bir mesajda 3 alan da düşük güvenli olabilir; hepsini ayrı kartlarda görmek UX olarak daha temiz. |
| **Onay/reddet sonrası 303 redirect → /review** | PRG pattern (Post/Redirect/Get); form yeniden gönderimini önler. |
| **AJAX arama 300 ms debounce** | Her tuş vuruşunda DB sorgusu atmamak için. |
| **AJAX arama min 2 karakter** | 1 karakter çok geniş sonuç verir, kullanıcı deneyimi kötü. |
| **Approve'da resolved_entity_id zorunlu** | Boş onay gönderilirse buton zaten disabled, ama server-side de `and resolved_entity_id` guard'ı var. |
| **`write_to_erp_fiyat_alma` resolve'da** | Onay direkt ERP yazımı tetikler — kullanıcı ayrıca "ERP'ye yaz" butonuna basmaz. |
| **`resolved_by='webui'` sabit** | Şu an auth yok; ileride user_id eklenebilir. |
| **`status='review'` kalır reject sonrası** | Mesaj tamamen düşmez; manuel müdahale gerekirse staging_messages tablosundan tekrar tetiklenebilir. |

---

## 9. Bilinen Sınırlar ve İyileştirme Alanları

1. **Partial approve**: Tek alan onaylanınca ERP'ye yazılmaya çalışılır; diğer alanlar boşsa writer hata loglar ama review kaydı kapanır. İdeal: tüm alanlar onaylanmadan ERP yazımı yapılmamalı.

2. **`sm.raw_text` ve `sm.llm_extraction_json` join edilmiş ama gösterilmiyor**: Mesaj bağlamı kaybolmuş. İyileştirme: kartın başına mesajın ilk 200 karakterini göster.

3. **Review queue'da pagination yok**: 1000+ kayıt olursa sayfa ağırlaşır. `LIMIT 50` eklenebilir.

4. **`field_type` ENUM sadece 3 değer**: Yeni entity tipi (örn. `marka`) eklemek için hem DB ENUM'u hem `_ENTITY_SEARCH_MAP` hem Jinja template badge class'ı güncellenmeli.

5. **Auth yok**: Herkes review yapabilir. Production'da basit bir login veya IP kısıtlaması gerekli.

6. **Reject için neden zorunlu değil**: Kullanıcı yanlışlıkla reddederse mesaj tamamen düşer (ERP'ye yazılmaz). İyileştirme: reject için confirmation modal veya red sebebi (textarea) eklenebilir.

---

## 10. Başka Projede Yeniden Kurulum İçin Kontrol Listesi

Yeni projede benzer bir sayfa kurmak isteyen bir agent şu adımları izlemeli:

### 10.1 Veritabanı

```sql
CREATE TABLE IF NOT EXISTS review_queue (
    id INT AUTO_INCREMENT PRIMARY KEY,
    source_record_id INT NOT NULL,           -- sizin "staging_messages" karşılığınız
    field_type ENUM('your_entity1','your_entity2') NOT NULL,
    extracted_text VARCHAR(255),
    candidate_matches_json JSON,             -- [{entity_id, entity_name, fuzzy_score, llm_approved}]
    resolved_entity_id INT NULL,
    resolved_by VARCHAR(100) NULL,
    resolved_at DATETIME NULL,
    FOREIGN KEY (source_record_id) REFERENCES source_table(id)
);
```

### 10.2 Pipeline'da INSERT

Eşleştirme modülünüzde `REVIEW` veya `NEW_ENTITY` aksiyonları için bu tabloya INSERT atın:

```python
if result.action in (MatchAction.REVIEW, MatchAction.NEW_ENTITY):
    execute_insert(
        "INSERT INTO review_queue (source_record_id, field_type, extracted_text, candidate_matches_json) VALUES (%s, %s, %s, %s)",
        (source_id, result.entity_type.value, result.extracted_text,
         json.dumps([c.model_dump(mode="json") for c in result.candidates]))
    )
```

### 10.3 Backend Endpoint'leri

```python
@app.get("/review")
async def review_queue(request):
    queue = fetch_all(
        "SELECT rq.* FROM review_queue rq WHERE rq.resolved_at IS NULL ORDER BY rq.id ASC"
    )
    return HTMLResponse(_render("review.html", queue=queue))

@app.post("/review/{queue_id}/resolve")
async def resolve_review(queue_id: int, action: str = Form(...), resolved_entity_id: Optional[int] = Form(None)):
    if action == "approve" and resolved_entity_id:
        # 1. review_queue'yu kapat
        # 2. source_table'dan extraction + match_result çek
        # 3. resolved_entity_id'yi ilgili field'e yaz
        # 4. ERP/DB'nize yaz (write_to_*)
        # 5. source_table status'unu güncelle
    elif action == "reject":
        # sadece kapat, ERP'ye yazma
    return RedirectResponse("/review", status_code=303)

@app.get("/api/entities/search")
async def search_entities(field_type: str = Query(...), q: str = Query(...)):
    # field_type -> tablo eşlemesinden SELECT ... LIKE %q%
    return [{"id": row["id"], "name": row["name"]} for row in rows]
```

### 10.4 Frontend

`review.html`'i kopyalayıp şunları değiştirin:
- `field_type` badge sınıfları (CSS `.badge-{field_type}`)
- `_ENTITY_SEARCH_MAP` (Python) ↔ JS'teki `data-field-type` attribute'u
- Approve sonrası tetiklenecek `write_to_*` fonksiyonu
- Stiller projenizin tasarım sistemine uygun şekilde

### 10.5 JS Davranışı (Birebir Kopyalanabilir)

- Chip seçimi (tek seçim, görsel feedback)
- AJAX search debounce (300 ms)
- Approve butonu enable/disable
- Form aksiyonları (approve/reject)
- Approve form'unda gizli `resolved_entity_id` input

---

## 11. Hızlı Referans: Dosya Haritası

| Dosya | Sorumluluk |
|---|---|
| `src/web/app.py` | `/review`, `/review/{id}/resolve`, `/api/entities/search` endpoint'leri |
| `src/web/templates/review.html` | Kuyruk sayfası UI (HTML + CSS + JS) |
| `src/pipeline.py` | `_process_staging_record`, `_save_match_result` (kuyruğa INSERT) |
| `src/matching/models.py` | `EntityType`, `MatchAction`, `MatchCandidate`, `MatchResult` Pydantic modelleri |
| `src/matching/matcher.py` | `match_field`, `_fuzzy_candidates`, ESKİ/İPTAL filtre |
| `src/matching/db_loader.py` | `get_entities()` (ERP'den entity listesi), `_TABLE_MAP`, `_FILTER_MAP` |
| `src/matching/normalizer.py` | `normalize()`, `is_excluded_entity_name()` |
| `src/erp/writer.py` | `write_to_erp_fiyat_alma` (approve sonrası ERP'ye yazım) |
| `src/db/connection.py` | `execute_insert`, `execute_update`, `fetch_all`, `fetch_one` |
| `db-schema.sql` | `match_review_queue` tablo tanımı (kaynak) |
| `migrations/0001_initial_schema.sql` | SOURCE db-schema.sql |

---

## 12. Özet

**Onay kuyruğu sayfası**, otomatik eşleştirme pipeline'ının insanla buluşma noktasıdır:

1. **Veri kaynağı**: `match_review_queue` tablosu (pipeline tarafından doldurulur)
2. **Görüntüleme**: `GET /review` → tüm `resolved_at IS NULL` kayıtlar
3. **Kullanıcı aksiyonu**: Chip seç / AJAX arama / Reject
4. **Çözümleme**: `POST /review/{id}/resolve`
   - Approve → review kapat + ERP yaz + status='inserted'
   - Reject → review kapat (ERP yazma yok)
5. **AJAX destek**: Manuel ERP araması `/api/entities/search?field_type=&q=`

Tüm bu yapı **modüler ve genellenebilir**: yeni bir entity tipi eklemek için DB ENUM'una + `_ENTITY_SEARCH_MAP`'e + Jinja badge class'ına ekleme yapılır, başka dosya değişmez.