"""API v1 — tüm backend işlemlerine programatik erişim.

Tüm endpoint'ler `/api/v1/` altında toplanmıştır.
Dokümantasyon: `docs/api-docs.md`
"""

import json
import logging
from typing import Any, Optional

from fastapi import APIRouter, Form, HTTPException, Path, Query
from pydantic import BaseModel

from src.db.connection import execute_insert, execute_update, fetch_all, fetch_one
from src.erp.writer import write_to_erp, write_to_erp_fiyat_alma
from src.extraction.schema import DurumTipi, HammaddeMesaji, ParaBirimi
from src.ingestion.evolution import (
    _send_whatsapp_reply,
    fetch_groups,
    fetch_instances,
    reply_to_staging_message,
)
from src.matching.db_loader import save_alias
from src.matching.matcher import match_field
from src.matching.models import EntityType, MatchResult
from src.matching.normalizer import normalize
from src.memory.store import memory_store
from src.pipeline import _process_staging_record, process_pending_messages
from src.settings.service import settings_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["api"])


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------


class StagingMessageOut(BaseModel):
    id: int
    source_message_id: str | None = None
    raw_text: str
    status: str
    llm_extraction_json: dict[str, Any] | None = None
    match_result_json: dict[str, Any] | None = None
    erp_record_id: int | None = None
    created_at: str | None = None


class MatchResultOut(BaseModel):
    entity_type: str
    extracted_text: str
    action: str
    confidence: float
    matched_entity_id: int | None = None
    matched_entity_name: str | None = None
    reason: str = ""


class ReviewQueueItemOut(BaseModel):
    id: int
    staging_message_id: int
    field_type: str
    extracted_text: str | None = None
    candidate_matches_json: list[dict[str, Any]] | None = None
    resolved_at: str | None = None
    raw_text: str | None = None
    llm_extraction_json: dict[str, Any] | None = None


class EntitySearchResult(BaseModel):
    id: int
    name: str


class ProductMatchSetting(BaseModel):
    excluded: bool


class ProductMatchSettingOut(EntitySearchResult, ProductMatchSetting):
    pass


class PipelineOutcomeOut(BaseModel):
    staging_id: int
    status: str
    erp_record_id: int | None = None
    error: str | None = None


class MessageCreateOut(BaseModel):
    staging_id: int
    status: str
    final_status: str


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------


@router.get("/health")
async def health():
    """Sistem sağlık kontrolü.

    Returns:
        {"status": "ok", "version": "0.1.0", "db": true/false}
    """
    db_ok = False
    try:
        fetch_one("SELECT 1")
        db_ok = True
    except Exception:
        pass
    return {"status": "ok", "version": "0.1.0", "db": db_ok}


@router.get("/cron/notify-pending-review")
async def cron_notify_pending_review():
    """Cron görevi: onay bekleyen kayıt sayısını kontrol et, 1'den fazlaysa WhatsApp grubuna bildir.

    Her saat başı çalıştırılması için tasarlanmıştır.

    Returns:
        {"pending_count": N, "notified": true/false, "message": "..."}
    """
    rows = fetch_all(
        """SELECT COUNT(*) AS cnt
           FROM match_review_queue
           WHERE resolved_at IS NULL"""
    )
    pending_count = rows[0]["cnt"] if rows else 0

    notified = False
    message = "Bekleyen kayıt yok."

    if pending_count > 1:
        group_jids = settings_service.get_group_jids()
        if not group_jids:
            message = f"{pending_count} adet onay bekleyen kayıt var ama grup JID'si tanımlanmamış."
            logger.warning(message)
        else:
            text = (
                f"*{pending_count}* adet onay bekleyen kayıt var.\n\n"
                "http://192.168.1.66/erp/onay-kuyrugu"
            )
            success_count = 0
            for jid in group_jids:
                ok = _send_whatsapp_reply(jid, text)
                if ok:
                    success_count += 1
            if success_count > 0:
                notified = True
                message = (
                    f"{pending_count} adet onay bekleyen kayıt için "
                    f"{success_count}/{len(group_jids)} gruba bildirim gönderildi."
                )
            else:
                message = (
                    f"{pending_count} adet onay bekleyen kayıt var ama "
                    "bildirim gönderilemedi (Evolution hatalı)."
                )
    else:
        message = f"Onay bekleyen kayıt sayısı {pending_count} (eşik: >1), bildirim gerekmez."

    logger.info("cron/notify-pending-review: pending=%d notified=%s", pending_count, notified)
    return {
        "pending_count": pending_count,
        "notified": notified,
        "message": message,
    }


