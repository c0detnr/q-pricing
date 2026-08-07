"""Modül 6: ERP'ye yazma.

PRD §11: Eşleştirme tamamlanan kayıtları fiyat_kayitlari tablosuna yazar,
staging_messages kaydını günceller. Idempotency için source_message_id unique.
"""

import datetime
import logging

import httpx
from mysql.connector import Error as MySQLError

from src.db.connection import (
    execute_insert,
    execute_update,
    fetch_all,
    fetch_one,
    get_connection,
)
from src.extraction.schema import HammaddeMesaji
from src.matching.models import MatchResult
from src.matching.normalizer import normalize

logger = logging.getLogger(__name__)


# Kur cache: günlük key, saatlik TTL.
# Key = YYYY-MM-DD, value = (usd_kur, eur_kur, fetched_at).
# Aynı gün içinde tekrar API çağrısı yapılmaz; 1 saat sonra stale sayılır,
# gün değişince yeni key ile yeni kur çekilir.
_kur_cache: dict[str, tuple[float, float, datetime.datetime]] = {}
KUR_CACHE_TTL = datetime.timedelta(hours=1)
KUR_API_URL = "http://192.168.1.66/erp/cron/apiKur"

# ERP'ye yazılan tüm insert'lerde kullanılacak user_id.
# ERP.users.nick='ai', isim='AI' olan bot kullanıcısı.
# Insert'ler daima bu kullanıcı adına yapılır (operatör bağımsız).
ERP_AI_USER_ID = 100


# Module-level cache: normalize(firma_isim|unvan) -> firma_isim_id.
# _get_erp_firma_id her mesaj için çağrılır; tek seferde tüm tabloyu çekip
# sonraki çağrılarda in-memory lookup yapmak DB yükünü azaltır.
# Tablo değişirse (nadir) _firma_isimleri_cache.clear() ile temizlenebilir.
_firma_isimleri_cache: dict[str, int] | None = None


def _get_or_create_tedarikci(tedarikci_ad: str) -> int:
    """Tedarikçi adıyla kaydı bul veya oluştur, id döndür."""
    row = fetch_one("SELECT id FROM tedarikciler WHERE ad = %s", (tedarikci_ad,))
    if row:
        return row["id"]
    return execute_insert("INSERT INTO tedarikciler (ad) VALUES (%s)", (tedarikci_ad,))


def _get_or_create_hammadde(hammadde_ad: str) -> int:
    """Hammadde adıyla kaydı bul veya oluştur, id döndür."""
    row = fetch_one("SELECT id FROM hammaddeler WHERE ad = %s", (hammadde_ad,))
    if row:
        return row["id"]
    return execute_insert("INSERT INTO hammaddeler (ad) VALUES (%s)", (hammadde_ad,))


def _get_or_create_ambalaj(ambalaj_ad: str | None) -> int | None:
    """Ambalaj adıyla kaydı bul veya oluştur, id döndür (null olabilir)."""
    if not ambalaj_ad:
        return None
    row = fetch_one("SELECT id FROM ambalajlar WHERE ad = %s", (ambalaj_ad,))
    if row:
        return row["id"]
    return execute_insert("INSERT INTO ambalajlar (ad) VALUES (%s)", (ambalaj_ad,))


