# Q-Pricing API Dokümantasyonu

Tüm backend işlemleri `/api/v1/` altından programatik olarak erişilebilir.

**Kural:** Backend'deki her yeni işlem için bu dokümantasyon güncellenmelidir.
Yeni endpoint ekleyen her değişiklikte bu dosya da güncellenmelidir.

## Genel Bilgi

- **Base URL:** `http://<sunucu>:8000/api/v1`
- **Format:** JSON
- **Form Verisi:** `multipart/form-data` (FastAPI `Form` parametreleri)
- **Otomatik Dokümantasyon:** Swagger UI → `http://<sunucu>:8000/docs`
- **Alternatif:** ReDoc → `http://<sunucu>:8000/redoc`

### Mevcut Endpoint'ler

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
| GET | `/api/v1/product-match-settings` | Ürün ara veya otomatik eşleştirmeden çıkarılanları listele |
| PUT | `/api/v1/product-match-settings/{product_id}` | Bir ürünün otomatik eşleştirme ayarını değiştir |
| POST | `/api/v1/match` | Entity eşleştirme yap |
| GET | `/api/v1/review` | Onay kuyruğunu listele |
| POST | `/api/v1/review/{id}/resolve` | Review kaydını çözümle |
| GET | `/api/v1/aliases` | Alias tablosunu listele |
| POST | `/api/v1/aliases` | Yeni alias ekle |
| POST | `/api/v1/erp/write` | Staging mesajını ERP'ye yaz |
| GET | `/api/v1/fiyat-kayitlari` | Local fiyat kayıtlarını listele |
| GET | `/api/v1/memory/search` | Bellekte ara |
| GET | `/api/v1/memory` | Belleği listele |
| GET | `/api/v1/evolution/instances` | Evolution instance'larını listele |
| GET | `/api/v1/evolution/groups/{instance}` | Bir instance'ın gruplarını listele |
| GET | `/api/v1/evolution/settings` | Kayıtlı Evolution ayarlarını döndür |
| POST | `/api/v1/evolution/settings` | Evolution ayarlarını kaydet |
| POST | `/evolution/webhook` | Evolution API webhook (harici) |

---

## Endpoint Detayları

### GET /api/v1/health

Sistem sağlık kontrolü.

**Cevap:**
```json
{
  "status": "ok",
  "version": "0.1.0",
  "db": true
}
```

**Alanlar:**
- `status` (string): her zaman `"ok"`
- `version` (string): uygulama versiyonu
- `db` (bool): MySQL bağlantısı başarılı mı

---

### GET /api/v1/messages

Staging mesajlarını listeler.

**Query Parametreleri:**
| Parametre | Tip | Varsayılan | Açıklama |
|---|---|---|---|
| `status` | string | yok | Filtre: `pending` / `extracted` / `matched` / `review` / `inserted` / `failed` / `ignored` |
| `limit` | int | 50 | Maksimum sonuç (1-500) |

**Cevap (array):**
```json
[
  {
    "id": 1,
    "source_message_id": null,
    "raw_text": "Tedarikçi Firma: ZA-UX ...",
    "status": "inserted",
    "llm_extraction_json": null,
    "match_result_json": null,
    "erp_record_id": 100,
    "created_at": "2026-08-03 10:00:00"
  }
]
```

---

### GET /api/v1/messages/{message_id}

Tek staging mesajını ID ile getirir.

**Path Parametresi:**
- `message_id` (int): staging_messages.id

**Cevap:** Yukarıdaki mesaj objesi ile aynı.

**Hata:**
- `404` — mesaj bulunamadı
  ```json
  {"detail": "Message not found"}
  ```

---

### POST /api/v1/messages

Yeni staging mesajı ekler ve pipeline'ı tetikler (ön filtre → LLM → eşleştirme → auto-accept/review).

**Form Parametreleri:**
| Parametre | Tip | Zorunlu | Açıklama |
|---|---|---|---|
| `raw_text` | string | evet | Ham WhatsApp mesaj metni |
| `source_message_id` | string | hayır | Kaynak mesaj ID (idempotency) |

**Cevap:**
```json
{
  "staging_id": 123,
  "status": "inserted",
  "final_status": "inserted"
}
```

**`final_status` değerleri:**
- `inserted` — ERP'ye yazıldı
- `review` — insan onayı gerekli
- `ignored` — ön filtre eledi
- `failed` — hata oluştu
- `extracted` / `matched` — ara durumlar