# ---------------------------------------------------------------------------
# Staging Messages
# ---------------------------------------------------------------------------


@router.get("/messages", response_model=list[StagingMessageOut])
async def list_messages(
    status: Optional[str] = Query(
        None,
        description="Filtre: pending/extracted/matched/review/inserted/failed/ignored",
    ),
    limit: int = Query(50, ge=1, le=500),
):
    """Tüm staging mesajlarını listele.

    Args:
        status: İsteğe bağlı status filtresi
        limit: Maksimum sonuç sayısı (1-500)

    Returns:
        Staging mesaj listesi
    """
    if status:
        rows = fetch_all(
            "SELECT * FROM staging_messages WHERE status = %s ORDER BY id DESC LIMIT %s",
            (status, limit),
        )
    else:
        rows = fetch_all(
            "SELECT * FROM staging_messages ORDER BY id DESC LIMIT %s",
            (limit,),
        )
    return [_serialize_staging(r) for r in rows]


@router.get("/messages/{message_id}", response_model=StagingMessageOut)
async def get_message(message_id: int):
    """Tek staging mesajını ID ile getir.

    Args:
        message_id: staging_messages.id

    Returns:
        Staging mesaj detayı

    Raises:
        404: Mesaj bulunamazsa
    """
    row = fetch_one("SELECT * FROM staging_messages WHERE id = %s", (message_id,))
    if not row:
        raise HTTPException(status_code=404, detail="Message not found")
    return _serialize_staging(row)


@router.post("/messages", response_model=MessageCreateOut)
async def create_message(
    raw_text: str = Form(...),
    source_message_id: Optional[str] = Form(None),
):
    """Yeni staging mesajı ekle ve pipeline'ı tetikle.

    Web formu / API ile mesaj ekler. Pipeline otomatik çalışır.
    WhatsApp reply gönderilmez (kaynak web/API).

    Args:
        raw_text: Ham mesaj metni
        source_message_id: İsteğe bağlı kaynak mesaj ID (idempotency)

    Returns:
        staging_id + final_status
    """
    if source_message_id:
        staging_id = execute_insert(
            "INSERT INTO staging_messages (source_message_id, raw_text, status) "
            "VALUES (%s, %s, 'pending')",
            (source_message_id, raw_text),
        )
    else:
        staging_id = execute_insert(
            "INSERT INTO staging_messages (raw_text, status) VALUES (%s, 'pending')",
            (raw_text,),
        )

    try:
        outcome = _process_staging_record({"id": staging_id, "raw_text": raw_text})
    except Exception:
        logger.exception("Pipeline hatası: staging_id=%d", staging_id)
        return MessageCreateOut(
            staging_id=staging_id,
            status="failed",
            final_status="failed",
        )

    row = fetch_one(
        "SELECT status FROM staging_messages WHERE id = %s",
        (staging_id,),
    )
    return MessageCreateOut(
        staging_id=staging_id,
        status=outcome.status,
        final_status=row["status"] if row else "unknown",
    )


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------


@router.post("/pipeline/run", response_model=dict[str, Any])
async def run_pipeline(limit: int = Form(10, ge=1, le=100)):
    """Bekleyen mesajları pipeline'dan geçir.

    Args:
        limit: Tek seferde işlenecek maksimum mesaj sayısı

    Returns:
        {"processed": int, "total": int}
    """
    count = process_pending_messages(limit=limit)
    return {"processed": count, "total": count}


@router.get("/pipeline/status/{staging_id}", response_model=PipelineOutcomeOut)
async def get_pipeline_status(staging_id: int):
    """Bir staging mesajının pipeline durumunu sorgula.

    Args:
        staging_id: staging_messages.id

    Returns:
        Pipeline sonuç durumu

    Raises:
        404: Mesaj bulunamazsa
    """
    row = fetch_one(
        "SELECT id, status, erp_record_id FROM staging_messages WHERE id = %s",
        (staging_id,),
    )
    if not row:
        raise HTTPException(status_code=404, detail="Message not found")
    return PipelineOutcomeOut(
        staging_id=row["id"],
        status=row["status"],
        erp_record_id=row["erp_record_id"],
    )


