# Fiyat Dışı WhatsApp Mesajlarında Sessiz Kalma Tasarımı

**Tarih:** 2026-08-03

## Amaç

WhatsApp grubuna gönderilen fiyat dışı mesajlar ön filtre tarafından `ignored` olarak işaretlendiğinde kullanıcıya “⛔ Eklenemedi” yanıtı gönderilmemeli.

## Mevcut Sorun

`src.ingestion.prefilter.prefilter_and_update()` fiyat dışı mesajları doğru biçimde `ignored` yapıyor. Ancak webhook arka plan akışı bu sonucu diğer pipeline sonuçları gibi `src.pipeline._send_outcome_reply()` fonksiyonuna iletiyor. `src.pipeline._format_outcome_message()` ise `ignored` için varsayılan “⛔ Eklenemedi” metnini üretiyor.

## Tasarım

Bildirim kararı merkezi olarak `src.pipeline._send_outcome_reply()` içinde verilecek. `ProcessOutcome.status == "ignored"` olduğunda fonksiyon Evolution API çağrısı yapmadan dönecek.

Sonuç davranışları:

- `ignored`: WhatsApp yanıtı gönderilmez.
- `inserted`: “✅ Eklendi” yanıtı korunur.
- `review`: “🟡 Onay gerekiyor” yanıtı korunur.
- `failed`: “⛔ Eklenemedi” yanıtı korunur.

Staging kaydı ve ön filtre davranışı değişmeyecek. Fiyat dışı mesajlar gözlemlenebilirlik için DB'de `ignored` kalmaya ve loglanmaya devam edecek.

## Değişiklik Kapsamı

- `src/pipeline.py`: `_send_outcome_reply()` içine `ignored` bildirim kapısı eklenir.
- `tests/test_pipeline.py`: `ignored` outcome için Evolution API gönderiminin yapılmadığını doğrulayan regresyon testi eklenir.
- Gerekirse `tests/test_evolution.py`: webhook arka plan akışında `ignored` sonucun reply üretmediği uçtan uca birim testi eklenir.

## Hata Yönetimi

Gerçek fiyat mesajlarında oluşan teknik hatalar `failed` olarak kalır ve mevcut “⛔ Eklenemedi” bildirimi gönderilir. Böylece yalnız ön filtrenin fiyat dışı kabul ettiği mesajlar sessiz bırakılır.

## Kabul Kriterleri

1. “Günaydın”, “Tamamdır” ve benzeri fiyat dışı mesajlar `ignored` olur.
2. `ignored` sonuç için `_send_whatsapp_reply()` çağrılmaz.
3. `inserted`, `review` ve `failed` bildirimleri değişmeden çalışır.
4. İlgili birim testleri ve mevcut pipeline/Evolution testleri geçer.
