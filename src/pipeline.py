"""Pipeline orchestration — tüm modülleri birleştirir.

Akış:
  1. staging_messages'den 'pending' kayıtları al
  2. LLM extraction (HammaddeMesaji)
  3. Entity matching (tedarikci, hammadde, ambalaj)
  4. Güven eşiğine göre auto-accept veya review kuyruğu
  5. Auto-accept ise ERP'ye yaz
  6. Tüm durumları `ProcessOutcome` olarak döndür (reply metni buradan üretilir)
"""

import json
import logging
from dataclasses import dataclass
from typing import Any

from src.db.connection import execute_insert, execute_update, fetch_all
from src.erp.writer import write_to_erp
from src.extraction.extractor import extract_from_message
from src.extraction.schema import HammaddeMesaji
from src.ingestion.prefilter import prefilter_and_update
from src.matching.db_loader import save_alias
from src.matching.matcher import match_field
from src.matching.models import EntityType, MatchAction, MatchResult
from src.matching.normalizer import normalize
from src.memory.store import memory_store

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Outcome modeli — pipeline çıktısını kapsayan tek tip yapı.
# ---------------------------------------------------------------------------


@dataclass
class ProcessOutcome:
    """Tek bir staging kaydının pipeline sonucu.

    status alanı `staging_messages.status` ile aynı değerleri taşır:
      "inserted"   → ERP'ye yazıldı
      "review"     → insan onayı gerekli (güven eşiği altında)
      "extracted"  → LLM çıkardı ama eşleşme yapılamadı (review kuyruğuna düştü)
      "ignored"    → ön filtre mesajı eledi
      "failed"     → yakalanmamış hata (eski _process_staging_record)
    """

    staging_id: int
    status: str
    erp_record_id: int | None = None  # q-pricing.fiyat_kayitlari.id (lokal)
    erp_fid: int | None = None  # ERP.fiyat_alma.fid (iş bildiriminde gösterilecek)
    extracted: HammaddeMesaji | None = None
    match_results: dict[str, MatchResult] | None = None
    error: str | None = None
    stok_atlandi: bool = False


def _format_outcome_message(
    outcome: ProcessOutcome,
) -> str:
    """Outcome'dan WhatsApp reply metnini üret.

    Örnekler:
      "✅ Eklendi  id:#200"           (ERP.fiyat_alma.fid)
      "🟡 Onay gerekiyor  id:#201  (tedarikçi eşleşmedi)"
      "⛔ Eklenemedi  id:#202  (mesaj anlaşılamadı)"

    WhatsApp bildiriminde `fid` (ERP.fiyat_alma.fid) tercih edilir; ERP
    ekranları bu ID ile çalışır. fid yoksa lokal fiyat_kayitlari.id'ye
    düşer (geriye uyumlu).
    """
    sid = outcome.staging_id
    status = outcome.status

    if outcome.status == "inserted":
        suffix = (
            "  ⛔ Miktar verisi olmadığı için giriş yapılamadı"
            if outcome.stok_atlandi else ""
        )
        if outcome.erp_fid is not None:
            return f"✅ Eklendi  id:#{outcome.erp_fid}{suffix}"
        if outcome.erp_record_id is not None:
            return f"✅ Eklendi  id:#{outcome.erp_record_id}{suffix}"
        return f"✅ Eklendi  id:#{sid}{suffix}"

    if status == "review" and outcome.match_results:
        # En az bir alan düşük güvenli: hangi alan(lar) eksik listele
        bad_fields: list[str] = []
        for key, result in outcome.match_results.items():
            if result.action in (MatchAction.REVIEW, MatchAction.NEW_ENTITY):
                bad_fields.append(key)
        if bad_fields:
            return f"🟡 Onay gerekiyor  id:#{sid}  ({', '.join(bad_fields)})"
        return f"🟡 Onay gerekiyor  id:#{sid}"

    if status == "failed":
        if outcome.error and "miktar/adet eksik" in outcome.error:
            return f"⛔ Miktar verisi olmadığı için giriş yapılamadı  id:#{sid}"
        return f"⛔ Eklenemedi  id:#{sid}  (hata)"

    # ignored veya extracted: ya ön filtre eledi ya da eşleşme yapılamadı
    return f"⛔ Eklenemedi  id:#{sid}"


# ---------------------------------------------------------------------------
# Evolution API'ye reply gönderme (bağımsız — webhook veya web tetikler).
# ---------------------------------------------------------------------------