---

### POST /api/v1/pipeline/run

Bekleyen (`pending` statüsündeki) mesajları pipeline'dan geçirir.

**Form Parametreleri:**
| Parametre | Tip | Varsayılan | Açıklama |
|---|---|---|---|
| `limit` | int | 10 | Tek seferde işlenecek maksimum mesaj (1-100) |

**Cevap:**
```json
{
  "processed": 3,
  "total": 3
}
```

---

### GET /api/v1/pipeline/status/{staging_id}

Bir staging mesajının pipeline sonucunu sorgular.

**Path Parametresi:**
- `staging_id` (int): staging_messages.id

**Cevap:**
```json
{
  "staging_id": 123,
  "status": "inserted",
  "erp_record_id": 100
}
```

**Hata:** `404` — mesaj bulunamadı.

---

### POST /api/v1/extract

Bir mesajı LLM ile parse eder. **Pipeline çalıştırmaz** — sadece extraction yapar,
staging'e yazmaz, eşleştirme yapmaz.

**Form Parametreleri:**
| Parametre | Tip | Zorunlu | Açıklama |
|---|---|---|---|
| `raw_text` | string | evet | Ham mesaj metni |

**Cevap:**
```json
{
  "status": "ok",
  "extracted": {
    "durum": "alinmadi",
    "tedarikci_firma_raw": "ZA-UX Kimya",
    "alici_firma_raw": null,
    "urun_raw": "Farma Gliserin",
    "marka": null,
    "mensei": null,
    "fiyat": 1.88,
    "para_birimi": "USD",
    "birim": "kg",
    "kdv_haric": true,
    "ambalaj_raw": "IBC",
    "ambalaj_kg": null,
    "teslim_yeri": null,
    "odeme_sekli": null,
    "fiyat_gecerlilik_gun": null,
    "musteri_adi_raw": null,
    "belirsiz_alanlar": []
  }
}
```

**Hata durumunda:**
```json
{"status": "error", "error": "hata mesajı"}
```

---

### GET /api/v1/entities/search

ERP tablolarında entity arar (LIKE sorgusu).

**Query Parametreleri:**
| Parametre | Tip | Zorunlu | Açıklama |
|---|---|---|---|
| `field_type` | string | evet | `tedarikci` / `hammadde` / `ambalaj` / `firma` |
| `q` | string | evet | Aranan metin (min 1 karakter) |
| `limit` | int | 10 | Maksimum sonuç (1-50) |

**Arama tablosu eşlemesi:**

| field_type | ERP Tablosu | ID Kolonu | İsim Kolonu | Filtre |
|---|---|---|---|---|
| `tedarikci` | `ERP.tedarikciler` | `tid` | `firma_adi` | `sil = 0` |
| `hammadde` | `ERP.urunler` | `urun_id` | `isim` | `sil = 0 AND onay = 1` |
| `ambalaj` | `ERP.ambalajlar` | `ambalaj_id` | `isim` | — |
| `firma` | `ERP.firma_isimleri` | `firma_isim_id` | `firma_isim`, `unvan` | `firma_isim_id IS NOT NULL` |

**Cevap (array):**
```json
[
  {"id": 5, "name": "ZA-UX Kimya"},
  {"id": 12, "name": "Zauxal Kimya"}
]
```

**Hata:** `400` — geçersiz `field_type`.

---

### GET /api/v1/product-match-settings

Boş `q` kayıtlı dışlamaları listeler. Dolu `q` ürün adına göre en fazla 30 aktif ERP ürünü döndürür. Reçeteli ürünler de ayarlarda aranabilir ve dışlanabilir. Aramada boşluklar yok sayılır. `id`, `ERP.urunler.urun_id` değeridir.

```json
[{"id":126,"name":"GAZYAĞI İMALAT KARIŞIM QUEMEN","excluded":true}]
```

### PUT /api/v1/product-match-settings/{product_id}

JSON istek ve yanıt örneği: `{"excluded":true}`. `false` işareti kaldırır. Var olmayan veya aktif olmayan bir ürünü dışlama isteği `404` döner. İşaretli ürün, kayıtlı bir alias üzerinden de otomatik seçilemez. Elle ürün araması mevcut ürün filtreleriyle çalışır.

### POST /api/v1/match

Tek bir entity alanı için hibrit eşleştirme yapar
(alias → fuzzy → LLM, PRD §9.1 akışı).

