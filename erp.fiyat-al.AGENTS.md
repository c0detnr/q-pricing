# Fiyat Giriş Modülü — SQL Referans

Tedarikçiden alınan hammadde fiyatlarının girildiği modül. İki view, üç endpoint, bir ana tablo + 5 yan tablo.

## İlgili Dosyalar

- View: `e2/application/views/fiyat-al.php` (giriş/düzenle formu)
- View: `e2/application/views/alinan-fiyatlar.php` (liste)
- Controller: `e2/application/controllers/Index.php` → `fiyat_al()` (L3446), `alinan_fiyatlar()` (L5134), `getGunlukFiyat()` (L8538), `getTedarikci()` (L3166), `getCari()` (L3252), `getUrun()` (L3295)
- Controller: `e2/application/controllers/Api.php` → `fiyat_ekle()` (L3125), `topluFidDuzenle()` (L17874), `irsaliyeChecker()` (L8350), `getFiyatAlInfo()` (L12338), `getKurByDate()` (L5657), `getKurByDate2()` (L5640)

## Veritabanları

- **ERP** (default) — ana tablolar
- **fiyat_al** — uzak DB, `form` + `fiyat` (al/sat talep eşleme)
- **ERP_Mobile** — mobil uygulama senkron

## Ana Tablo: `ERP.fiyat_alma` (67 kolon)

INSERT'i `Api::fiyat_ekle()` yapar: `$this->db->insert("fiyat_alma", $_POST)` — yani formdaki tüm name/id'li inputlar **direkt POST'a** düşer, ayrı bir alan eşleme yok. Aşağıdaki tablo, hangi inputun hangi kolona gittiğini ve zorunluluk durumunu gösterir.

### Zorunlu Alanlar (form submit'i bloklar)

| Kolon | Form Kaynağı | Notlar |
|---|---|---|
| `tedarikci` | `#selected-tedarikci-id` (hidden) | Tedarikçi arama sonucu seçilen `tid`. submit'te boşsa alert. |
| `hammadde` | `#selected-urun-id` (hidden) | Ürün arama sonucu seçilen `urun_id`. submit'te boşsa alert. |
| `satin_alindi` | `<select name="satin_alindi">` | "0" veya "1". "1" ise irsaliye bloğu açılır. |
| `alinma_tarihi` | `<input name="fiyat_tarihi">` | Date. Default bugün. |
| `para_birimi` | `<select id="birim">` | "usd" \| "euro" \| "tl" |
| `birim` | `<select name="birim">` | "kg" \| "lt" \| "adet" \| "m3" |
| `vade` | `<select id="vade">` | "pesin" veya ay (1-12) |
| `kdv_oran` | `<select name="kdv">` | %0/1/10/20 (default 20) |
| `kdv_status` | `<input name="kdv_status">` (radio) | "dahil" \| "hariç" |
| `mensei` | `<input name="mensei">` | required |
| `otv_status` | `<input name="otv_status">` (radio) | "yok" \| "var". "var" ise `otv_oran` da zorunlu. |
| `otv_oran` | `<input id="otv">` | `otv_status="var"` ise required. JS, `otv_tl / dolar` formülünden otomatik dolar karşılığını hesaplar. |
| `ambalaj_id` | `<select id="ambalaj_id">` | `ambalaj_status="3"` (orjinal) ise gerekli değil. Diğer durumda required. |
| `ambalaj_status` | `<input name="am">` (radio) | "1" dahil \| "0" hariç(dökme) \| "3" orjinal |
| `nakliye_status` | `<input name="nakliye">` (radio) | "0" alıcı(Ş.Ö) \| "1" gönderici(T.Ö) |
| `hangi_firma` | `<select id="hangi_firma">` | firma_isimleri'den. required. |
| `user` | PHP `$_SESSION["user"]` | Session'dan. |

### JS'de Hesaplanan / Hidden Alanlar

Bu alanlar form inputundan değil JS'ten gelir. Submit öncesi `#fiyat` change event'inde hesaplanır:

