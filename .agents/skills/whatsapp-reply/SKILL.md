---
name: whatsapp-reply
description: Q-Pricing içinde Evolution API ile kaynak WhatsApp mesajına gerçek quoted reply gönderir. Kullanıcı WhatsApp bildirimi, staging kaydına cevap, review onayı bildirimi veya insert sonrası bildirim istediğinde kullan.
---

# WhatsApp Reply

Q-Pricing mesajlarına Evolution API v2 üzerinden reply gönder.

## Ön koşullar

- `EVOLUTION_ENABLED=true`
- `EVOLUTION_URL`, `EVOLUTION_API_KEY`, `EVOLUTION_INSTANCE_NAME` dolu
- `migrations/0003_add_staging_source_remote_jid.sql` uygulanmış
- Staging kaydı Evolution webhook üzerinden gelmiş olmalı; `source_remote_jid`, gerçek `source_message_id` ve `raw_text` bulunmalı

Secret değerlerini gösterme, loglama veya komuta ekleme. Ayarlar `.env` üzerinden yüklenir.

## Agent kullanımı

Staging ID biliniyorsa şu komutu çalıştır:

```sh
uv run python -m src.ingestion.whatsapp_reply <staging_id> "<reply metni>"
```

Örnek:

```sh
uv run python -m src.ingestion.whatsapp_reply 123 "✅ Onaylandı ve eklendi id:#123"
```

Çıkış kodu `0`: reply gönderildi. Çıkış kodu `1`: kaynak bulunamadı, Evolution kapalı veya HTTP çağrısı başarısız.

## Kod içinden kullanım

```python
from src.ingestion.evolution import reply_to_staging_message

sent = reply_to_staging_message(staging_id, "✅ İşlem tamamlandı")
```

Ham Evolution çağrısı gerekirse `_send_whatsapp_reply` kullanma; önce staging tabanlı public helper'ı tercih et. Bu helper DB'den doğru JID, gerçek WhatsApp mesaj ID'si ve orijinal metni alır.

## Zorunlu reply biçimi

Evolution API v2 payload'ı şu mantıkta kalmalı:

```json
{
  "number": "<source_remote_jid>",
  "text": "<bildirim>",
  "quoted": {
    "key": {"id": "<gerçek source_message_id>"},
    "message": {"conversation": "<raw_text>"}
  }
}
```

Sentetik `remoteJid:timestamp` değerini quote ID olarak kullanma. Gerçek WhatsApp ID veya orijinal metin yoksa `quoted` ekleme.

## Otomatik bildirim noktaları

- Webhook pipeline sonucu `inserted`: `_run_pipeline` → `_send_outcome_reply`
- Web review onayı sonrası ERP insert: `src.web.app.resolve_review`
- API review onayı sonrası ERP insert: `src.web.api.resolve_review_api`

Bildirim yalnız ERP yazımı başarılı olduktan ve staging durumu `inserted` yapıldıktan sonra gönderilmeli. Reply hatası ERP işlemini geri almamalı; helper `False` döndürür ve hata loglanır.

## Değişiklik yaparken

- `tests/test_evolution.py` içinde payload ve staging helper testlerini güncelle.
- Review akışı değişirse `tests/test_review_persistence.py` testini güncelle.
- Dış HTTP ve DB çağrılarını mock'la.
- Doğrulama: `uv run pytest tests/test_evolution.py tests/test_review_persistence.py`
