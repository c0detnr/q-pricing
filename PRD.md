# PRD: WhatsApp Hammadde Fiyat Mesajlarının LLM ile ERP'ye Otomatik Aktarımı

**Versiyon:** 0.1 (taslak — AI agent'a devretmeden önce "Açık Sorular" bölümündeki kararların netleştirilmesi önerilir)
**Hazırlanma amacı:** Bu doküman bir kodlama ajanına (Claude Code vb.) verilerek projenin uçtan uca inşa edilmesi için referans niteliğindedir.

---

## 1. Özet

Şirket içi WhatsApp grubunda, personel hammadde alım/fiyat tekliflerini standart bir şablonla (Tedarikçi, Ürün, Fiyat, Ambalaj vb.) metin olarak paylaşıyor. Bu bilgiler şu an elle okunup ERP'ye giriliyor. Bu proje; mesajları otomatik yakalayıp bir LLM (OpenRouter API üzerinden) ile yapısal veriye çevirmeyi, bu veride geçen tedarikçi/ürün/ambalaj isimlerini MySQL'deki mevcut kayıtlarla (yazım farklılıkları olsa bile) eşleştirmeyi ve doğrulanmış veriyi ERP veritabanına otomatik yazmayı hedefler.

## 2. Mevcut Süreç (As-Is)

1. Personel/tedarikçi WhatsApp grubuna şablona uygun bir metin gönderiyor.
2. Bir çalışan bu metni okuyor, yorumluyor.
3. Çalışan ERP arayüzüne elle giriyor (tedarikçi seçimi, ürün seçimi, fiyat, ambalaj vb. dropdown/arama kutularından seçilerek).
4. Elle girişte yazım hatası, yanlış eşleştirme, unutma riski var.

## 3. Hedeflenen Süreç (To-Be)

1. Mesaj sisteme bir şekilde ulaşır (bkz. Modül 1).
2. Basit bir ön filtre mesajın "fiyat/alım" formatında olup olmadığını ayıklar.
3. LLM mesajı yapısal JSON'a çevirir (alan bazlı çıkarım).
4. Eşleştirme modülü; tedarikçi, ürün (hammadde) ve ambalaj metinlerini MySQL'deki `id`'lere bağlar (fuzzy + LLM destekli).
5. Güven skoru yüksekse otomatik, düşükse "onay kuyruğuna" düşer.
6. Onaylanan/otomatik kabul edilen kayıt ERP tablosuna yazılır.
7. Her adım loglanır (denetim/izlenebilirlik için).

## 4. Kapsam

### Kapsam İçi (v1)
- Şablona uygun tekli ürün içeren mesajların ayrıştırılması.
- Tedarikçi, ürün (hammadde), ambalaj alanlarının veritabanı eşleştirmesi.
- Fiyat, para birimi, teslim yeri, ödeme şekli, geçerlilik günü, müşteri adı, menşei, alındı/alınmadı durumu alanlarının çıkarımı.
- Belirsiz/düşük güvenli eşleşmeler için insan onay adımı.
- Loglama ve tekrar-işlemeyi (duplicate) önleme.

### Kapsam Dışı (v1 — sonraki fazlara bırakılabilir)
- Tek mesajda birden fazla ürün/teklif olan karmaşık mesajlar (v1'de tek ürün varsayımıyla başlanır, edge case olarak loglanır).
- Alıcı firma / Müşteri adı / Teslim yeri alanlarının otomatik DB eşleştirmesi (v1'de bu alanlar serbest metin olarak saklanır).
- Görsel/PDF/ses mesajlarının işlenmesi.
- Fiyat trend analizi, raporlama dashboard'u (ayrı proje olabilir).

## 5. Sistem Mimarisi (Pipeline)

```
[WhatsApp Grubu]
      │
      ▼
[1. Mesaj Alım Katmanı] ──(ham metin + meta)──▶ [staging_messages tablosu]
      │
      ▼
[2. Ön Filtre / Sınıflandırma]  (bu bir "fiyat mesajı" mı? — ucuz, hızlı kontrol)
      │  hayır → discard/log
      ▼ evet
[3. LLM Extraction (OpenRouter)] ──▶ ham JSON (Pydantic ile doğrulanır)
      │
      ▼
[4. Entity Matching] ──▶ tedarikçi_id, hammadde_id, ambalaj_id + confidence skorları
      │
      ├─ yüksek güven ──▶ [6. ERP'ye Yaz] ──▶ log: auto-inserted
      │
      └─ düşük güven / yeni kayıt ──▶ [5. Onay Kuyruğu (Review UI)] ──▶ insan kararı ──▶ [6. ERP'ye Yaz]
```

## 6. Modül 1: WhatsApp Mesaj Alımı — **Karar Gerektiren En Kritik Nokta**

WhatsApp'tan mesajları programatik okumanın üç gerçekçi yolu var; her birinin ciddi trade-off'ları var, bu yüzden agent'a iletmeden önce sizin seçim yapmanız gerekiyor:

| Seçenek | Nasıl çalışır | Artı | Eksi |
|---|---|---|---|
| **A) WhatsApp Business Platform (Cloud API, resmi)** | Meta'nın resmi API'si, webhook ile mesaj alır | Resmi, stabil, ToS uyumlu | Grup mesajlarını okumak için tasarlanmamış; asıl olarak 1:1/business hattı senaryosu içindir. Mevcut grubunuzu buraya taşımak gerekebilir |
| **B) Resmi olmayan kütüphane (örn. Baileys/whatsapp-web.js, whatsmeow)** | Bir "gölge" WhatsApp Web oturumu açıp grubu dinler | Mevcut grubu değiştirmeden entegre olur, hızlı kurulur | WhatsApp ToS'una aykırı, hesap banlanma riski, kararlılık sorunları (oturum düşmesi) |
| **C) Personelin mesajı basit bir iç araca yapıştırması** (Telegram bot, mini web formu, e-posta) | Personel WhatsApp'ı okumaya devam eder, metni tek tıkla iç sisteme kopyalar/forward eder | Sıfır ToS riski, hızlı MVP, tam kontrol | Tam otomasyon değil — hâlâ bir insan adımı var (ama bu adım "kopyala-yapıştır" kadar basit, "elle veri girme" kadar değil) |