def write_to_erp(
    extracted: HammaddeMesaji,
    match_results: dict[str, MatchResult],
    staging_message_id: int,
) -> tuple[int | None, int | None, bool]:
    """Onaylanmış kaydı fiyat_kayitlari + ERP.fiyat_alma'ya yaz.

    Tüm DB işlemleri tek bir transaction içinde yapılır (connection.py'deki
    context manager otomatik commit/rollback yapar).

    Args:
        extracted: LLM extraction çıktısı
        match_results: {'tedarikci': MatchResult, 'hammadde': ..., 'ambalaj': ...}
        staging_message_id: staging_messages tablosundaki kayıt ID'si

    Returns:
        (local_id, erp_fid, stok_atlandi) — local ID, ERP fid ve stok atlama bilgisi.
        Hata durumunda (None, None, False).

    Raises:
        ValueError: Zorunlu alanlar eksikse
    """
    # Zorunlu kontroller
    tedarikci_result = match_results.get("tedarikci")
    hammadde_result = match_results.get("hammadde")

    if not tedarikci_result or tedarikci_result.matched_entity_id is None:
        raise ValueError("Tedarikçi eşleşmesi zorunludur")
    if not hammadde_result or hammadde_result.matched_entity_id is None:
        raise ValueError("Hammadde eşleşmesi zorunludur")

    # "Alındı" veya "Alındı Yolda" durumunda miktar/adet kontrolü — hiçbir INSERT
    # yapılmadan önce. Yolda durumunda henüz irsaliye olmadığı için stok girişi
    # atlanacak ama miktar/adet bilgisi hâlâ zorunlu (kayıtta yer alacak).
    satin_alindi_deger = extracted.durum.value in ("alindi", "alindi_yolda")
    if satin_alindi_deger:
        alinan_miktar = extracted.alinan_miktar
        alinan_adet = extracted.alinan_adet
        miktar_ok = (
            alinan_miktar is not None and alinan_miktar > 0
            and alinan_adet is not None and alinan_adet > 0
        )
        if not miktar_ok:
            raise ValueError(
                f"miktar/adet eksik: durum={extracted.durum.value} ama alinan_miktar={alinan_miktar} "
                f"alinan_adet={alinan_adet}"
            )

    tedarikci_id = tedarikci_result.matched_entity_id
    hammadde_id = hammadde_result.matched_entity_id

    ambalaj_result = match_results.get("ambalaj")

    # ERP''ye yaz
    local_tedarikci_id = _get_or_create_tedarikci(
        tedarikci_result.matched_entity_name or tedarikci_result.extracted_text
    )
    local_hammadde_id = _get_or_create_hammadde(
        hammadde_result.matched_entity_name or hammadde_result.extracted_text
    )
    local_ambalaj_id = _get_or_create_ambalaj(
        ambalaj_result.matched_entity_name or ambalaj_result.extracted_text
    ) if ambalaj_result else None

    local_id = execute_insert(
        """INSERT INTO fiyat_kayitlari
           (tedarikci_id, hammadde_id, ambalaj_id,
            fiyat, para_birimi, birim, durum,
            mensei, marka, kdv_haric,
            ambalaj_kg, teslim_yeri, odeme_sekli,
            fiyat_gecerlilik_gun, alici_firma_raw, musteri_adi_raw,
            kaynak_message_id)
           VALUES (%s, %s, %s,
                   %s, %s, %s, %s,
                   %s, %s, %s,
                   %s, %s, %s,
                   %s, %s, %s,
                   %s)""",
        (
            local_tedarikci_id,
            local_hammadde_id,
            local_ambalaj_id,
            extracted.fiyat,
            extracted.para_birimi.value if extracted.para_birimi else None,
            extracted.birim,
            extracted.durum.value,
            extracted.mensei,
            extracted.marka,
            extracted.kdv_haric,
            extracted.ambalaj_kg,
            extracted.teslim_yeri,
            extracted.odeme_sekli,
            extracted.fiyat_gecerlilik_gun,
            extracted.alici_firma_raw,
            extracted.musteri_adi_raw,
            str(staging_message_id),
        ),
    )

    # 2) ERP.fiyat_alma tablosuna da yaz
    erp_fid, stok_atlandi = write_to_erp_fiyat_alma(
        extracted, match_results, staging_message_id,
    )

    # staging_messages kaydını güncelle
    execute_update(
        "UPDATE staging_messages SET status = 'inserted', erp_record_id = %s WHERE id = %s",
        (local_id, staging_message_id),
    )

    logger.info(
        "ERP''ye yazıldı: staging_id=%d local_id=%d erp_fid=%s "
        "tedarikci_id=%d hammadde_id=%d",
        staging_message_id, local_id, erp_fid, tedarikci_id, hammadde_id,
    )
    return local_id, erp_fid, stok_atlandi