# ---------------------------------------------------------------------------
# Extraction
# ---------------------------------------------------------------------------


@router.post("/extract", response_model=dict[str, Any])
async def extract_message(raw_text: str = Form(...)):
    """Bir mesajı LLM ile parse et (pipeline çalıştırmadan).

    Sadece extraction yapar, staging'e yazmaz, eşleştirme yapmaz.

    Args:
        raw_text: Ham mesaj metni

    Returns:
        LLM extraction çıktısı (HammaddeMesaji formatında)
    """
    from src.extraction.extractor import extract_from_message

    try:
        extracted = extract_from_message(raw_text)
        return {"status": "ok", "extracted": extracted.model_dump(mode="json")}
    except Exception as exc:
        return {"status": "error", "error": str(exc)}


# ---------------------------------------------------------------------------
# Entity Matching
# ---------------------------------------------------------------------------


_ENTITY_SEARCH_MAP = {
    "tedarikci": ("ERP.tedarikciler", "tid", "firma_adi", "AND sil = 0"),
    "hammadde": ("ERP.urunler", "urun_id", "isim", "AND sil = 0 AND onay = 1 AND recete = 0"),
    "ambalaj": ("ERP.ambalajlar", "ambalaj_id", "isim", ""),
    "firma": (
        "ERP.firma_isimleri", "firma_isim_id",
        "firma_isim,unvan", "AND firma_isim_id IS NOT NULL",
    ),
}


@router.get("/entities/search", response_model=list[EntitySearchResult])
async def search_entities(
    field_type: str = Query(..., description="Entity tipi: tedarikci/hammadde/ambalaj/firma"),
    q: str = Query(..., min_length=1, description="Arama metni"),
    limit: int = Query(10, ge=1, le=50),
):
    """ERP tablolarında entity ara (AJAX search).

    Args:
        field_type: tedarikci / hammadde / ambalaj / firma
        q: Aranan metin
        limit: Maksimum sonuç sayısı

    Returns:
        [{id, name}, ...]
    """
    table_info = _ENTITY_SEARCH_MAP.get(field_type)
    if not table_info:
        raise HTTPException(status_code=400, detail=f"Geçersiz field_type: {field_type}")

    full_table, id_col, name_cols, extra_filter = table_info
    like_pattern = f"%{q}%"
    name_conditions = [f"{c} LIKE %s" for c in name_cols.split(",")]
    where_clause = " OR ".join(name_conditions)
    params = tuple([like_pattern] * len(name_cols.split(",")))

    rows = fetch_all(
        f"SELECT {id_col} AS id, {name_cols.split(',')[0]} AS name FROM {full_table} "
        f"WHERE ({where_clause}) {extra_filter} ORDER BY name ASC LIMIT %s",
        params + (limit,),
    )
    return [EntitySearchResult(id=r["id"], name=r["name"]) for r in rows]


@router.get("/product-match-settings", response_model=list[ProductMatchSettingOut])
def list_product_match_settings(q: str = Query("", max_length=255)):
    q = q.strip()
    if q:
        return fetch_all(
            "SELECT u.urun_id AS id, u.isim AS name, (e.product_id IS NOT NULL) AS excluded "
            "FROM ERP.urunler AS u "
            "LEFT JOIN product_match_exclusions AS e ON e.product_id = u.urun_id "
            "WHERE u.sil = 0 AND u.onay = 1 AND u.recete = 0 "
            "AND REPLACE(u.isim, ' ', '') LIKE %s "
            "ORDER BY u.isim, u.urun_id LIMIT 30",
            (f"%{q.replace(' ', '')}%",),
        )
    return fetch_all(
        "SELECT e.product_id AS id, COALESCE(u.isim, CONCAT('Ürün #', e.product_id)) AS name, "
        "TRUE AS excluded FROM product_match_exclusions AS e "
        "LEFT JOIN ERP.urunler AS u ON u.urun_id = e.product_id ORDER BY name, id"
    )