**Öneri:** MVP için **Seçenek C** ile başlanması, pipeline'ın (extraction + matching + ERP yazma) doğruluğu kanıtlandıktan sonra **Seçenek B** ile tam otomasyona geçilmesi. Bu, riski erken aşamada LLM/eşleştirme kalitesine odaklamayı sağlar, WhatsApp entegrasyon riskini sona erteler.

> **Bu doküman agent'a verilmeden önce netleştirilmesi gereken karar:** Hangi seçenek ile başlanacak? (Bkz. Bölüm 19)

## 7. Modül 2: Ön Filtre / Sınıflandırma

Her mesajı LLM'e göndermek maliyetli ve gereksizdir (grup içinde sohbet, "tamamdır", "günaydın" gibi mesajlar da olacaktır). Basit, ucuz bir ön filtre önerilir:

- Anahtar kelime kontrolü: mesajda `Tedarikçi firma`, `Ürün`, `Fiyat`, `Ambalaj` gibi en az 3 şablon anahtarı geçiyor mu?
- Bu kontrolü geçen mesajlar LLM'e gönderilir; geçmeyenler `staging_messages` tablosunda `mesaj_tipi = 'ignored'` olarak işaretlenir (silinmez — ileride şablon dışı mesajları da yakalamak istenebilir).

## 8. Modül 3: LLM ile Veri Çıkarımı (OpenRouter)

### 8.1 Tasarım İlkeleri
- LLM'den **sadece JSON** dönmesi istenmeli (structured output / JSON mode destekleyen bir model tercih edin).
- Şablon dışı/eksik alanlar `null` olarak dönmeli — LLM'in veri "uydurmaması" (hallucinate etmemesi) prompt'ta açıkça yasaklanmalı.
- Orijinal mesaj metni her zaman ham haliyle `staging_messages` tablosunda saklanmalı (denetim + hata ayıklama için).

### 8.2 Kritik Alan Ayrıştırma Mantığı (şablonun kendine özgü yapısı)

Şablon "checkbox" mantığıyla çalışıyor — bazı alanlar aslında bir seçim setinin hangi seçeneğin işaretli (`x`) olduğunu gösteriyor. Bunu prompt'ta **açıkça** belirtmek gerekir, yoksa LLM yanlış yorumlayabilir:

- **Alındı / Alınmadı:** İkisinden hangisinin karşısında `x` varsa durum odur. Örnek #1'de `Alınmadı: x` → bu bir **satın alma değil, sadece fiyat teklifi**. Bu ayrım ERP'de hangi tabloya/hangi statüyle yazılacağını belirleyeceği için kritik.
- **Usd kg / Euro kg / TL kg:** Hangisinin karşısında `x` varsa, `Fiyat` alanındaki değer o para biriminde demektir. (Üç örnekte de `Usd kg: x` işaretli → fiyatlar USD/kg.)
- **Ondalık ayracı:** Mesajlarda virgül kullanılıyor (`1,88`) — parse ederken `float` dönüşümünde bunu dikkate alın (nokta/virgül normalize edilmeli).
- **Müşteri adı** gibi alanlar bazen serbest metin içerebilir (örn. *"Mustafa Konya için alındı."*) — LLM bu alanı olduğu gibi (temizlemeden) döndürmeli, DB eşleştirmesi bu alan için v1'de yapılmayacak.

### 8.3 Önerilen JSON Şeması (Pydantic)

```python
from pydantic import BaseModel
from typing import Optional
from enum import Enum

class ParaBirimi(str, Enum):
    USD = "USD"
    EUR = "EUR"
    TRY = "TRY"

class DurumTipi(str, Enum):
    ALINDI = "alindi"           # satın alma gerçekleşti
    ALINMADI = "alinmadi"       # sadece fiyat teklifi
    BELIRSIZ = "belirsiz"       # her iki alan da boş/işaretsiz -> insan onayına düşer

class HammaddeMesaji(BaseModel):
    durum: DurumTipi
    tedarikci_firma_raw: Optional[str]
    alici_firma_raw: Optional[str]
    urun_raw: Optional[str]
    marka: Optional[str]
    mensei: Optional[str]           # "Yerli" / "İthal" vb.
    fiyat: Optional[float]
    para_birimi: Optional[ParaBirimi]
    birim: str = "kg"
    kdv_haric: bool = True
    ambalaj_raw: Optional[str]
    ambalaj_kg: Optional[float]
    teslim_yeri: Optional[str]
    odeme_sekli: Optional[str]
    fiyat_gecerlilik_gun: Optional[int]
    musteri_adi_raw: Optional[str]
    belirsiz_alanlar: list[str] = []   # LLM'in emin olamadığı alanların listesi
```

### 8.4 Örnek Prompt İskeleti

```
Sen bir kimyasal hammadde tedarik mesajı ayrıştırıcısısın.
Aşağıdaki WhatsApp mesajını, verilen JSON şemasına göre ayrıştır.

KURALLAR:
- Şablon "checkbox" alanları içerir: "Alındı:" ve "Alınmadı:" alanlarından
  hangisinin karşısında "x" varsa durum odur. İkisi de boşsa durum "belirsiz".
- "Usd kg", "Euro kg", "TL kg" alanlarından hangisinde "x" varsa,
  "Fiyat" alanı o para birimindedir.
- Emin olmadığın veya şablonda olmayan alanları null bırak, ASLA veri uydurma.
- Ondalık sayılarda virgülü nokta olarak yorumla (1,88 -> 1.88).
- Sadece geçerli JSON döndür, başka hiçbir açıklama ekleme.

MESAJ:
"""
{mesaj_metni}
"""
```

### 8.5 Model / Maliyet Notu
- Bu görev (şablondan yapısal veri çıkarımı) yüksek akıl yürütme gerektirmez; OpenRouter üzerinden orta seviye, JSON-mode destekleyen ucuz bir model yeterli olur. Doğruluk/maliyet dengesini kurmak için birkaç model ile küçük bir test seti (20-30 örnek mesaj + beklenen JSON) üzerinden karşılaştırma yapılması önerilir.
- Belirsiz/karmaşık mesajlar (birden fazla ürün, şablon dışı format) için daha güçlü bir modele otomatik "fallback" yapılabilir.

## 9. Modül 4: Varlık Eşleştirme (Entity Matching)