def _load_firma_isimleri_cache() -> dict[str, int]:
    """ERP.firma_isimleri tablosunu normalize edilmiş (kısa isim + ünvan) olarak yükle.

    İlk çağrıda tüm tabloyu çeker, sonraki çağrılarda modül düzeyinde önbellek döner.
    Hem `firma_isim` (MZ, REX, MB, ...) hem de `unvan` (tam firma ünvanı) normalize
    edilerek index'lenir — WhatsApp'tan gelen `alici_firma_raw` ya kısa kod ya da
    uzun ünvan olabilir.
    """
    global _firma_isimleri_cache
    if _firma_isimleri_cache is not None:
        return _firma_isimleri_cache

    mapping: dict[str, int] = {}
    rows = fetch_all(
        "SELECT firma_isim_id, firma_isim, unvan "
        "FROM ERP.firma_isimleri "
        "WHERE firma_isim IS NOT NULL AND firma_isim_id IS NOT NULL"
    )
    for row in rows:
        firma_id = row["firma_isim_id"]
        if row.get("firma_isim"):
            key = normalize(row["firma_isim"])
            if key and key not in mapping:
                mapping[key] = firma_id
        if row.get("unvan"):
            key = normalize(row["unvan"])
            if key and key not in mapping:
                mapping[key] = firma_id

    _firma_isimleri_cache = mapping
    logger.debug(
        "ERP.firma_isimleri önbelleğe alındı: %d kayıt", len(mapping),
    )
    return mapping


def _get_erp_firma_id(alici_firma_raw: str | None) -> str:
    """Alıcı firma raw metnini ERP.firma_isimleri tablosundan firma_isim_id'ye çözümle.

    Hem kısa `firma_isim` (MZ, REX, MB, ARN, LX, ...) hem de uzun `unvan`
    normalize edilerek (Türkçe karakter + ayraç + lowercase) aranır.

    Eşleşme bulunamazsa `logger.warning` ile uyarı yazılır ve varsayılan ID
    "1" (MZ - MEGAZİRVE) döndürülür. Bu geriye dönük davranıştır; review
    kuyruğunda manuel düzeltme için bilinmeyen girişleri logdan takip edebilirsin.
    """
    default_firma_id = "1"  # MZ - MEGAZİRVE

    if not alici_firma_raw:
        return default_firma_id

    normalized_input = normalize(alici_firma_raw.strip())
    if not normalized_input:
        return default_firma_id

    firma_map = _load_firma_isimleri_cache()
    firma_id = firma_map.get(normalized_input)
    if firma_id is not None:
        return str(firma_id)

    # Normalize edilmiş kısmi eşleşme (contains):
    # Örn: "LÜX" -> normalize("lux") -> "luxpazarlamaihracatithalatas" içinde geçer
    for key, fid in firma_map.items():
        if normalized_input in key:
            logger.info(
                "ERP.firma_isimleri kısmi eşleşme: %r -> %r (firma_id=%d)",
                normalized_input, key, fid,
            )
            return str(fid)

    logger.warning(
        "ERP.firma_isimleri eşleşmedi: alici_firma_raw=%r (normalized=%r) — "
        "varsayılan firma_id=%s kullanılıyor",
        alici_firma_raw, normalized_input, default_firma_id,
    )
    return default_firma_id


def _get_next_fid() -> int:
    """ERP.fiyat_alma tablosundaki son fid'i al, 1 arttır."""
    row = fetch_one("SELECT MAX(fid) AS max_fid FROM ERP.fiyat_alma")
    if row and row["max_fid"] is not None:
        return int(row["max_fid"]) + 1
    return 1