**Form Parametreleri:**
| Parametre | Tip | Zorunlu | Açıklama |
|---|---|---|---|
| `field_type` | string | evet | `tedarikci` / `hammadde` / `ambalaj` |
| `text` | string | evet | Eşleştirilecek ham metin |

**Cevap:**
```json
{
  "entity_type": "tedarikci",
  "extracted_text": "ZA-UX Kimya",
  "extracted_text_normalized": "zauxkimya",
  "action": "auto_accept",
  "confidence": 0.95,
  "matched_entity_id": 5,
  "matched_entity_name": "ZA-UX Kimya",
  "candidates": [
    {
      "entity_id": 5,
      "entity_name": "ZA-UX Kimya",
      "entity_name_normalized": "zauxkimya",
      "fuzzy_score": 100.0,
      "llm_approved": true
    }
  ],
  "reason": "Alias tablosunda tam eşleşme bulundu"
}
```

**`action` değerleri:**
- `auto_accept` — yüksek güven, direkt kabul
- `review` — orta/düşük güven, onay kuyruğu
- `new_entity` — eşleşme yok, yeni kayıt önerisi

**Hata:** `400` — geçersiz `field_type`.

---

### GET /api/v1/review

İnsan onay kuyruğunu listeler.

**Query Parametreleri:**
| Parametre | Tip | Varsayılan | Açıklama |
|---|---|---|---|
| `unresolved_only` | bool | true | `true` = sadece çözülmemiş kayıtlar |
| `limit` | int | 50 | Maksimum sonuç (1-500) |

**Cevap (array):**
```json
[
  {
    "id": 42,
    "staging_message_id": 100,
    "field_type": "tedarikci",
    "extracted_text": "Bilinmeyen Kimya",
    "candidate_matches_json": {"candidates": []},
    "resolved_at": null,
    "raw_text": "Tedarikçi Firma: Bilinmeyen Kimya ...",
    "llm_extraction_json": {"durum": "alinmadi", "...": "..."}
  }
]
```

---

### POST /api/v1/review/{queue_id}/resolve

Review kaydını çözümler. Onaylanırsa alias tablosuna yazılır ve ERP'ye yazılır.

**Path Parametresi:**
- `queue_id` (int): match_review_queue.id

**Form Parametreleri:**
| Parametre | Tip | Zorunlu | Açıklama |
|---|---|---|---|
| `action` | string | evet | `approve` veya `reject` |
| `resolved_entity_id` | int | approve için | Onaylanan entity ID |
| `resolved_entity_name` | string | hayır | Onaylanan entity adı |

**Cevap:**
```json
{
  "status": "ok",
  "action": "approve",
  "erp_written": true
}
```

**Notlar:**
- `action=approve` ve `resolved_entity_id` eksikse → `400`
- Onayda `save_alias` + `write_to_erp_fiyat_alma` çalışır (web UI ile aynı mantık)
- `erp_written=false` ise log dosyasına bakın (extraction/eşleşme eksik olabilir)

---

### GET /api/v1/aliases

Entity alias tablosunu listeler (öğrenen bellek, PRD §9.2).

**Query Parametreleri:**
| Parametre | Tip | Varsayılan | Açıklama |
|---|---|---|---|
| `entity_type` | string | yok | `tedarikci` / `hammadde` / `ambalaj` |
| `limit` | int | 100 | Maksimum sonuç (1-1000) |

**Cevap (array):**
```json
[
  {
    "id": 1,
    "entity_type": "tedarikci",
    "alias_text_normalized": "zauxkimya",
    "entity_id": 5,
    "created_at": "2026-08-03 10:00:00"
  }
]
```

---

### POST /api/v1/aliases

Yeni entity alias ekler.

**Form Parametreleri:**
| Parametre | Tip | Zorunlu | Açıklama |
|---|---|---|---|
| `entity_type` | string | evet | `tedarikci` / `hammadde` / `ambalaj` |
| `alias_text` | string | evet | Ham alias metni (otomatik normalize edilir) |
| `entity_id` | int | evet | Eşleşen entity ID |

**Cevap:**
```json
{
  "status": "ok",
  "entity_type": "tedarikci",
  "alias_normalized": "zauxkimya",
  "entity_id": 5
}
```

---

### POST /api/v1/erp/write

Bir staging mesajını ERP'ye yazar (manuel trigger).