@router.put("/product-match-settings/{product_id}", response_model=ProductMatchSetting)
def set_product_match_setting(body: ProductMatchSetting, product_id: int = Path(gt=0)):
    if body.excluded:
        if not fetch_one(
            "SELECT urun_id FROM ERP.urunler WHERE urun_id = %s "
            "AND sil = 0 AND onay = 1 AND recete = 0",
            (product_id,),
        ):
            raise HTTPException(status_code=404, detail="Ürün bulunamadı.")
        execute_update(
            "INSERT INTO product_match_exclusions (product_id) VALUES (%s) "
            "ON DUPLICATE KEY UPDATE product_id = VALUES(product_id)",
            (product_id,),
        )
    else:
        execute_update("DELETE FROM product_match_exclusions WHERE product_id = %s", (product_id,))
    return body


@router.post("/match", response_model=dict[str, Any])
async def match_entity(
    field_type: str = Form(..., description="Entity tipi: tedarikci/hammadde/ambalaj"),
    text: str = Form(..., description="Eşleştirilecek ham metin"),
):
    """Tek bir entity alanı için eşleştirme yap.

    Args:
        field_type: tedarikci / hammadde / ambalaj
        text: Ham metin

    Returns:
        MatchResult JSON
    """
    try:
        etype = EntityType(field_type)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Geçersiz entity type: {field_type}")

    result = match_field(etype, text)
    return result.model_dump(mode="json")


# ---------------------------------------------------------------------------
# Review Queue
# ---------------------------------------------------------------------------


@router.get("/review", response_model=list[ReviewQueueItemOut])
async def list_review_queue(
    unresolved_only: bool = Query(True, description="Sadece çözülmemiş kayıtlar"),
    limit: int = Query(50, ge=1, le=500),
):
    """İnsan onay kuyruğunu listele.

    Args:
        unresolved_only: True ise sadece çözülmemiş kayıtlar
        limit: Maksimum sonuç sayısı

    Returns:
        Review kuyruğu listesi
    """
    if unresolved_only:
        rows = fetch_all(
            """SELECT rq.*, sm.raw_text, sm.llm_extraction_json
               FROM match_review_queue rq
               JOIN staging_messages sm ON rq.staging_message_id = sm.id
               WHERE rq.resolved_at IS NULL
               ORDER BY rq.id ASC LIMIT %s""",
            (limit,),
        )
    else:
        rows = fetch_all(
            """SELECT rq.*, sm.raw_text, sm.llm_extraction_json
               FROM match_review_queue rq
               JOIN staging_messages sm ON rq.staging_message_id = sm.id
               ORDER BY rq.id DESC LIMIT %s""",
            (limit,),
        )

    result = []
    for r in rows:
        item = ReviewQueueItemOut(
            id=r["id"],
            staging_message_id=r["staging_message_id"],
            field_type=r["field_type"],
            extracted_text=r.get("extracted_text"),
            candidate_matches_json=(
                json.loads(r["candidate_matches_json"])
                if r.get("candidate_matches_json") else None
            ),
            resolved_at=str(r["resolved_at"]) if r.get("resolved_at") else None,
            raw_text=r.get("raw_text"),
            llm_extraction_json=(
                json.loads(r["llm_extraction_json"])
                if r.get("llm_extraction_json") else None
            ),
        )
        result.append(item)
    return result