Bu, projenin en riskli ve en kritik parçası. Saf string eşitliği (`WHERE name = 'zaux'`) yetersiz kalacaktır çünkü:
- Yazım farkları: `zaux` vs `ZA-UX` vs `Za Ux`
- Türkçe karakter farkları: `İ/I`, `ı/i`, `ş/s`, `ç/c`, `ğ/g`, `ü/u`, `ö/o`
- Kısaltmalar, boşluk/tire farkları

### 9.1 Önerilen Hibrit Yaklaşım

**Adım 1 — Normalizasyon:** Hem gelen metni hem de DB'deki isimleri aynı fonksiyonla normalize edin (küçük harfe çevir, Türkçe karakterleri sadeleştir, boşluk/tire/nokta gibi ayraçları kaldır).

**Adım 2 — Aday listesi (Python tarafında fuzzy):** İlgili tablonun (tedarikçi/hammadde/ambalaj) tüm `id, name` çiftlerini uygulama önbelleğine çekin (bu tablolar tipik olarak birkaç yüz–birkaç bin satır olur, bu ölçekte MySQL'de karmaşık fuzzy sorgusu yazmaya gerek yok). `rapidfuzz.process.extract()` ile gelen metne en yakın 3-5 adayı ve skorlarını bulun.

**Adım 3 — LLM ile final karar (opsiyonel ama önerilir):** Sadece string benzerliği (örn. Levenshtein) bazen yanıltıcı olabilir (`"za-ux"` ile `"zeus"` yakın skor çıkabilir ama anlamca alakasız olabilir). Bu yüzden en iyi 3-5 adayı LLM'e "bu adaylardan hangisi '{gelen_metin}' ile aynı firma/ürün/ambalajı ifade ediyor, yoksa hiçbiri mi?" şeklinde sorup son kararı ona verdirmek, saf string skoruna göre çok daha güvenilir sonuç verir. Bu adım küçük/ucuz bir LLM çağrısıdır (5 aday + 1 sorgu = az token).

**Adım 4 — Güven skoru & eşik stratejisi:**

| Durum | Aksiyon |
|---|---|
| Tek net eşleşme, yüksek skor (örn. rapidfuzz ≥ 90 VE LLM onayı) | Otomatik eşleştir, direkt ERP'ye yaz |
| Birden fazla yakın aday, skor orta seviyede | Onay kuyruğuna düşür (en olası adayı öneri olarak göster) |
| Hiçbir aday eşleşmiyor (skor düşük) | "Yeni kayıt mı?" sorusuyla onay kuyruğuna düşür |

### 9.2 Kendi Kendine Öğrenen Sistem: Alias Tablosu

Bir insan bir kez `"zaux"` metninin aslında `id=42` (`ZA-UX Kimya`) olduğunu onayladığında, bu eşleşmeyi bir **alias/synonym tablosunda** saklayın:

```sql
CREATE TABLE entity_aliases (
  id INT AUTO_INCREMENT PRIMARY KEY,
  entity_type ENUM('tedarikci','hammadde','ambalaj') NOT NULL,
  alias_text_normalized VARCHAR(255) NOT NULL,
  entity_id INT NOT NULL,
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uq_alias (entity_type, alias_text_normalized)
);
```

Bir sonraki sefer `"zaux"` geçtiğinde, önce bu tabloda **tam eşleşme** aranır — bulunursa fuzzy/LLM adımına hiç gerek kalmaz, anında ve %100 güvenle eşleşir. Sistem zamanla hem hızlanır hem doğruluğu artar.

## 10. Modül 5: İnsan Onay Arayüzü (Review UI)

MVP için basit bir dahili web sayfası (FastAPI + HTML tablo yeterli, karmaşık bir frontend gerekmez):
- Onay kuyruğundaki mesajları, LLM'in çıkardığı alanları ve önerilen eşleşmeleri (varsa alternatifleriyle) listeler.
- Kullanıcı: (a) öneriyi onaylar, (b) alternatif bir kayıt seçer, (c) "yeni kayıt oluştur" der, (d) mesajı reddeder (hatalı/alakasız).
- Onay verildiğinde otomatik olarak `entity_aliases` tablosuna da yazılır (öğrenme döngüsü).

İleri fazda bu onay WhatsApp bot üzerinden (mesaja emoji/reply ile onay) da yapılabilir, ama MVP'de basit web paneli yeterlidir.

## 11. Modül 6: ERP'ye Yazma

- Eşleştirme tamamlanan (otomatik veya onaylı) her kayıt, ilgili ERP tablosuna tek bir transaction içinde yazılır.
- **Idempotency:** Aynı WhatsApp mesajı tekrar işlenirse (örn. sistem yeniden başlarsa) mükerrer kayıt oluşmaması için mesajın kaynak ID'si (WhatsApp message ID + zaman damgası, veya mesaj metninin hash'i) `staging_messages` tablosunda `UNIQUE` olmalı.
- Yazma işlemi başarısız olursa (örn. eksik zorunlu alan), kayıt "failed" statüsüyle loglanır, insan onay kuyruğuna düşer — sessizce kaybolmaz.