def _lookup_user_id() -> int:
    """ERP.users'ta 'ai' nick'li kullanıcıyı bul, yoksa ERP_AI_USER_ID döndür."""
    row = fetch_one("SELECT user_id FROM ERP.users WHERE nick = 'ai' LIMIT 1")
    if row:
        return row["user_id"]
    return ERP_AI_USER_ID  # AI (bot) kullanıcısı - varsayılan


def _fetch_kur() -> tuple[float, float]:
    """apiKur'dan (usd_kur, eur_kur) çek, günlük cache'le, 1 saat sonra invalidate.

    Response formatı (pandas to_dict çıktısı):
        {"usd": {"0": "47.4305"}, "eur": {"0": "54.5822"}, ...}

    Hata durumunda (HTTP hatası, timeout, parse hatası) (0.0, 0.0) döner ve
    logger.warning yazılır. Çağıran `kur > 0` kontrolü ile kendini korur.
    """
    cache_key = datetime.date.today().isoformat()
    now = datetime.datetime.now()
    cached = _kur_cache.get(cache_key)
    if cached is not None and (now - cached[2]) < KUR_CACHE_TTL:
        return cached[0], cached[1]

    try:
        response = httpx.get(KUR_API_URL, timeout=5)
        response.raise_for_status()
        data = response.json()
        usd_kur = float(data["usd"]["0"])
        eur_kur = float(data["eur"]["0"])
    except Exception as exc:
        logger.warning(
            "apiKur hatası, kur=0 kullanılacak: %s", exc,
        )
        return 0.0, 0.0

    _kur_cache[cache_key] = (usd_kur, eur_kur, now)
    return usd_kur, eur_kur


def _convert_to_usd(
    fiyat: float | None,
    para_birimi_raw: str | None,
    usd_kur: float,
    eur_kur: float,
) -> tuple[float | None, float, float]:
    """Mesajdaki fiyatı USD'ye çevir.

    Returns:
        (fiyat_usd, kur_kullanilan_usd, kur_kullanilan_eur)

    Kur > 0 koşulu sağlanmazsa veya para birimi tanınmazsa fiyat_usd = fiyat
    döner (ham değer USD sütununa yazılır); çağıran log warning basar.
    """
    if fiyat is None:
        return None, usd_kur, eur_kur

    para = (para_birimi_raw or "").lower().strip()
    if para in ("usd",):
        return fiyat, usd_kur, eur_kur
    if para in ("tl", "tr", "try") and usd_kur > 0:
        return fiyat / usd_kur, usd_kur, eur_kur
    if para in ("eur", "euro") and eur_kur > 0 and usd_kur > 0:
        return fiyat * (eur_kur / usd_kur), usd_kur, eur_kur

    return fiyat, usd_kur, eur_kur


