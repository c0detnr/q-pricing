# WhatsApp -> ERP Hammadde Fiyat Otomasyonu

WhatsApp grubundaki hammadde fiyat/alım mesajlarını OpenRouter LLM ile
yapısal veriye çevirip, tedarikçi/ürün/ambalaj alanlarını MySQL ERP
veritabanındaki kayıtlarla eşleştirerek otomatik yazan otomasyon.

- Gereksinimler ve mimari: `whatsapp-erp-entegrasyon-prd.md`
- AI agent için ortam/konvansiyon notları: `AGENTS.md`

## Kurulum
```powershell
uv sync
copy .env.example .env   # sonra gerçek değerleri gir
```

## Web Arayüzü Fastapi çalıştırma
```uv run uvicorn src.web.app:app --host 0.0.0.0 --port 8000 --reload```


## Çalıştırma
```powershell
uv run python -m src.main
```

## Test
```powershell
uv run pytest
```