def _send_outcome_reply(
    outcome: ProcessOutcome,
    remote_jid: str,
    source_message_id: str | None,
    source_message_text: str | None = None,
) -> None:
    """Outcome'a göre Evolution API üzerinden WhatsApp grubuna reply yaz.

    `quoted.key.id` ve orijinal mesaj metni sayesinde Evolution/WhatsApp
    reply'i gerçek mesaja bağlar. Hata durumunda sadece log yazılır — pipeline'ı
    bloklamaz.

    Ön filtrenin fiyat dışı kabul ettiği mesajlar (`status="ignored"`) sessiz
    bırakılır: bu mesajlar zaten staging tablosunda `ignored` kalmıştır; WhatsApp
    grubuna "Eklenemedi" benzeri yanıtlar gönderilmez. Diğer tüm durumlarda
    (`inserted`, `review`, `failed`, `extracted`) bilgilendirme metni kullanıcıya
    iletilir.

    Evolution v2 send-text endpoint:
        POST {base_url}/message/sendText/{instance}
        Body: { number, text, quoted?: { message: { extendedTextMessage:
        { contextInfo?: { stanzaId: <msg-id>, participant: <jid> } } } } }
    """
    from src.ingestion.evolution import _send_whatsapp_reply

    if outcome.status == "ignored":
        # Fiyat dışı mesajlar sessiz bırakılır — kullanıcıya "Eklenemedi" bildirimi
        # gitmez. staging kaydı 'ignored' kalmaya devam eder; log operatör için
        # yeterli izdir.
        logger.info(
            "Fiyat dışı mesaj, WhatsApp bildirimi atlandı: staging_id=%d",
            outcome.staging_id,
        )
        return

    text = _format_outcome_message(outcome)
    try:
        _send_whatsapp_reply(
            remote_jid, text, source_message_id, source_message_text,
        )
    except Exception:
        logger.exception(
            "Evolution reply gönderilemedi: remoteJid=%s msg_id=%s",
            remote_jid,
            source_message_id,
        )


# ---------------------------------------------------------------------------
# İç yardımcılar.
# ---------------------------------------------------------------------------


def _save_extraction_result(
    staging_id: int,
    extracted: HammaddeMesaji,
    raw_text: str,
) -> None:
    """LLM extraction çıktısını staging_messages'e ve mem0 belleğe kaydet."""
    execute_update(
        "UPDATE staging_messages SET status = 'extracted', "
        "llm_extraction_json = %s WHERE id = %s",
        (extracted.model_dump_json(), staging_id),
    )

    memory_store.save_extraction(
        staging_id=staging_id,
        raw_text=raw_text,
        extracted_json=extracted.model_dump(mode="json"),
    )


def _save_match_result(
    staging_id: int,
    match_results: dict[str, MatchResult],
) -> None:
    """Eşleştirme sonuçlarını staging_messages'e kaydet + review kuyruğuna ekle + mem0'a işle.

    AUTO_ACCEPT olan eşleşmeler alias tablosuna da yazılır: bir sonraki mesajda
    aynı metin geldiğinde fuzzy/LLM adımları atlanır, anında aynı entity'ye
    bağlanır — review kuyruğuna düşmez.
    """
    match_json = {
        entity_type: result.model_dump(mode="json")
        for entity_type, result in match_results.items()
    }

    execute_update(
        "UPDATE staging_messages SET status = 'matched', "
        "match_result_json = %s WHERE id = %s",
        (json.dumps(match_json), staging_id),
    )

    for result in match_results.values():
        if result.action in (MatchAction.REVIEW, MatchAction.NEW_ENTITY):
            execute_insert(
                """INSERT INTO match_review_queue
                   (staging_message_id, field_type, extracted_text,
                    candidate_matches_json)
                   VALUES (%s, %s, %s, %s)""",
                (
                    staging_id,
                    result.entity_type.value,
                    result.extracted_text,
                    json.dumps(
                        [c.model_dump(mode="json") for c in result.candidates],
                        ensure_ascii=False,
                    ),
                ),
            )
        elif result.action == MatchAction.AUTO_ACCEPT and result.matched_entity_id is not None:
            # Kalıcı önbellek: aynı metin bir sonraki mesajda geldiğinde
            # alias tablosundan anında eşleşsin.
            try:
                save_alias(
                    entity_type=result.entity_type,
                    alias_normalized=normalize(result.extracted_text),
                    entity_id=result.matched_entity_id,
                )
            except Exception:
                logger.exception(
                    "Alias kaydı başarısız (auto_accept): staging_id=%d type=%s",
                    staging_id, result.entity_type.value,
                )

        memory_store.save_match_decision(
            staging_id=staging_id,
            entity_type=result.entity_type.value,
            extracted_text=result.extracted_text,
            matched_entity_id=result.matched_entity_id,
            matched_entity_name=result.matched_entity_name,
            action=result.action.value,
            confidence=result.confidence,
        )


# ---------------------------------------------------------------------------
# Ana pipeline fonksiyonu.
# ---------------------------------------------------------------------------