@router.post("/review/{queue_id}/resolve", response_model=dict[str, Any])
async def resolve_review_api(
    queue_id: int,
    action: str = Form(..., description="approve veya reject"),
    resolved_entity_id: Optional[int] = Form(
        None, description="Onaylanan entity ID (approve için zorunlu)",
    ),
    resolved_entity_name: Optional[str] = Form(
        None, description="Onaylanan entity adı (opsiyonel)",
    ),
):
    """Review kaydını çözümle (onayla/reddet).

    Onaylanırsa alias tablosuna kaydedilir ve ERP.fiyat_alma'ya yazılır.

    Args:
        queue_id: match_review_queue.id
        action: "approve" veya "reject"
        resolved_entity_id: Onaylanan entity ID (approve için zorunlu)
        resolved_entity_name: Onaylanan entity adı (opsiyonel, alias için)

    Returns:
        {"status": "ok", "action": ..., "erp_written": bool}
    """
    row = fetch_one("SELECT * FROM match_review_queue WHERE id = %s", (queue_id,))
    if not row:
        raise HTTPException(status_code=404, detail="Review kaydı bulunamadı")

    erp_written = False

    if action == "approve":
        if resolved_entity_id is None:
            raise HTTPException(status_code=400, detail="approve için resolved_entity_id zorunlu")

        execute_update(
            "UPDATE match_review_queue SET resolved_entity_id = %s, "
            "resolved_at = NOW(), resolved_by = 'api' WHERE id = %s",
            (resolved_entity_id, queue_id),
        )

        # ERP'ye yaz
        staging_id = row["staging_message_id"]
        staging = fetch_one(
            "SELECT llm_extraction_json, match_result_json, status "
            "FROM staging_messages WHERE id = %s",
            (staging_id,),
        )
        if staging and staging.get("llm_extraction_json") and staging.get("match_result_json"):
            try:
                extracted_dict = json.loads(staging["llm_extraction_json"])
                match_dict = json.loads(staging["match_result_json"])

                extracted = HammaddeMesaji(
                    durum=DurumTipi(extracted_dict.get("durum", "belirsiz")),
                    tedarikci_firma_raw=extracted_dict.get("tedarikci_firma_raw"),
                    alici_firma_raw=extracted_dict.get("alici_firma_raw"),
                    urun_raw=extracted_dict.get("urun_raw"),
                    marka=extracted_dict.get("marka"),
                    mensei=extracted_dict.get("mensei"),
                    fiyat=extracted_dict.get("fiyat"),
                    para_birimi=(
                        ParaBirimi(extracted_dict["para_birimi"])
                        if extracted_dict.get("para_birimi") else None
                    ),
                    birim=extracted_dict.get("birim", "kg"),
                    kdv_haric=extracted_dict.get("kdv_haric", True),
                    ambalaj_raw=extracted_dict.get("ambalaj_raw"),
                    ambalaj_kg=extracted_dict.get("ambalaj_kg"),
                    alinan_miktar=extracted_dict.get("alinan_miktar"),
                    alinan_adet=extracted_dict.get("alinan_adet"),
                    teslim_yeri=extracted_dict.get("teslim_yeri"),
                    odeme_sekli=extracted_dict.get("odeme_sekli"),
                    fiyat_gecerlilik_gun=extracted_dict.get("fiyat_gecerlilik_gun"),
                    musteri_adi_raw=extracted_dict.get("musteri_adi_raw"),
                )

                match_results = {}
                field_mapping = {
                    "tedarikci": EntityType.TEDARIKCI,
                    "hammadde": EntityType.HAMMADDE,
                    "ambalaj": EntityType.AMBALAJ,
                }
                for key, etype in field_mapping.items():
                    mr = match_dict.get(key)
                    if mr:
                        matched_id = (
                            resolved_entity_id
                            if key == row["field_type"]
                            else mr.get("matched_entity_id")
                        )
                        match_results[key] = MatchResult(
                            entity_type=etype,
                            extracted_text=mr.get("extracted_text", ""),
                            extracted_text_normalized=mr.get("extracted_text_normalized", ""),
                            action="auto_accept",
                            confidence=1.0,
                            matched_entity_id=matched_id,
                            matched_entity_name=mr.get("matched_entity_name"),
                        )

                erp_fid, stok_atlandi = write_to_erp_fiyat_alma(
                    extracted, match_results, staging_id,
                )
                execute_update(
                    "UPDATE staging_messages SET status = 'inserted' WHERE id = %s",
                    (staging_id,),
                )
                warning_suffix = (
                    "  ⛔ Miktar verisi olmadığı için giriş yapılamadı"
                    if stok_atlandi else ""
                )
                reply_text = (
                    f"✅ Onaylandı ve eklendi  id:#{erp_fid}{warning_suffix}"
                    if erp_fid is not None
                    else f"✅ Onaylandı ve eklendi  id:#{staging_id}{warning_suffix}"
                )
                reply_to_staging_message(staging_id, reply_text)
                erp_written = True
                logger.info(
                    "Review API onayı ERP'ye yazıldı: staging_id=%d fid=%s",
                    staging_id, erp_fid,
                )

            except Exception as exc:
                logger.exception("Review API ERP yazma hatası: staging_id=%d", staging_id)
                error_msg = str(exc)
                if "miktar/adet eksik" in error_msg:
                    reply_text = (
                        f"⛔ Miktar verisi olmadığı için giriş yapılamadı  id:#{staging_id}"
                    )
                    reply_to_staging_message(staging_id, reply_text)

    elif action == "reject":
        execute_update(
            "UPDATE match_review_queue SET resolved_entity_id = NULL, "
            "resolved_at = NOW(), resolved_by = 'api' WHERE id = %s",
            (queue_id,),
        )
    else:
        raise HTTPException(status_code=400, detail="Geçersiz action: approve veya reject olmalı")

    return {"status": "ok", "action": action, "erp_written": erp_written}