def _stok_girisi_yap(
    urun_id: int,
    ambalaj_id: int | None,
    alinan_adet: int,
    alinan_miktar: float,
    birim: str,
    tedarikci_id: int,
    alinma_tarihi: datetime.date,
    next_fid: int,
) -> None:
    """ERP stok ve ürün hareketlerini fiyat kaydıyla aynı transaction'da yazar."""
    if ambalaj_id is not None:
        execute_update(
            "UPDATE ERP.ambalajlar SET stok = stok + %s, last_stok_update = NOW() "
            "WHERE ambalaj_id = %s",
            (alinan_adet, ambalaj_id),
        )

    kg = alinan_miktar * alinan_adet
    if (birim or "").strip().lower() == "lt":
        row = fetch_one(
            "SELECT IF(yogunluk = '', 'NO', "
            "ROUND(REPLACE(yogunluk, ',', '.') * %s, 2)) AS kg "
            "FROM ERP.urunler WHERE urun_id = %s",
            (kg, urun_id),
        )
        if row and row.get("kg") not in (None, "NO"):
            kg = float(row["kg"])
        else:
            logger.warning(
                "Yoğunluk bulunamadı, litre miktarı kg kabul edildi: urun_id=%d miktar=%s",
                urun_id, kg,
            )

    mevcut = fetch_one(
        "SELECT urun_id FROM ERP.stoklar WHERE urun_id = %s", (urun_id,),
    )
    if mevcut:
        execute_update(
            "UPDATE ERP.stoklar SET stok = stok + %s, muhtemel = muhtemel + %s, "
            "imalat = imalat + %s WHERE urun_id = %s",
            (kg, kg, kg, urun_id),
        )
    else:
        execute_insert(
            "INSERT INTO ERP.stoklar (urun_id, stok, muhtemel, imalat) "
            "VALUES (%s, %s, %s, %s)",
            (urun_id, kg, kg, kg),
        )

    execute_insert(
        "INSERT INTO ERP.stoklar_har (tarih, source, fid, arti, urun_id, user) "
        "VALUES (%s, 'irsaliye', %s, %s, %s, %s)",
        (alinma_tarihi, next_fid, kg, urun_id, ERP_AI_USER_ID),
    )
    execute_insert(
        "INSERT INTO ERP.urun_hareketler "
        "(urun, tur, islem_tarih, ted, note, giris, user, fid) "
        "VALUES (%s, 'ted', %s, %s, %s, %s, %s, %s)",
        (
            urun_id, alinma_tarihi, tedarikci_id, f"fid:{next_fid}", kg,
            ERP_AI_USER_ID, next_fid,
        ),
    )


def _enqueue_fiyat_alma_gonderim(fid: int, hammadde_id: int) -> None:
    """Yeni fiyat için bekleyen gönderim kaydı oluşturur.

    Gönderim kuyruğu yazılamazsa fiyat kaydı korunur; hata loglanır.
    """
    try:
        execute_insert(
            """INSERT INTO ERP.fiyat_alma_gonderim (
                fid, hammadde, gonderildi
            ) VALUES (%s, %s, %s)""",
            (fid, hammadde_id, 0),
        )
    except MySQLError:
        logger.warning(
            "Fiyat gönderim kuyruğuna yazılamadı: fid=%d hammadde=%d",
            fid,
            hammadde_id,
            exc_info=True,
        )