def _process_staging_record(row: dict[str, Any]) -> ProcessOutcome:
    """Tek bir staging kaydını pipeline'dan geçir ve sonucu döndür.

    Args:
        row: en azından 'id' ve 'raw_text' anahtarlarını içeren sözlük.

    Returns:
        ProcessOutcome — WhatsApp reply metni `_send_outcome_reply()` ile
        bu nesneden üretilir.
    """
    staging_id = row["id"]
    raw_text = row["raw_text"]
    logger.info("İşleniyor: staging_id=%d text_len=%d", staging_id, len(raw_text))

    try:
        filter_result = prefilter_and_update(raw_text, staging_id)
        if filter_result == "ignored":
            logger.info("Ön filtre eledi: staging_id=%d", staging_id)
            return ProcessOutcome(staging_id=staging_id, status="ignored")

        extracted = extract_from_message(raw_text)
        _save_extraction_result(staging_id, extracted, raw_text)
        logger.debug("Extraction tamam: staging_id=%d", staging_id)

        match_results: dict[str, MatchResult] = {}

        if extracted.tedarikci_firma_raw:
            match_results["tedarikci"] = match_field(
                EntityType.TEDARIKCI, extracted.tedarikci_firma_raw,
            )

        if extracted.urun_raw:
            match_results["hammadde"] = match_field(
                EntityType.HAMMADDE, extracted.urun_raw,
            )

        if extracted.ambalaj_raw:
            match_results["ambalaj"] = match_field(
                EntityType.AMBALAJ, extracted.ambalaj_raw,
            )

        _save_match_result(staging_id, match_results)
        logger.debug("Matching tamam: staging_id=%d", staging_id)

        # Auto-accept mi? Tüm entity türleri AUTO_ACCEPT olmalı.
        # Ambalaj da zorunlu — ERP.fiyat_alma.ambalaj_id NOT NULL.
        all_auto = all(
            r.action == MatchAction.AUTO_ACCEPT
            for r in match_results.values()
        )

        if all_auto and match_results:
            tedarikci_ok = (
                "tedarikci" in match_results
                and match_results["tedarikci"].matched_entity_id is not None
            )
            hammadde_ok = (
                "hammadde" in match_results
                and match_results["hammadde"].matched_entity_id is not None
            )

            if tedarikci_ok and hammadde_ok:
                local_id, erp_fid, stok_atlandi = write_to_erp(
                    extracted, match_results, staging_id,
                )
                if not local_id:
                    return ProcessOutcome(
                        staging_id=staging_id,
                        status="failed",
                        error="write_to_erp hatasız çalıştı ama local_id dönmedi (bkz. log)",
                    )

                logger.info(
                    "Otomatik kabul: staging_id=%d local_id=%d erp_fid=%s",
                    staging_id, local_id, erp_fid,
                )
                return ProcessOutcome(
                    staging_id=staging_id,
                    status="inserted",
                    erp_record_id=local_id,
                    erp_fid=erp_fid,
                    extracted=extracted,
                    match_results=match_results,
                    stok_atlandi=stok_atlandi,
                )

        # Auto-accept değilse review kuyruğunda
        execute_update(
            "UPDATE staging_messages SET status = 'review' WHERE id = %s",
            (staging_id,),
        )
        logger.info("Review kuyruğuna eklendi: staging_id=%d", staging_id)
        return ProcessOutcome(
            staging_id=staging_id,
            status="review",
            extracted=extracted,
            match_results=match_results,
        )

    except Exception as exc:
        logger.exception("Pipeline hatası: staging_id=%d", staging_id)
        execute_update(
            "UPDATE staging_messages SET status = 'failed' WHERE id = %s",
            (staging_id,),
        )
        return ProcessOutcome(
            staging_id=staging_id,
            status="failed",
            error=str(exc),
        )


def process_pending_messages(limit: int = 10) -> int:
    """Bekleyen mesajları pipeline'dan geçir.

    Args:
        limit: Tek seferde işlenecek maksimum mesaj sayısı

    Returns:
        Başarıyla işlenen mesaj sayısı
    """
    rows = fetch_all(
        "SELECT id, raw_text, sender_name FROM staging_messages "
        "WHERE status = 'pending' ORDER BY id ASC LIMIT %s",
        (limit,),
    )

    if not rows:
        logger.debug("İşlenecek pending mesaj bulunamadı")
        return 0

    count = 0
    for row in rows:
        _process_staging_record(row)
        count += 1

    logger.info("Pipeline tamam: %d/%d mesaj işlendi", count, len(rows))
    return count


def main() -> None:
    """Pipeline'ı tek seferlik çalıştır (cron / manuel)."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    process_pending_messages()


if __name__ == "__main__":
    main()