# ---------------------------------------------------------------------------
# Entity Aliases
# ---------------------------------------------------------------------------


@router.get("/aliases", response_model=list[dict[str, Any]])
async def list_aliases(
    entity_type: Optional[str] = Query(None, description="Filtre: tedarikci/hammadde/ambalaj"),
    limit: int = Query(100, ge=1, le=1000),
):
    """Entity alias tablosunu listele.

    Args:
        entity_type: İsteğe bağlı entity tipi filtresi
        limit: Maksimum sonuç sayısı

    Returns:
        Alias listesi
    """
    if entity_type:
        rows = fetch_all(
            "SELECT * FROM entity_aliases WHERE entity_type = %s ORDER BY id ASC LIMIT %s",
            (entity_type, limit),
        )
    else:
        rows = fetch_all(
            "SELECT * FROM entity_aliases ORDER BY id ASC LIMIT %s",
            (limit,),
        )
    return [
        {
            "id": r["id"],
            "entity_type": r["entity_type"],
            "alias_text_normalized": r["alias_text_normalized"],
            "entity_id": r["entity_id"],
            "created_at": str(r["created_at"]) if r.get("created_at") else None,
        }
        for r in rows
    ]


@router.post("/aliases", response_model=dict[str, Any])
async def create_alias(
    entity_type: str = Form(..., description="tedarikci/hammadde/ambalaj"),
    alias_text: str = Form(..., description="Alias metni (ham, normalize edilecek)"),
    entity_id: int = Form(..., description="Eşleşen entity ID"),
):
    """Yeni entity alias ekle.

    Args:
        entity_type: tedarikci / hammadde / ambalaj
        alias_text: Ham alias metni (otomatik normalize edilir)
        entity_id: Eşleşen entity ID

    Returns:
        {"status": "ok", "entity_type": ..., "alias_normalized": ..., "entity_id": ...}
    """
    try:
        etype = EntityType(entity_type)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Geçersiz entity_type: {entity_type}")

    alias_normalized = normalize(alias_text)
    save_alias(etype, alias_normalized, entity_id)
    return {
        "status": "ok",
        "entity_type": entity_type,
        "alias_normalized": alias_normalized,
        "entity_id": entity_id,
    }


# ---------------------------------------------------------------------------
# ERP Operations
# ---------------------------------------------------------------------------


@router.post("/erp/write", response_model=dict[str, Any])
async def write_to_erp_api(staging_id: int = Form(...)):
    """Bir staging mesajını ERP'ye yaz (manuel trigger).

    Sadece 'inserted' statüsünde olmayan ve gerekli eşleşmeleri tamam
    olan mesajlar için çalışır.

    Args:
        staging_id: staging_messages.id

    Returns:
        {"status": "ok"/"error", "erp_record_id": ...}
    """
    row = fetch_one(
        "SELECT llm_extraction_json, match_result_json, status "
        "FROM staging_messages WHERE id = %s",
        (staging_id,),
    )
    if not row:
        raise HTTPException(status_code=404, detail="Staging mesajı bulunamadı")

    if row["status"] == "inserted":
        return {"status": "skipped", "reason": "already inserted"}

    if not row.get("llm_extraction_json") or not row.get("match_result_json"):
        raise HTTPException(status_code=400, detail="LLM çıktısı veya eşleşme sonucu eksik")

    try:
        extracted_dict = json.loads(row["llm_extraction_json"])
        match_dict = json.loads(row["match_result_json"])

        extracted = HammaddeMesaji(
            durum=DurumTipi(extracted_dict.get("durum", "belirsiz")),
            tedarikci_firma_raw=extracted_dict.get("tedarikci_firma_raw"),
            alici_firma_raw=extracted_dict.get("alici_firma_raw"),
            urun_raw=extracted_dict.get("urun_raw"),
            marka=extracted_dict.get("marka"),
            mensei=extracted_dict.get("mensei"),
            fiyat=extracted_dict.get("fiyat"),
            para_birimi=(
                ParaBirimi(extracted_dict["para_birimi"])
                if extracted_dict.get("para_birimi") else None
            ),
            birim=extracted_dict.get("birim", "kg"),
            kdv_haric=extracted_dict.get("kdv_haric", True),
            ambalaj_raw=extracted_dict.get("ambalaj_raw"),
            ambalaj_kg=extracted_dict.get("ambalaj_kg"),
            teslim_yeri=extracted_dict.get("teslim_yeri"),
            odeme_sekli=extracted_dict.get("odeme_sekli"),
            fiyat_gecerlilik_gun=extracted_dict.get("fiyat_gecerlilik_gun"),
            musteri_adi_raw=extracted_dict.get("musteri_adi_raw"),
        )

        match_results = {}
        field_mapping = {
            "tedarikci": EntityType.TEDARIKCI,
            "hammadde": EntityType.HAMMADDE,
            "ambalaj": EntityType.AMBALAJ,
        }
        for key, etype in field_mapping.items():
            mr = match_dict.get(key)
            if mr:
                match_results[key] = MatchResult(
                    entity_type=etype,
                    extracted_text=mr.get("extracted_text", ""),
                    extracted_text_normalized=mr.get("extracted_text_normalized", ""),
                    action="auto_accept",
                    confidence=1.0,
                    matched_entity_id=mr.get("matched_entity_id"),
                    matched_entity_name=mr.get("matched_entity_name"),
                )

        local_id, erp_fid, stok_atlandi = write_to_erp(
            extracted, match_results, staging_id,
        )
        return {
            "status": "ok",
            "erp_record_id": local_id,
            "erp_fid": erp_fid,
            "stok_atlandi": stok_atlandi,
        }

    except Exception as exc:
        logger.exception("Manuel ERP yazma hatası: staging_id=%d", staging_id)
        return {"status": "error", "error": str(exc)}