def _write_to_erp_fiyat_alma(
    extracted: HammaddeMesaji,
    match_results: dict[str, MatchResult],
    staging_message_id: int,
) -> tuple[int, bool]:
    """ERP.fiyat_alma tablosuna INSERT yap.

    Gönderen adı staging_messages.sender_name'den alınır ve aciklama alanına
    eklenir (ör: "Gönderen: SATIŞ OĞUZHAN 5589").

    Returns:
        `(next_fid, stok_atlandi)`. Hata olursa raise eder.
    """
    tedarikci_result = match_results.get("tedarikci")
    hammadde_result = match_results.get("hammadde")
    ambalaj_result = match_results.get("ambalaj")

    if not tedarikci_result or tedarikci_result.matched_entity_id is None:
        raise ValueError("Tedarikçi eşleşmesi zorunludur")
    if not hammadde_result or hammadde_result.matched_entity_id is None:
        raise ValueError("Hammadde eşleşmesi zorunludur")

    erp_tedarikci_tid = tedarikci_result.matched_entity_id
    erp_hammadde_id = hammadde_result.matched_entity_id
    erp_ambalaj_id = ambalaj_result.matched_entity_id if ambalaj_result else None

    next_fid = _get_next_fid()
    user_id = ERP_AI_USER_ID
    hangi_firma = _get_erp_firma_id(extracted.alici_firma_raw)

    # Vade: ödeme şekli "Peşin" ise daima "pesin" yazılır.
    # "Peşin" / "PEŞİN" / "pesin" gibi varyasyonlar normalize() ile karşılaştırılır.
    odeme_norm = normalize(extracted.odeme_sekli) if extracted.odeme_sekli else ""
    if odeme_norm == "pesin":
        vade_str = "pesin"
    else:
        vade_str = str(extracted.fiyat_gecerlilik_gun) if extracted.fiyat_gecerlilik_gun else ""

    # Alınan miktar/adet alanları
    alinma_tarihi = datetime.date.today()
    alinan_miktar = extracted.alinan_miktar
    alinan_adet = extracted.alinan_adet

    # Alındı mı / Yolda mı: ERP'nin ayrı iki kolonu var.
    #   satin_alindi=1 → ürün satın alındı (alındı veya alındı+yolda)
    #   ayol=1          → yolda (henüz irsaliye yok, stok girişi yapılmaz)
    satin_alindi_erp = "1" if extracted.durum.value in ("alindi", "alindi_yolda") else "0"
    ayol_erp = "1" if extracted.durum.value == "alindi_yolda" else "0"

    stok_atlandi = False
    alinan_miktar_num = float(alinan_miktar) if alinan_miktar is not None else 0.0
    alinan_adet_num = int(alinan_adet) if alinan_adet is not None else 0
    alinan_miktar_str = str(alinan_miktar) if alinan_miktar is not None else ""
    alinan_adet_str = str(alinan_adet) if alinan_adet is not None else ""
    amkg_str = (
        str(alinan_miktar * alinan_adet)
        if alinan_miktar is not None and alinan_adet is not None
        else ""
    )

    # Kur dönüşümü: fiyat daima USD olacak.
    para_birimi_raw = (
        extracted.para_birimi.value if extracted.para_birimi else None
    )

    # ERP.fiyat_alma.para_birimi: form "usd"|"euro"|"tl" bekler
    para_birimi_map = {"USD": "usd", "EUR": "euro", "TRY": "tl"}
    erp_para_birimi = para_birimi_map.get(para_birimi_raw) if para_birimi_raw else ""

    if extracted.fiyat is not None:
        usd_kur, eur_kur = _fetch_kur()
    else:
        usd_kur, eur_kur = 0.0, 0.0

    fiyat_usd, usd_kur_db, eur_kur_db = _convert_to_usd(
        extracted.fiyat, para_birimi_raw, usd_kur, eur_kur,
    )

    # Kur 0 kaldıysa ve dönüşüm yapılmadıysa uyarı logla
    para_norm = (para_birimi_raw or "").lower().strip()
    if (
        extracted.fiyat is not None
        and para_norm not in ("", "usd")
        and (usd_kur_db <= 0 or (para_norm in ("eur", "euro") and eur_kur_db <= 0))
    ):
        logger.warning(
            "Kur alınamadı, fiyat_usd ham değer olarak yazıldı: "
            "fiyat=%s para=%s usd_kur=%s eur_kur=%s",
            extracted.fiyat, para_norm, usd_kur_db, eur_kur_db,
        )

    # İnsan okunur gönderen adını staging_messages'ten oku.
    # Yeni kayıtlar iki alanı da aynı `isim` değeriyle tutar; eski kayıtlar için
    # sender_name önceliklidir, yalnız instance_id doluysa ona geri düşülür.
    sender_identity = None
    try:
        row = fetch_one(
            "SELECT sender_name, instance_id FROM staging_messages WHERE id = %s",
            (staging_message_id,),
        )
        if row:
            sender_identity = row.get("sender_name") or row.get("instance_id")
    except Exception:
        logger.warning("sender_name/instance_id okunamadı: staging_id=%d", staging_message_id)

    aciklama = "WhatsApp mesajından aktarıldı (kaynak: q-pricing)"

    execute_insert(
        """INSERT INTO ERP.fiyat_alma (
            fid, qr, tedarikci, al_sat_tarih, alinma_tarihi,
            hammadde, marka, mensei,
            orj_fiyat, fiyat, para_birimi, birim, vade, kdv_oran, kdv_status,
            ambalaj_id, ambalaj_status,
            satin_alindi, ayol,
            aciklama, sender_name, instance_id, user, hangi_firma, kim_icin,
            min_ambalaj, alinan_miktar, alinan_adet, amkg,
            tedarikci_isim, to_mus, urun_isim,
            eur_kur, usd_kur
        ) VALUES (
            %s, %s, %s, %s, %s,
            %s, %s, %s,
            %s, %s, %s, %s, %s, %s, %s,
            %s, %s,
            %s, %s,
            %s, %s, %s, %s, %s, %s,
            %s, %s, %s, %s,
            %s, %s, %s,
            %s, %s
        )""",
        (
            next_fid,
            0,
            erp_tedarikci_tid,
            datetime.date.today(),  # al_sat_tarih
            alinma_tarihi,
            erp_hammadde_id,
            extracted.marka or "",
            extracted.mensei or "",
            extracted.fiyat,          # orj_fiyat: mesajdaki ham fiyat
            fiyat_usd,                # fiyat: daima USD
            erp_para_birimi,          # para_birimi: mesajdaki orijinal para birimi
            extracted.birim or "kg",
            vade_str,
            20,                 # kdv_oran
            "hariç",            # kdv_status
            erp_ambalaj_id,
            "1" if erp_ambalaj_id else "0",
            satin_alindi_erp,
            ayol_erp,
            aciklama,
            sender_identity or "",
            sender_identity or "",
            user_id,
            hangi_firma,
            extracted.musteri_adi_raw or "",
            alinan_miktar_num,  # min_ambalaj
            alinan_miktar_num,
            alinan_adet_num,
            amkg_str,
            tedarikci_result.matched_entity_name or "",
            extracted.alici_firma_raw or "",
            hammadde_result.matched_entity_name or "",
            eur_kur_db,
            usd_kur_db,
        ),
    )

    _enqueue_fiyat_alma_gonderim(next_fid, erp_hammadde_id)

    # Stok girişi sadece irsaliye geldiyse (satin_alindi=1 && ayol=0) yapılır.
    # "Alındı Yolda" durumunda henüz irsaliye yok; ERP tarafında turuncu satır
    # görünür, irsaliye geldiğinde kullanıcı ayol'u kapatıp manuel tetikler.
    if extracted.durum.value == "alindi":
        if stok_atlandi:
            logger.warning(
                "Stok girişi atlandı — alinan_miktar veya alinan_adet eksik: "
                "staging_id=%d miktar=%s adet=%s",
                staging_message_id, alinan_miktar, alinan_adet,
            )
        else:
            assert alinan_adet is not None
            assert alinan_miktar is not None
            _stok_girisi_yap(
                urun_id=erp_hammadde_id,
                ambalaj_id=erp_ambalaj_id,
                alinan_adet=alinan_adet,
                alinan_miktar=alinan_miktar,
                birim=extracted.birim or "kg",
                tedarikci_id=erp_tedarikci_tid,
                alinma_tarihi=alinma_tarihi,
                next_fid=next_fid,
            )
    elif extracted.durum.value == "alindi_yolda":
        logger.info(
            "Stok girişi atlandı — ürün yolda (irsaliye bekleniyor): "
            "staging_id=%d fid=%d",
            staging_message_id, next_fid,
        )

    logger.info(
        "ERP.fiyat_alma'ya yazıldı: fid=%d tedarikci_tid=%d hammadde=%d "
        "fiyat_orj=%s fiyat_usd=%s para=%s erp_para=%s",
        next_fid, erp_tedarikci_tid, erp_hammadde_id,
        extracted.fiyat, fiyat_usd, para_birimi_raw, erp_para_birimi,
    )
    return next_fid, stok_atlandi


def write_to_erp_fiyat_alma(
    extracted: HammaddeMesaji,
    match_results: dict[str, MatchResult],
    staging_message_id: int,
) -> tuple[int, bool]:
    """Fiyat ve olası stok girişini tek DB transaction'ında tamamlar."""
    with get_connection():
        return _write_to_erp_fiyat_alma(
            extracted, match_results, staging_message_id,
        )