## 12. Veritabanı Şeması Gereksinimleri

### Mevcut (sizde muhtemelen zaten var — agent'a paylaşılmalı)
- Tedarikçi tablosu (id, ad, ...)
- Hammadde/Ürün tablosu (id, ad, ...)
- Ambalaj tablosu (id, ad/tip, ...)
- Fiyat/alım kayıt tablosu (ERP'nin asıl hedef tablosu)

### Yeni Eklenmesi Gerekenler
```sql
-- Ham mesajların ve işlem durumunun tutulduğu tablo
CREATE TABLE staging_messages (
  id INT AUTO_INCREMENT PRIMARY KEY,
  source_message_id VARCHAR(255) UNIQUE,   -- whatsapp msg id veya hash
  raw_text TEXT NOT NULL,
  received_at DATETIME,
  status ENUM('ignored','pending','extracted','matched','review','inserted','failed') DEFAULT 'pending',
  llm_extraction_json JSON,
  match_result_json JSON,
  erp_record_id INT NULL,               -- başarıyla yazılan ERP kaydına referans
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- Öğrenen eşanlamlı isim tablosu (Bölüm 9.2)
-- entity_aliases (yukarıda tanımlandı)

-- Düşük güvenli / yeni kayıt gerektiren durumlar için onay kuyruğu
CREATE TABLE match_review_queue (
  id INT AUTO_INCREMENT PRIMARY KEY,
  staging_message_id INT NOT NULL,
  field_type ENUM('tedarikci','hammadde','ambalaj') NOT NULL,
  extracted_text VARCHAR(255),
  candidate_matches_json JSON,   -- öneri adayları + skorları
  resolved_entity_id INT NULL,
  resolved_by VARCHAR(100) NULL,
  resolved_at DATETIME NULL,
  FOREIGN KEY (staging_message_id) REFERENCES staging_messages(id)
);
```

## 13. Hata Yönetimi ve Edge Case'ler

| Durum | Öneri |
|---|---|
| Mesajda birden fazla ürün/teklif var | v1'de "desteklenmiyor" olarak işaretle, review kuyruğuna düşür; v2'de LLM'e "birden fazla teklif varsa liste olarak döndür" dedirtilebilir |
| Zorunlu alan eksik (örn. Fiyat yok) | `status='review'`, insan tamamlar |
| Hem "Alındı" hem "Alınmadı" boş | `durum='belirsiz'`, review kuyruğuna düşür |
| Para birimi işaretlenmemiş | Review kuyruğuna düşür — fiyatı yanlış birimle yazmak ciddi hataya yol açar |
| Aynı mesaj iki kez gelirse (ör. biri mesajı düzenlerse) | `source_message_id` unique constraint + "düzenleme" mesajlarını ayrı ele alma stratejisi |
| Şablon dışı serbest metin mesaj (sohbet) | Ön filtrede elenir, `status='ignored'` |
| LLM geçersiz JSON dönerse | Retry (1 kez), sonra `status='failed'`, review kuyruğuna düşür |

## 14. Güvenlik, Gizlilik ve Audit

- OpenRouter API key ortam değişkeninde (`.env`), koda gömülmemeli.
- Ham mesajlar ticari fiyat bilgisi içerdiğinden DB erişimi yetkilendirilmiş kullanıcılarla sınırlı olmalı.
- Her ERP yazma işlemi, kaynağı (otomatik mi, hangi kullanıcı onayladı) ile birlikte loglanmalı — ileride "bu fiyatı kim/ne zaman girdi" sorusuna cevap verebilmek için.

## 15. Teknoloji Yığını Önerisi

- **Dil:** Python 3.11+
- **LLM erişimi:** OpenRouter API (httpx/requests ile doğrudan, veya `openai` SDK'sının OpenRouter uyumlu base_url ile kullanımı)
- **Veri doğrulama:** Pydantic v2
- **Fuzzy matching:** `rapidfuzz`
- **DB:** `mysql-connector-python` veya `SQLAlchemy`
- **Review UI:** FastAPI + basit Jinja2 şablonu (veya mevcut ERP'nin admin paneline entegre bir sayfa)
- **Zamanlama/worker:** Basit polling cron job (MVP), ileride mesaj kuyruğu (Redis/RQ) ile event-driven yapıya geçiş

## 16. Fazlandırma / Yol Haritası

- **Faz 0 — Keşif:** ERP DB şemasının agent'a sağlanması, WhatsApp alım yönteminin seçilmesi (Bölüm 6), test mesaj seti toplanması (gerçek geçmiş mesajlardan 30-50 örnek).
- **Faz 1 — MVP:** Seçenek C (manuel yapıştırma) ile mesaj alımı + LLM extraction + fuzzy/LLM matching + review UI + ERP'ye yazma. Otomatik-kabul kapalı, her kayıt önce insan onayından geçer (güven inşa etmek için).
- **Faz 2 — Yarı otomasyon:** Yüksek güvenli eşleşmeler otomatik kabul edilmeye başlar, sadece belirsizler review kuyruğuna düşer.
- **Faz 3 — Tam otomasyon:** WhatsApp entegrasyonu (Seçenek B) devreye alınır, uçtan uca otomatik akış kurulur.
- **Faz 4 — İyileştirme:** Alias tablosu zamanla büyüdükçe, hatalı eşleşme oranları izlenir, prompt/eşik ayarları buna göre güncellenir.

## 17. Başarı Kriterleri

- Extraction doğruluğu: test setinde alan bazlı doğruluk ≥ %95 (kritik alanlar: fiyat, para birimi, durum)
- Eşleştirme doğruluğu: otomatik kabul edilen eşleşmelerde hata oranı ≈ %0 (yanlış tedarikçi/ürüne fiyat yazmak ciddi iş riski)
- Review kuyruğu ortalama işlem süresi: personel için mevcut elle giriş süresinden kısa olmalı
- Zamanla review kuyruğuna düşen mesaj oranının azalması (alias tablosu öğrendikçe)

## 18. Açık Sorular — Agent'a Başlamadan Önce Netleştirilmeli

1. **WhatsApp alım yöntemi:** Seçenek A/B/C'den hangisi ile başlanacak? (Bölüm 6)
2. **ERP veritabanı erişimi:** Agent'ın mevcut MySQL şemasına (tablo/kolon isimleri, tedarikçi/hammadde/ambalaj tabloları) erişimi/örneği sağlanacak mı?
3. **Hedef ERP tablosu:** Fiyat/alım kaydının yazılacağı tablo hangisi, hangi kolonları var?
4. **OpenRouter bütçesi/model tercihi:** Günlük/aylık beklenen mesaj hacmi nedir (model seçimi ve maliyet tahmini için)?
5. **Onay yetkisi:** Review kuyruğunu kim/kimler onaylayacak — mevcut personel mi, yeni bir rol mü?
6. **"Alındı/Alınmadı" ayrımı ERP'de nasıl karşılanıyor:** Sadece fiyat teklifleri de mi kaydediliyor, yoksa yalnızca gerçekleşen alımlar mı ERP'ye giriyor?
7. **Alıcı firma / Müşteri adı alanları:** Bunların da ileride DB eşleştirmesi istenecek mi, yoksa serbest metin olarak kalması yeterli mi?

## 19. Ek: Sonraki Somut Adım

Agent'a bu doküman ile birlikte şunlar verildiğinde geliştirmeye doğrudan başlanabilir:
- 15-20 adet gerçek (veya gerçeğe yakın) örnek WhatsApp mesajı
- Mevcut MySQL şemasının tedarikçi/hammadde/ambalaj/fiyat tablolarının `CREATE TABLE` çıktıları
- Bölüm 18'deki soruların cevapları