# ---------------------------------------------------------------------------
# Fiyat Kayitlari (local DB)
# ---------------------------------------------------------------------------


@router.get("/fiyat-kayitlari", response_model=list[dict[str, Any]])
async def list_fiyat_kayitlari(
    limit: int = Query(50, ge=1, le=500),
    tedarikci_id: Optional[int] = Query(None),
    hammadde_id: Optional[int] = Query(None),
):
    """Local fiyat_kayitlari tablosunu listele.

    Args:
        limit: Maksimum sonuç sayısı
        tedarikci_id: İsteğe bağlı tedarikçi filtresi
        hammadde_id: İsteğe bağlı hammadde filtresi

    Returns:
        Fiyat kayıtları listesi
    """
    where_parts = []
    params: list[Any] = []

    if tedarikci_id is not None:
        where_parts.append("tedarikci_id = %s")
        params.append(tedarikci_id)
    if hammadde_id is not None:
        where_parts.append("hammadde_id = %s")
        params.append(hammadde_id)

    where_sql = " AND ".join(where_parts) if where_parts else "1=1"
    params.append(limit)

    rows = fetch_all(
        f"SELECT * FROM fiyat_kayitlari WHERE {where_sql} ORDER BY id DESC LIMIT %s",
        tuple(params),
    )
    return [
        {
            "id": r["id"],
            "tedarikci_id": r["tedarikci_id"],
            "hammadde_id": r["hammadde_id"],
            "ambalaj_id": r.get("ambalaj_id"),
            "fiyat": float(r["fiyat"]) if r.get("fiyat") else None,
            "para_birimi": r["para_birimi"],
            "durum": r["durum"],
            "created_at": str(r["created_at"]) if r.get("created_at") else None,
        }
        for r in rows
    ]


# ---------------------------------------------------------------------------
# Memory
# ---------------------------------------------------------------------------


@router.get("/memory/search", response_model=list[dict[str, Any]])
async def search_memory(
    q: str = Query(..., min_length=1, description="Arama sorgusu"),
    entity_type: Optional[str] = Query(None, description="İsteğe bağlı entity tipi filtresi"),
    limit: int = Query(20, ge=1, le=100),
):
    """mem0 belleğinde anlam benzerliğine göre ara.

    Args:
        q: Aranacak metin
        entity_type: İsteğe bağlı filtre (tedarikci/hammadde/ambalaj)
        limit: Maksimum sonuç sayısı

    Returns:
        Bellek sonuçları listesi
    """
    results = memory_store.search_similar(query=q, entity_type=entity_type, limit=limit)
    return results