**Form Parametreleri:**
| Parametre | Tip | Zorunlu | Açıklama |
|---|---|---|---|
| `staging_id` | int | evet | staging_messages.id |

**Cevap:**
```json
{"status": "ok", "erp_record_id": 100}
```

**Durumlar:**
- `ok` — ERP'ye yazıldı (`erp_record_id` = local fiyat_kayitlari ID)
- `skipped` — mesaj zaten `inserted` statüsünde
- `error` — hata (`error` alanında mesaj)

**Hatalar:**
- `404` — staging mesajı bulunamadı
- `400` — LLM çıktısı veya eşleşme sonucu eksik

---

### GET /api/v1/fiyat-kayitlari

Local `fiyat_kayitlari` tablosunu listeler.

**Query Parametreleri:**
| Parametre | Tip | Varsayılan | Açıklama |
|---|---|---|---|
| `limit` | int | 50 | Maksimum sonuç (1-500) |
| `tedarikci_id` | int | yok | Tedarikçi filtresi |
| `hammadde_id` | int | yok | Hammadde filtresi |

**Cevap (array):**
```json
[
  {
    "id": 1,
    "tedarikci_id": 1,
    "hammadde_id": 2,
    "ambalaj_id": 3,
    "fiyat": 1.88,
    "para_birimi": "USD",
    "durum": "alinmadi",
    "created_at": "2026-08-03 10:00:00"
  }
]
```

---

### GET /api/v1/memory/search

mem0 belleğinde anlam benzerliğine göre arar.

**Query Parametreleri:**
| Parametre | Tip | Varsayılan | Açıklama |
|---|---|---|---|
| `q` | string | (zorunlu) | Aranacak metin (min 1 karakter) |
| `entity_type` | string | yok | Filtre: `tedarikci` / `hammadde` / `ambalaj` |
| `limit` | int | 20 | Maksimum sonuç (1-100) |

**Cevap (array):**
```json
[
  {
    "memory": "bellek içeriği",
    "metadata": {"staging_id": 100, "entity_type": "tedarikci"},
    "score": 0.85
  }
]
```

**Not:** mem0 devre dışıysa boş array döner.

---

### GET /api/v1/memory

Tüm belleği listeler.

**Query Parametreleri:**
| Parametre | Tip | Varsayılan | Açıklama |
|---|---|---|---|
| `entity_type` | string | yok | İsteğe bağlı filtre |
| `limit` | int | 50 | Maksimum sonuç (1-200) |

---

### GET /api/v1/evolution/instances

Evolution API'deki tüm instance'ları listeler (`GET {evolution_url}/instance/fetchInstances`).
Global API key tüm instance'ları, instance key yalnızca kendisini döndürür.

**Cevap (array):**
```json
[
  {
    "instanceName": "emir",
    "status": "open",
    "owner": "905301234567@s.whatsapp.net",
    "profileName": "Emir"
  }
]
```

**Hatalar:**
- `502` — Evolution API'ye ulaşılamadı veya key yetkisiz (`detail` alanında sebep)

---

### GET /api/v1/evolution/groups/{instance_name}

Bir instance'a ait WhatsApp gruplarını listeler (`GET {evolution_url}/group/fetchAllGroups/{instance_name}`).

**Path Parametresi:**
- `instance_name` (string): Evolution'daki instance adı

**Cevap (array):**
```json
[
  {
    "groupJid": "1203630294395013@g.us",
    "subject": "Hammadde Fiyatları",
    "groupOwner": "905301234567@s.whatsapp.net"
  }
]
```

**Hatalar:**
- `502` — Evolution API'ye ulaşılamadı veya key yetkisiz

---

### GET /api/v1/evolution/settings

Kayıtlı Evolution ayarlarını döndürür. API key maskelenir (son 4 karakter hariç).

**Cevap:**
```json
{
  "instance_name": "emir",
  "group_jids": ["1203630294395013@g.us"],
  "url": "http://192.168.1.205",
  "api_key_masked": "9892"
}
```

---

### POST /api/v1/evolution/settings

Evolution ayarlarını kaydeder. Yalnızca `instance_name` ve `group_jids` değiştirilebilir;
`url` ve `api_key` yalnızca `.env` veya doğrudan DB'den değişir.

**Body (JSON):**
```json
{
  "instance_name": "emir",
  "group_jids": ["1203630294395013@g.us", "120363123456789@g.us"]
}
```

