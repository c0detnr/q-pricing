# Evolution Ayarlar Sayfası — Tasarım

## Özet

Q-Pricing web arayüzüne bir ayarlar sayfası eklenir. Kullanıcı bu sayfadan Evolution API'deki instance'ları listeleyip birini seçebilir, seçilen instance'a ait WhatsApp gruplarından birden fazlasını işaretleyip kaydedebilir. Seçimler veritabanındaki genel `settings` tablosunda saklanır; `.env` değerlerinin yerine geçer (override) ve anında geçerli olur — restart gerekmez.

## Amaç

- `EVOLUTION_INSTANCE_NAME` ve `EVOLUTION_GROUP_JIDS` ayarlarını `.env` dosyasını elle düzenlemeden web arayüzünden yönetmek.
- Birden fazla grup JID'i seçilebilir; tek instance seçilebilir.

## Veritabanı

Yeni tablo `settings` (key/value, JSON value):

```sql
CREATE TABLE settings (
    `key` VARCHAR(100) PRIMARY KEY,
    `value` JSON NOT NULL,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
);
```

Evolution kayıtları:

| key | value |
|---|---|
| `evolution.instance_name` | `"emir"` (string) |
| `evolution.group_jids` | `["1203630294395013@g.us", ...]` (JSON array) |
| `evolution.url` | `"http://192.168.1.205"` (string) |
| `evolution.api_key` | `"120363411910229892"` (string) |

Override kuralı: Settings tablosunda kayıt varsa `.env`'den üstündür; yoksa `.env` değeri kullanılır. `evolution.url` ve `evolution.api_key` için de settings yazılabildiği için bu iki değer de aynı mekanizmadan okunur.

## Mimari

### `src/settings/service.py` (yeni)

`SettingsService` sınıfı:

- `get(key: str) -> Any | None` — JSON value döndürür
- `set(key: str, value: Any) -> None` — kaydeder (JSON'a serialize eder)
- `get_all() -> dict[str, Any]` — tüm settings'leri döndürür
- `get_evolution_url() -> str` — settings'ten, yoksa `.env`'den
- `get_evolution_api_key() -> str` — settings'ten, yoksa `.env`'den
- `get_instance_name() -> str | None` — settings'ten
- `get_group_jids() -> list[str]` — settings'ten, yoksa `.env`'den parse eder
- `set_instance_name(name: str) -> None`
- `set_group_jids(jids: list[str]) -> None`

Mevcut `src/db/config.py` `Settings` sınıfı değişmez; servis `.env` değerlerini fallback olarak kullanır.

### `src/ingestion/evolution.py` (değişir)

- `_allowed_group_jids()` — artık `SettingsService.get_group_jids()`'i kullanır; boşsa tüm gruplar kabul edilir (mevcut davranış).
- `is_evolution_enabled()` — instance adı ve api key'i settings'ten okur (fallback `.env`).
- Yeni: `fetch_instances() -> list[dict]` — `GET {url}/instance/fetchInstances`, apikey header. Dönen liste `{instanceName, status, owner, ...}` alanlarını içerir.
- Yeni: `fetch_groups(instance_name: str) -> list[dict]` — `GET {url}/group/fetchAllGroups/{instance_name}`, apikey header. Dönen liste `{groupJid, subject, ...}` alanlarını içerir.
- Yeni: `_send_whatsapp_reply` ve reply gönderme akışı instance adını `SettingsService.get_instance_name()`'den alır (fallback `.env`).

### API endpoint'leri (`src/web/api.py` — değişir)

| Metot | Path | Açıklama |
|---|---|---|
| GET | `/api/v1/evolution/instances` | Evolution'dan canlı instance listesi |
| GET | `/api/v1/evolution/groups/{instance}` | Seçilen instance'ın grupları |
| GET | `/api/v1/evolution/settings` | Kayıtlı ayarlar (instance_name + group_jids + url + api_key maskeli) |
| POST | `/api/v1/evolution/settings` | Kaydet: `{instance_name, group_jids}` |

Güvenlik: API key yanıtlarda maskelenir (son 4 karakter hariç). POST body yalnızca `instance_name` ve `group_jids` alır; `url` ve `api_key` UI'dan düzenlenemez (yalnızca `.env` veya doğrudan DB).

Hata yönetimi: Evolution API çağrıları başarısız olursa `HTTPException(502)` — sebep (timeout, unauthorized, connection) mesajla döndürülür.

### Web sayfası (`src/web/app.py` + `settings.html` — yeni)

- `GET /settings` route'u: `settings.html` render eder.
- Sayfa akışı:
  1. Sayfa açılır → AJAX ile `GET /api/v1/evolution/settings` (kayıtlı instance + gruplar)
  2. "Instance'ları Getir" butonu → `GET /api/v1/evolution/instances` → dropdown
  3. Instance seçilince → `GET /api/v1/evolution/groups/{instance}` → checkbox listesi
  4. Daha önce kaydedilmiş gruplar otomatik işaretli
  5. "Kaydet" → `POST /api/v1/evolution/settings` → başarı mesajı
- Mevcut tüm template'lerin nav'ına "Ayarlar" linki eklenir.

## Testler

- `tests/test_settings.py` — `SettingsService` CRUD, get/set, fallback davranışı (DB mock'lu).
- `tests/test_evolution_api.py` — `fetch_instances` / `fetch_groups` (httpx mock'lu); hata durumları (401, timeout).

## Kapsam Dışı

- Evolution dışındaki `.env` ayarlarının UI'dan düzenlenmesi.
- Instance silme/oluşturma; yalnızca listeleme + seçim.
- Çoklu instance desteği (tek instance kalır).

## Başarı Kriterleri

1. `/settings` sayfası instance'ları listeler, seçim yapılabilir.
2. Grup seçimi çoklu işaretlenebilir ve kaydedilir.
3. Kayıtlı ayarlar restart olmadan anında webhook filtresinde geçerli olur.
4. Mevcut testler kırılmaz; yeni testler eklenir.
