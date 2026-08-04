# WhatsApp Gönderen Instance Kaydı

**Tarih:** 2026-08-04  
**Durum:** Onaylandı

## Amaç

WhatsApp grubuna fiyat mesajı yazan kişinin kimliği, `ERP.fiyat_alma` kaydında insan okunur biçimde görünsün.

## Doğrulanmış Mevcut Durum

- Evolution webhook grup mesajının gönderen JID bilgisini `data.key.participant` alanında alır.
- `ERP.wp_mesaj_hesaplar` alanları: `number`, `instance_id`, `name`, `isim`.
- `ERP.fiyat_alma` alanları: `sender_name`, `instance_id`.
- Mevcut kod telefon numarasıyla `isim` değerini bulup `sender_name` alanına taşır; fakat `instance_id` alanına webhook'u alan merkezi Evolution instance değeri yazılır. Bu değer mesajı yazan kişiyi temsil etmez.

## Karar

Telefon JID'si Evolution sürümüne göre `data.key.participant`,
`data.key.participantAlt` veya kök `sender` alanından alınır. Bu numara
`ERP.wp_mesaj_hesaplar.number` ile eşleştirilir. Eşleşen satırın insan okunur
`isim` değeri hem `ERP.fiyat_alma.sender_name` hem `ERP.fiyat_alma.instance_id`
alanına yazılır.

Webhook'tan gelen `payload.instance` yalnız merkezi dinleyici instance'ıdır; gönderen kimliği olarak `ERP.fiyat_alma`ya yazılmaz.

## Akış

```text
Evolution webhook
  → data.key.participant
  → telefon numarası
  → ERP.wp_mesaj_hesaplar.number
  → isim
  → staging_messages.sender_name + staging_messages.instance_id
  → ERP.fiyat_alma.sender_name + ERP.fiyat_alma.instance_id
```

## Hata ve Geriye Uyumluluk

- `participant` yoksa veya numara eşleşmezse iki alan da `NULL` kalır; fiyat kaydı başarısız olmaz.
- DB sorgusu başarısızsa warning loglanır; pipeline çalışmaya devam eder.
- Elle/API ile eklenen, webhook kaynağı olmayan mesajlarda alanlar mevcut davranışla boş kalır.

## Değişiklikler

- `src/ingestion/evolution.py`: lookup yardımcı fonksiyonu `isim` yanında gönderen instance değerini de döndürür; staging insert bu değeri kaydeder. `payload.instance` gönderen alanına aktarılmaz.
- `src/erp/writer.py`: staging'den gelen insan okunur gönderici değerini iki ERP alanına parametreli INSERT ile yazar.
- `tests/test_evolution.py`: numara eşleşmesi, eşleşmeme ve merkezi instance değerinin kullanılmaması.
- `tests/test_writer.py`: staging değeri iki ERP kolonuna yazılır.

## Kabul Kriterleri

- `participant=905...@s.whatsapp.net` ve eşleşen `number=905...` için `ERP.fiyat_alma.sender_name` ile `instance_id` eşleşen `isim` olur.
- Webhook `payload.instance` değeri bu iki ERP alanına yazılmaz.
- Eşleşme yoksa fiyat kaydı oluşturulur; gönderen alanları boş kalır.
- Testler gerçek MySQL veya Evolution API çağrısı yapmaz.