**Cevap:**
```json
{
  "status": "ok",
  "instance_name": "emir",
  "group_jids": ["1203630294395013@g.us"]
}
```

**Not:** `group_jids` boş liste ise tüm gruplar kabul edilir (filtre kapanır).
Kayıt anında geçerli olur; restart gerekmez.

---

## Webhook (Harici — Evolution API)

### POST /evolution/webhook

Evolution API'nin WhatsApp mesajları için attığı webhook.

Grup mesajında `data.key.participant`, `data.key.participantAlt` veya kök
`sender` içindeki telefon numarası `ERP.wp_mesaj_hesaplar.number` ile eşleşirse,
satırdaki insan okunur `isim` değeri fiyat kaydının `sender_name` ve
`instance_id` alanlarına yazılır.
**Bu endpoint q-pricing'in dış çağrıları içindir — kendi API tüketicileriniz bu endpoint'i kullanmaz.**

- Header: `x-webhook-secret` (opsiyonel, `EVOLUTION_WEBHOOK_SECRET` set edilmişse zorunlu)
- Event: `messages.upsert`
- Akış: secret doğrula → grup JID filtresi → mesaj metni çıkar → staging'e yaz → arka planda pipeline çalıştır

Detaylar: `AGENTS.md` → Evolution API Entegrasyonu bölümü.

---

## Mevcut Durumlar (staging_messages.status)

| Değer | Açıklama |
|---|---|
| `pending` | Pipeline sırasında bekliyor |
| `ignored` | Ön filtre eledi (fiyat mesajı değil) |
| `extracted` | LLM extraction tamamlandı |
| `matched` | Eşleştirme tamamlandı |
| `review` | İnsan onayı gerekli |
| `inserted` | ERP'ye yazıldı |
| `failed` | Hata oluştu |

---

## Hata Formatı

Tüm hatalar FastAPI standart formatındadır:

```json
{"detail": "Hata mesajı"}
```

| HTTP Kodu | Anlamı |
|---|---|
| `400` | Geçersiz parametre |
| `404` | Kaynak bulunamadı |
| `500` | Sunucu hatası |

---

## Örnek Kullanımlar (curl)

```bash
# Sağlık kontrolü
curl http://localhost:8000/api/v1/health

# Mesaj ekle + pipeline tetikle
curl -X POST http://localhost:8000/api/v1/messages \
  -F "raw_text=Tedarikçi Firma: ZA-UX ..."

# Bekleyen mesajları işle
curl -X POST http://localhost:8000/api/v1/pipeline/run \
  -F "limit=10"

# Entity ara
curl "http://localhost:8000/api/v1/entities/search?field_type=tedarikci&q=zaux"

# Entity eşleştir
curl -X POST http://localhost:8000/api/v1/match \
  -F "field_type=tedarikci" -F "text=ZA-UX Kimya"

# Review onayla
curl -X POST http://localhost:8000/api/v1/review/42/resolve \
  -F "action=approve" -F "resolved_entity_id=5"

# Alias ekle
curl -X POST http://localhost:8000/api/v1/aliases \
  -F "entity_type=tedarikci" -F "alias_text=ZA-UX" -F "entity_id=5"
```

---

## Python Örneği (httpx)

```python
import httpx

BASE = "http://localhost:8000/api/v1"

# Mesaj ekle ve pipeline'ı tetikle
resp = httpx.post(
    f"{BASE}/messages",
    data={"raw_text": "Tedarikçi Firma: ZA-UX Kimya ..."},
)
msg = resp.json()
print("staging_id:", msg["staging_id"], "status:", msg["final_status"])

# Sonucu sorgula
status = httpx.get(f"{BASE}/pipeline/status/{msg['staging_id']}").json()
print(status)
```

---

## Güncelleme Kuralı

Bu dokümantasyon, backend'deki tüm programatik işlemlerin referansıdır:

1. **Yeni endpoint eklenirse** → bu dosyaya endpoint tablosu + detay bölümü ekle.
2. **Mevcut endpoint değişirse** → parametre, cevap şeması ve açıklamaları güncelle.
3. **Response modeli değişirse** → JSON örneklerini güncelle.
4. **Yeni durum değeri eklerse** → "Mevcut Durumlar" tablosunu güncelle.

`AGENTS.md`'deki "API Dokümantasyonu" kuralına uy. Yeni backend işlemi →
API endpoint'i → doküman güncellemesi zinciri asla koparılmaz.