| Kolon | Hesaplama |
|---|---|
| `fiyat` | `#usd_val` (hidden) — kur dönüşümü + KDV/vade/ÖTV/ambalaj/nakliye düzeltmeli yalın USD/KG |
| `orj_fiyat` | lt + yogunluk<1 ise `fiyat/yogunluk`, yoksa `fiyat` |
| `usd_kur` | `<input id="dolar">` |
| `eur_kur` | `<input id="euro">` |
| `ambalaj_ucret` | Seçili ambalajın `data-birim` attribute'ü (USD/KG) |
| `nakliye_ucret` | İl="bilinmiyor" ise bölge select, değilse ilçe select `data-fiyat` |
| `vade_ucret` | `usd - (usd / (vade/100 + 1))` |
| `kdv_ucret` | `usd / (100+kdv) * kdv` (sadece dahil ise) |
| `otv_ucret` | `$("#otv").val()` (zaten USD) |
| `birim_tl` | USD ise `fiyat*dolar`; TL ise `fiyat/dolar`; EUR ise `fiyat*parite` |
| `ayol` | `#ayol` checkbox |
| `ayirtildi` | `#ayirtildi` checkbox → "true"/"false" string |
| `ttm` | `#ttm` checkbox → "yes"/"no" |
| `amkg` | `<input id="amkg">` (alınan miktar kg) |
| `alinan_miktar` | `#toplam_kg` (`#amb_adet * #min_miktar`) |
| `alinan_adet` | `<input id="amb_adet">` |
| `il` | `<select id="il">` (sehir id veya "bilinmiyor") |
| `ilce` | `<select id="ilce_fiyatlar-list">` |
| `nakliye_id` | Nakliye mode="bolge" ise `#bolge_id` (commented-out HTML ama JS veri gönderiyor) |
| `sevk_id` | Mode="sevk" ise `#sevk_yeri` |
| `amb_kargo` | `<input name="ambkargo">` (radio, hidden div'de) |
| `nakliye_firma` | `<select id="ambar_secimi">` |
| `from_ted_to_mus` / `_id` | `#selected-mus-isim` / `#selected-mus-id` (TTM aktifken) |
| `fiyat_al_id` | URL `?al=` (al/sat talep ID) |
| `tedarikci_isim`, `urun_isim`, `to_mus` | readonly gösterim alanları (cache/redundancy) |

### Düzenleme Moduna Özel (sadece `?edit=fid`)

| Kolon | Form Kaynağı |
|---|---|
| `tslakisi` | `<input id="tslakisi">` (Teslim Alan Kişi) |
| `kase` | `#kase` checkbox |
| `imza` | `#imza` checkbox |
| `ino` | `<input id="ino">` (irsaliye no, minlength 16) |
| `itarih` | `<input id="itarih">` |

### DB Default Alanları (form göndermez)

| Kolon | Default |
|---|---|
| `al_sat_tarih` | NOT NULL ama form set etmez → boş bırakılırsa MySQL strict mode'a takılabilir |
| `kayit_tarihi` | CURRENT_TIMESTAMP |
| `fatura_no` | "" |
| `fatura_tarih` | "2000-01-01" |
| `disfatura` | 0 |
| `depo` | "" |
| `maks_date` | "2000-01-01" |
| `kalan_kg` | 0.00 |
| `iade` | 0 (form'da `#iadex` id'li input yok — JS'te `prop("checked")` ile kontrol ediliyor ama UI'da yok) |
| `kim_icin` | boş (form'da `#kim_icin` id'si referans var ama UI yok) |
| `qr` | NULL (NOT NULL! Dikkat) |

### Trigger / Yan Etkiler (insert sonrası `fiyat_ekle` içinde)

`satin_alindi=1 && ayirtildi="false"` ise:
- `Stok->gir()` → `ERP.stok` tablosuna insert (kaynak `source="irsaliye"`)
- `urun_hareketler` tablosuna `tur="ted"` insert
- `ERP.nakliye` tablosuna `source="tedarikci"` insert
- `ambalajStokSistem()` → `ERP.ambalajlar.stok` decrement

Her durumda:
- `ERP.fiyat_alma_gonderim` → cron ile mail kuyruğu (`gonderildi=0`)
- `ERP_Mobile.urun_fiyatlari` → mobil sync (`insert_batch`)
- `fiyat_al.fiyat.fiyat_al_id` → uzak DB bağlantısı (al/sat eşleme)
- 5 adet file cache temizlenir (`guncelsiz_hammaddeler_*`, `site_bazli_guncelsiz` vb.)
- `ttm="yes"` ise SMS (iletimerkezi.com) gönderir

### Toplu Düzenleme (`api/topluFidDuzenle`)

POST: `{ ids: [fid, ...], h: urun_id, t: tid }` → `fiyat_alma.hammadde` ve/veya `fiyat_alma.tedarikci` UPDATE. Yan etki yok.

### İrsaliye Kontrolü (`api/irsaliyeChecker`)

POST `{irs: "..."}` → `fiyat_alma.ino` ve `stok.fatura->'$.ino'` LIKE. Boş ise "ok", dolu ise count döner. min 16 hane.

### Düzenleme Öncesi (`api/getFiyatAlInfo`)

GET `{al: fiyat_al_id}` → `fiyat_al` uzak DB'den `form + fiyat` join. Edit modunda form alanlarını prefill eder.

---

## Liste Sayfası Sorgusu (`alinan_fiyatlar`)

`Index::alinan_fiyatlar()` (L5134). Tek sorgu, 50/sayfa, `?per_page=0` offset.

```sql
SELECT
    fiyat_alma.*,
    users.isim AS user_isim,
    urunler.isim AS urun_isim,
    ambalajlar.isim AS ambalaj_isim,
    bolgeler.bolge_isim,
    tedarikciler.firma_adi,
    firma_isimleri.firma_isim AS firma_isim,
    JSON_UNQUOTE(stok.fatura->'$.fno') AS fno,
    fiyat_alma.tslakisi,
    fiyat_alma.kase,
    fiyat_alma.imza
FROM fiyat_alma
LEFT JOIN stok ON stok.fid = fiyat_alma.fid
LEFT JOIN firma_isimleri ON fiyat_alma.hangi_firma = firma_isimleri.firma_isim_id
LEFT JOIN bolgeler ON bolgeler.bolge_id = fiyat_alma.nakliye_id
LEFT JOIN tedarikciler ON tedarikciler.tid = fiyat_alma.tedarikci
LEFT JOIN users ON fiyat_alma.user = users.user_id
LEFT JOIN ambalajlar ON fiyat_alma.ambalaj_id = ambalajlar.ambalaj_id
LEFT JOIN urunler ON fiyat_alma.hammadde = urunler.urun_id
WHERE fiyat_alma.tedarikci != 1000114
  AND fiyat_alma.hangi_firma = ?   -- $_GET["firma"] boş değilse
  AND fiyat_alma.satin_alindi LIKE ?
  AND (
       fiyat_alma.fid LIKE ?
    OR fiyat_alma.marka LIKE ?
    OR fiyat_alma.ino LIKE ?
    OR tedarikciler.firma_adi LIKE ?
    OR urunler.isim LIKE ?
  )
  AND DATE(fiyat_alma.alinma_tarihi) BETWEEN ? AND ?
  AND ayirtildi = 'true'           -- $_GET["ayirtildi"]=1 ise
ORDER BY ayol DESC, fiyat_alma.kayit_tarihi DESC
LIMIT 50 OFFSET ?
```

**Sabit filtre**: `tedarikci != 1000114` (muhtemelen "Dahili" veya test tedarikçisi — exclude).

### Filtre Alanları (URL)

| Parametre | Tip | Davranış |
|---|---|---|
| `search` | string | fid/marka/ino/firma/ürün ismi LIKE |
| `start` | date (default "2023-01-01") | alinma_tarihi >= |
| `finish` | date (default bugün) | alinma_tarihi <= |
| `satin_alindi` | "0"\|"1"\|"" | tam eşleşme (LIKE '%...%') |
| `ayirtildi` | "1"\|"" | sadece ayırtılmış olanlar |
| `firma` | firma_isim_id | tam eşleşme |
| `per_page` | int | 50'şer offset |

### Satır Renkleri (CSS class)

- beyaz: `satin_alindi=0`
- yeşil (`bg-emerald-50`): satın alındı
- sarı (`bg-yellow-100`): ayırtıldı
- turuncu (`bg-orange-100`): alındı/yolda (`ayol=1`)

### Bağlam Menüsü (sağ tık)

- **Teklif Ver** → `telefon-kayitlari?search=urun&tfiyat=fiyat*1.oran` (oran prompt)
- **Etiket** → `qr-yazdir/fid?count=N`
- **Mail Raporu** → `index/toplu_teklifler?type=justfiyatalma&search=fid`

### Quick-View (`getGunlukFiyat`)

Satır tıklanınca bottom popup'a detay yüklenir. Detayda:
- Fatura/irsaliye yok uyarısı
- "Sil" butonu (yetki varsa) → `api/delete/fiyat_alma/fid/{fid}` + sebep prompt
- `delete` endpoint'i generic — `sebep` alır, soft-delete mi hard-delete mi controller'a göre değişir

---

## Sık Kullanılan Sub-Query'ler

### Son Yalın Fiyat Çekme (form sınırı için)

JS'te `index/getFiyat/{urun_id}` çağrılır. Son kayıt:
```sql
SELECT fiyat FROM fiyat_alma
WHERE hammadde = ? AND satin_alindi = ?
ORDER BY kayit_tarihi DESC LIMIT 1
```
- `satin_alindi=1` → son alınan fiyat
- `satin_alindi=0` → son teklif fiyatı

### Tedarikçi Şehir/Vade Otomatik

Tedarikçi seçilince:
- `il` → `sehirler.indexOf(ilk(val.il.toLocaleLowerCase())) + 1`
- `vade` → `tedarikciler.vade` (ay, "0.00" ise peşin)
- `sevk` → `data-sevk` attribute

### SMS Onay Penceresi Mantığı

`in_array("60", $this->yetki)` olan kullanıcılar `SMS_ONAY_KODU` zaten prompt'ta görünür. Diğerleri yöneticiye sorar. `newKod()` random 6 haneli kod üretir.

**Onay gerektiren aksiyonlar**:
1. `#ayol` (alındı/yolda) toggle
2. `#duzenle_onay` (toplu düzenleme submit)
3. `edit` modda submit (irsaliye düzenleme)
4. Sınır dışı fiyat (mehdi kontrolü başarısız)

### Fiyat Sınır Hesabı

```js
fa_limit = 1 + (ayar.fa_limit / 100)   // örn 0.15 → 1.15
mMin = mehdi / fa_limit   // alt sınır USD
mMax = mehdi * fa_limit   // üst sınır USD
bf = $("#usd_val").val()  // girilen yalın USD/KG
if (bf < mMin || bf > mMax) → SMS onay gerekli
```

`mehdi=0` ise `isBoughtedBefore=true` → "0 USD" gösterir, SMS onay penceresinde "Son Yalın: 0 USD" yazılır.

---

## Dikkat Edilecek Edge-Case'ler

1. `qr` kolonu NOT NULL ama default yok → insert'te set etmiyor, default NULL — MySQL strict mode'da hata verebilir.
2. `al_sat_tarih` NOT NULL ama form göndermiyor — insert'te yok, boş string gelirse strict mode hatası.
3. `stoklu_urun=0` (al/sat) + `satin_alindi=1` → müşteri seçimi (`#selected-mus-id`) zorunlu, yoksa submit bloklanır.
4. `satin_alindi=1` + `amkg != toplam_kg` → submit bloklanır (ambalaj adedi × min ambalaj = toplam kg eşleşmeli).
5. `ayol=1` ise irsaliye no/tarih zorunlu değil; değilse hepsi zorunlu.
6. İrsaliye no min 16 hane, `irsaliyeChecker` ile mükerrer kontrolü.
7. `nakliye_status=0` (alıcı ödemeli) ise `toplam = usd - ambalaj - kdv - vade + otv + nakliye`; `=1` ise `usd - ambalaj - nakliye - kdv - vade + otv`. Fark: nakliye eklendi mi çıkarıldı mı.
8. `lt` birim + `yogunluk < 1` → `orj_fiyat = fiyat / yogunluk`, `birim_ucret = fiyat / yogunluk`. Yoksa direkt fiyat.
9. Edit modda `?al=` (al/sat geri yükleme) ile gelirse, JS sonradan form alanlarını prefill eder — `Api::getFiyatAlInfo()` `fiyat_al` uzak DB'den çeker.
10. Liste sayfasında `satin_alindi LIKE '%...%'` — boş string LIKE hepsini eşler, "0"/"1" tam eşleşme gibi çalışır.
