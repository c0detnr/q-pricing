# Fiyat Alma Gönderim Kaydı Tasarımı

## Amaç

q-pricing üzerinden `ERP.fiyat_alma` tablosuna yazılan her fiyat kaydı için,
aynı ürün ve fiyat kaydıyla ilişkili bekleyen bir `ERP.fiyat_alma_gonderim`
kaydı oluşturmak.

## Kapsam

- Yalnızca q-pricing'in `src/erp/writer.py` içinden yaptığı
  `ERP.fiyat_alma` insert'leri kapsanır.
- ERP'ye başka uygulamalardan yapılan insert'ler kapsanmaz.
- Veritabanı trigger'ı veya şema değişikliği eklenmez.

## Akış

1. `_write_to_erp_fiyat_alma()` benzersiz `fid` üretir ve
   `ERP.fiyat_alma` kaydını yazar.
2. İlk insert başarılıysa aynı fonksiyon, parametreli sorguyla
   `ERP.fiyat_alma_gonderim` tablosuna aşağıdaki kaydı yazar:

   ```sql
   INSERT INTO ERP.fiyat_alma_gonderim (fid, hammadde, gonderildi)
   VALUES (%s, %s, 0)
   ```

3. `fid`, üretilen fiyat kaydının `next_fid` değeri; `hammadde`, ERP ürün
   eşleşmesinin `erp_hammadde_id` değeridir.
4. Bu satır, mevcut cron/mail akışına gönderim bekleyen kayıt olarak girer.

## Hata Davranışı

- `ERP.fiyat_alma` insert'i başarısızsa gönderim kaydı denenmez ve mevcut hata
  davranışı korunur.
- Fiyat insert'i başarılı, gönderim insert'i başarısızsa fiyat kaydı geri
  alınmaz. Hata, `fid` ve `hammadde` ile loglanır; çağırana başarı döner.
- Böylece bildirim kuyruğu sorunu fiyat verisini kaybettirmez. Eksik gönderim
  satırı sonradan log üzerinden yeniden oluşturulabilir.

## Testler

- Başarılı fiyat yazımında ikinci insert'in doğru SQL ve
  `(next_fid, erp_hammadde_id, 0)` değerleriyle çağrıldığını doğrula.
- Fiyat insert'i hata verirse gönderim insert'inin çağrılmadığını doğrula.
- Gönderim insert'i hata verirse fiyat yazımının başarılı kaldığını ve uyarının
  loglandığını doğrula.