@router.get("/memory", response_model=list[dict[str, Any]])
async def list_memory(
    entity_type: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
):
    """Tüm belleği listele.

    Args:
        entity_type: İsteğe bağlı entity tipi filtresi
        limit: Maksimum sonuç sayısı

    Returns:
        Bellek listesi
    """
    memories = memory_store.get_all_memories(entity_type=entity_type, limit=limit)
    return memories


# ---------------------------------------------------------------------------
# Evolution Settings (ayarlar sayfası için)
# ---------------------------------------------------------------------------


@router.get("/evolution/instances")
async def evolution_instances():
    """Evolution API'deki tüm instance'ları listele.

    `GET {evolution_url}/instance/fetchInstances` çağrısı yapar.

    Returns:
        [{"instanceName", "status", "owner", "profileName"}, ...]

    Raises:
        502: Evolution API'ye ulaşılamazsa veya yetki hatası.
    """
    instances = fetch_instances()
    return [
        {
            "instanceName": inst.get("instanceName", ""),
            "status": inst.get("status", ""),
            "owner": inst.get("owner", ""),
            "profileName": inst.get("profileName", ""),
        }
        for inst in instances
    ]


@router.get("/evolution/groups/{instance_name}")
async def evolution_groups(instance_name: str):
    """Bir instance'a ait WhatsApp gruplarını listele.

    `GET {evolution_url}/group/fetchAllGroups/{instance_name}` çağrısı yapar.

    Args:
        instance_name: Evolution'daki instance adı

    Returns:
        [{"groupJid", "subject", "groupOwner"}, ...]

    Raises:
        502: Evolution API'ye ulaşılamazsa.
    """
    groups = fetch_groups(instance_name)
    return [
        {
            "groupJid": g.get("groupJid", ""),
            "subject": g.get("subject", ""),
            "groupOwner": g.get("groupOwner", ""),
        }
        for g in groups
    ]


class EvolutionSettingsOut(BaseModel):
    instance_name: str | None = None
    group_jids: list[str] = []
    url: str = ""
    api_key_masked: str = ""


@router.get("/evolution/settings", response_model=EvolutionSettingsOut)
async def get_evolution_settings():
    """Kayıtlı Evolution ayarlarını döndür.

    API key maskelenir (son 4 karakter hariç).

    Returns:
        EvolutionSettingsOut: instance_name, group_jids, url, api_key_masked
    """
    from src.settings.service import settings_service

    api_key = settings_service.get_evolution_api_key()
    masked = api_key[-4:] if len(api_key) >= 4 else "****"

    return EvolutionSettingsOut(
        instance_name=settings_service.get_instance_name(),
        group_jids=settings_service.get_group_jids(),
        url=settings_service.get_evolution_url(),
        api_key_masked=masked,
    )


class EvolutionSettingsIn(BaseModel):
    instance_name: str
    group_jids: list[str] = []


@router.post("/evolution/settings")
async def set_evolution_settings(body: EvolutionSettingsIn):
    """Evolution ayarlarını kaydet.

    Sadece instance_name ve group_jids değiştirilebilir.
    url ve api_key yalnızca .env veya doğrudan DB'den değişir.

    Args:
        body.instance_name: Seçili instance adı
        body.group_jids: Seçili grup JID'leri listesi

    Returns:
        {"status": "ok", "instance_name": ..., "group_jids": ...}
    """
    from src.settings.service import settings_service

    settings_service.set_instance_name(body.instance_name)
    settings_service.set_group_jids(body.group_jids)

    logger.info(
        "Evolution ayarları kaydedildi: instance=%s groups=%d",
        body.instance_name, len(body.group_jids),
    )
    return {
        "status": "ok",
        "instance_name": body.instance_name,
        "group_jids": body.group_jids,
    }


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _serialize_staging(row: dict[str, Any]) -> StagingMessageOut:
    return StagingMessageOut(
        id=row["id"],
        source_message_id=row.get("source_message_id"),
        raw_text=row["raw_text"],
        status=row["status"],
        llm_extraction_json=(
            json.loads(row["llm_extraction_json"])
            if row.get("llm_extraction_json") else None
        ),
        match_result_json=(
            json.loads(row["match_result_json"])
            if row.get("match_result_json") else None
        ),
        erp_record_id=row.get("erp_record_id"),
        created_at=str(row["created_at"]) if row.get("created_at") else None,
    )
