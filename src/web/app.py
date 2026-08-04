"""Modül 1 (MVP): Web arayüzü ile mesaj alımı + pipeline tetikleme.

PRD §6 Seçenek C: Personel WhatsApp mesajını kopyalar, web formuna yapıştırır,
sistem otomatik işler. Ayrıca review kuyruğu sayfası da burada.
"""

import json
import logging
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, Form, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from jinja2 import Environment, FileSystemLoader, select_autoescape

from src.db.connection import execute_insert, execute_update, fetch_all, fetch_one
from src.erp.writer import write_to_erp_fiyat_alma
from src.extraction.schema import DurumTipi, HammaddeMesaji, ParaBirimi
from src.ingestion.evolution import is_evolution_enabled, reply_to_staging_message
from src.ingestion.evolution import router as evolution_router
from src.matching.db_loader import save_alias
from src.matching.models import EntityType, MatchResult
from src.matching.normalizer import normalize
from src.memory.store import memory_store
from src.pipeline import _process_staging_record
from src.web.api import router as api_router

logger = logging.getLogger(__name__)

app = FastAPI(title="Q-Pricing", version="0.1.0")

# API v1 — tüm backend işlemlerine programatik erişim (docs/api-docs.md)
app.include_router(api_router)

# Evolution API webhook receiver — config doluysa otomatik mount edilir.
if is_evolution_enabled():
    app.include_router(evolution_router)
    logger.info("Evolution API webhook receiver aktif: /evolution/webhook")
else:
    logger.info("Evolution API devre dışı (config dolu değil)")

BASE_DIR = Path(__file__).parent.resolve()
_jinja_env = Environment(
    loader=FileSystemLoader(str(BASE_DIR / "templates")),
    autoescape=select_autoescape(["html", "xml"]),
)


def _fromjson(value):
    """Jinja2 filter: JSON string -> Python objesi."""
    return json.loads(value) if isinstance(value, str) else value


_jinja_env.filters["fromjson"] = _fromjson


def _render(name: str, **context) -> str:
    """Jinja2 template render helper."""
    template = _jinja_env.get_template(name)
    return template.render(**context)


def _log_erp_lookup_result(
    entity_type: str, extracted_text: str,
    matched_entity_id: int | None, matched_entity_name: str | None,
) -> None:
    """ERP arama sonucunu logla."""
    if matched_entity_id:
        logger.info(
            "🔍 ERP eşleşme: %s | metin=%s -> ERP ID=%d (%s)",
            entity_type, extracted_text, matched_entity_id, matched_entity_name or "",
        )
    else:
        logger.warning(
            "🔍 ERP eşleşme YOK: %s | metin=%s",
            entity_type, extracted_text,
        )


def _enrich_staging_with_erp_info(staging_id: int) -> dict[str, Any] | None:
    """Staging mesajındaki match_result'tan ERP arama sonuçlarını logla ve detaylı bilgi döndür."""
    row = fetch_one(
        "SELECT llm_extraction_json, match_result_json FROM staging_messages WHERE id = %s",
        (staging_id,),
    )
    if not row:
        return None

    erp_info = {
        "staging_id": staging_id,
        "tedarikci": None, "hammadde": None, "ambalaj": None, "firma": None,
    }

    if row.get("match_result_json"):
        match_result = json.loads(row["match_result_json"])
        for entity_type in ("tedarikci", "hammadde", "ambalaj"):
            result = match_result.get(entity_type)
            if result:
                eid = result.get("matched_entity_id")
                ename = result.get("matched_entity_name")
                action = result.get("action")
                _log_erp_lookup_result(entity_type, result.get("extracted_text", ""), eid, ename)
                erp_info[entity_type] = {
                    "matched_entity_id": eid,
                    "matched_entity_name": ename,
                    "action": action,
                    "extracted_text": result.get("extracted_text"),
                }

                # ERP.fiyat_alma'da daha önce benzer kayıt var mı kontrol et
                t_id = match_result.get("tedarikci", {}).get("matched_entity_id")
                h_id = match_result.get("hammadde", {}).get("matched_entity_id")
                if t_id and h_id:
                    erp_row = fetch_one(
                        "SELECT fid FROM ERP.fiyat_alma "
                        "WHERE tedarikci = %s AND hammadde = %s "
                        "ORDER BY fid DESC LIMIT 1",
                        (t_id, h_id),
                    )
                    if erp_row:
                        logger.info("  → ERP.fiyat_alma'da zaten kayıt var: fid=%d", erp_row["fid"])
                    else:
                        logger.info("  → ERP.fiyat_alma'da henüz kayıt yok, yeni eklenecek")

    if row.get("llm_extraction_json"):
        extracted = json.loads(row["llm_extraction_json"])
        logger.info(
            "📋 LLM çıktısı: ürün=%s fiyat=%s %s tedarikçi=%s alıcı=%s müşteri=%s",
            extracted.get("urun_raw"),
            extracted.get("fiyat"),
            extracted.get("para_birimi"),
            extracted.get("tedarikci_firma_raw"),
            extracted.get("alici_firma_raw"),
            extracted.get("musteri_adi_raw"),
        )

        # Alıcı firma bilgisini de ERP.firma_isimleri'nden çek
        alici_raw = extracted.get("alici_firma_raw")
        if alici_raw:
            from src.matching.normalizer import normalize
            normalized = normalize(alici_raw)
            firma_row = fetch_one(
                "SELECT firma_isim_id, firma_isim, unvan "
                "FROM ERP.firma_isimleri "
                "WHERE (firma_isim IS NOT NULL AND firma_isim_id IS NOT NULL) "
                "AND (firma_isim = %s OR unvan = %s)",
                (alici_raw, alici_raw),
            )
            if not firma_row:
                firma_row = fetch_one(
                    "SELECT firma_isim_id, firma_isim, unvan "
                    "FROM ERP.firma_isimleri "
                    "WHERE (firma_isim IS NOT NULL AND firma_isim_id IS NOT NULL) "
                    "AND (firma_isim LIKE %s OR unvan LIKE %s)",
                    (f"%{alici_raw}%", f"%{alici_raw}%"),
                )
            # Türkçe karakter farkı (Ü→U, ü→u, İ→I, ...) ile normalize LIKE dene
            if not firma_row:
                normalized_like = f"%{normalized}%"
                firma_row = fetch_one(
                    "SELECT firma_isim_id, firma_isim, unvan "
                    "FROM ERP.firma_isimleri "
                    "WHERE (firma_isim IS NOT NULL AND firma_isim_id IS NOT NULL) "
                    "AND (LOWER(firma_isim) LIKE %s OR LOWER(unvan) LIKE %s)",
                    (normalized_like, normalized_like),
                )
            if firma_row:
                erp_info["firma"] = {
                    "matched_entity_id": firma_row["firma_isim_id"],
                    "matched_entity_name": firma_row["firma_isim"] or firma_row["unvan"],
                    "action": "auto_accept",
                    "extracted_text": alici_raw,
                }
                _log_erp_lookup_result(
                    "firma", alici_raw,
                    firma_row["firma_isim_id"],
                    firma_row["firma_isim"] or firma_row["unvan"],
                )
            else:
                logger.warning(
                    "🔍 ERP eşleşme YOK: firma | metin=%s (normalized=%s)",
                    alici_raw, normalized,
                )
                erp_info["firma"] = {
                    "matched_entity_id": None,
                    "matched_entity_name": None,
                    "action": "new_entity",
                    "extracted_text": alici_raw,
                }

    return erp_info


# =========================================================================
# Sayfalar
# =========================================================================


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    """Ana sayfa — mesaj girme formu + son işlemler özeti."""
    recent = fetch_all(
        "SELECT id, status, created_at FROM staging_messages "
        "ORDER BY id DESC LIMIT 20"
    )
    html = _render("index.html", recent=recent)
    return HTMLResponse(html)


@app.post("/messages")
async def create_message(raw_text: str = Form(...)):
    """Yeni mesaj ekle, pipeline'ı tetikle ve ERP arama sonuçlarını logla.

    Web formu WhatsApp'tan değil, kullanıcıdan geldiği için reply gönderilmez.
    """
    staging_id = execute_insert(
        "INSERT INTO staging_messages (raw_text, status) VALUES (%s, 'pending')",
        (raw_text,),
    )
    logger.info("📥 Yeni mesaj eklendi: staging_id=%d", staging_id)

    # Pipeline'ı çalıştır (WhatsApp reply yok; web kullanıcısı zaten /messages/{id}'de)
    _process_staging_record({"id": staging_id, "raw_text": raw_text})

    # Pipeline sonrası ERP arama sonuçlarını logla
    logger.info("🔎 Pipeline sonrası ERP arama sonuçları:")
    _enrich_staging_with_erp_info(staging_id)

    # Son durumu kontrol et
    row = fetch_one(
        "SELECT status, erp_record_id FROM staging_messages WHERE id = %s",
        (staging_id,),
    )
    if row:
        logger.info(
            "✅ Mesaj işleme tamam: staging_id=%d status=%s erp_record_id=%s",
            staging_id, row["status"], row["erp_record_id"],
        )

    return RedirectResponse(url=f"/messages/{staging_id}", status_code=303)


@app.get("/messages/{message_id}", response_class=HTMLResponse)
async def message_detail(request: Request, message_id: int):
    """Tek mesajın detay sayfası + ERP arama bilgisi."""
    row = fetch_one(
        "SELECT * FROM staging_messages WHERE id = %s", (message_id,)
    )
    if not row:
        return HTMLResponse("Mesaj bulunamadı", status_code=404)

    extracted = None
    if row.get("llm_extraction_json"):
        extracted = json.loads(row["llm_extraction_json"])

    match_result = None
    if row.get("match_result_json"):
        match_result = json.loads(row["match_result_json"])

    # ERP eşleşme detaylarını hazırla
    erp_details = None
    if match_result:
        erp_details = {}
        for entity_type in ("tedarikci", "hammadde", "ambalaj"):
            result = match_result.get(entity_type)
            if result and result.get("matched_entity_id"):
                eid = result["matched_entity_id"]
                ename = result.get("matched_entity_name", "")
                action = result.get("action", "")
                erp_details[entity_type] = {
                    "erp_id": eid,
                    "erp_name": ename,
                    "action": action,
                }

    # Alıcı firma bilgisini ayrıca ERP.firma_isimleri'nden çek
    firma_info = None
    if extracted and extracted.get("alici_firma_raw"):
        alici_raw = extracted["alici_firma_raw"]
        firma_row = fetch_one(
            "SELECT firma_isim_id, firma_isim, unvan "
            "FROM ERP.firma_isimleri "
            "WHERE (firma_isim IS NOT NULL AND firma_isim_id IS NOT NULL) "
            "AND (firma_isim = %s OR unvan = %s OR firma_isim LIKE %s OR unvan LIKE %s)",
            (alici_raw, alici_raw, f"%{alici_raw}%", f"%{alici_raw}%"),
        )
        if firma_row:
            firma_info = {
                "erp_id": firma_row["firma_isim_id"],
                "erp_name": firma_row["firma_isim"] or firma_row["unvan"],
                "action": "auto_accept",
                "extracted_text": alici_raw,
            }
        else:
            firma_info = {
                "erp_id": None,
                "erp_name": None,
                "action": "new_entity",
                "extracted_text": alici_raw,
            }

    html = _render(
        "message_detail.html",
        msg=row,
        extracted=extracted,
        match_result=match_result,
        erp_details=erp_details,
        firma_info=firma_info,
    )
    return HTMLResponse(html)


@app.get("/review", response_class=HTMLResponse)
async def review_queue(request: Request):
    """İnsan onay kuyruğu sayfası."""
    queue = fetch_all(
        """SELECT rq.*, sm.raw_text, sm.llm_extraction_json
           FROM match_review_queue rq
           JOIN staging_messages sm ON rq.staging_message_id = sm.id
           WHERE rq.resolved_at IS NULL
           ORDER BY rq.id ASC"""
    )
    html = _render("review.html", queue=queue)
    return HTMLResponse(html)


@app.post("/review/{queue_id}/resolve")
async def resolve_review(
    queue_id: int,
    action: str = Form(...),
    resolved_entity_id: Optional[int] = Form(None),
):
    """Review kaydını çözümle (onayla/reddet) + onaylanırsa ERP'ye de yaz."""
    row = fetch_one(
        "SELECT * FROM match_review_queue WHERE id = %s", (queue_id,)
    )
    if not row:
        return HTMLResponse("Kayıt bulunamadı", status_code=404)

    if action == "approve" and resolved_entity_id:
        execute_update(
            "UPDATE match_review_queue SET resolved_entity_id = %s, "
            "resolved_at = NOW(), resolved_by = 'webui' WHERE id = %s",
            (resolved_entity_id, queue_id),
        )
        logger.info(
            "✅ Review onaylandı: queue_id=%d entity_id=%d",
            queue_id, resolved_entity_id,
        )

        # Kalıcı önbellek: onaylanan metin → entity_id eşleşmesini alias tablosuna
        # kaydet. Aynı metin yeni mesajda geldiğinde fuzzy/LLM adımlarını atlayıp
        # anında AUTO_ACCEPT olur; review kuyruğuna tekrar düşmez.
        alias_normalized = normalize(row["extracted_text"] or "")
        try:
            save_alias(
                entity_type=EntityType(row["field_type"]),
                alias_normalized=alias_normalized,
                entity_id=resolved_entity_id,
            )
        except Exception:
            logger.exception(
                "Alias kaydı başarısız (review onayı): queue_id=%d", queue_id,
            )

        # ERP'ye yazma denemesi: staging mesajını ve match_result'ı al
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

                # extracted -> HammaddeMesaji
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
                        if extracted_dict.get("para_birimi")
                        else None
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

                # match_results -> MatchResult dict
                match_results = {}
                field_mapping = {
                    "tedarikci": EntityType.TEDARIKCI,
                    "hammadde": EntityType.HAMMADDE,
                    "ambalaj": EntityType.AMBALAJ,
                }
                for key, etype in field_mapping.items():
                    mr = match_dict.get(key)
                    if mr:
                        # Onaylanan entity_id'yi güncelle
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

                # ERP.fiyat_alma'ya yaz
                erp_fid, stok_atlandi = write_to_erp_fiyat_alma(
                    extracted, match_results, staging_id,
                )
                logger.info(
                    "✅ Review onayı sonrası ERP.fiyat_alma'ya yazıldı: "
                    "staging_id=%d fid=%s",
                    staging_id, erp_fid,
                )

                # staging status'u güncelle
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

            except Exception as exc:
                logger.exception(
                    "Review onayı ERP yazma hatası: staging_id=%d queue_id=%d",
                    staging_id, queue_id,
                )
                error_msg = str(exc)
                if "miktar/adet eksik" in error_msg:
                    reply_text = (
                        f"⛔ Miktar verisi olmadığı için giriş yapılamadı  id:#{staging_id}"
                    )
                    reply_to_staging_message(staging_id, reply_text)

    elif action == "reject":
        execute_update(
            "UPDATE match_review_queue SET resolved_entity_id = NULL, "
            "resolved_at = NOW(), resolved_by = 'webui' WHERE id = %s",
            (queue_id,),
        )
        logger.info("❌ Review reddedildi: queue_id=%d", queue_id)

    return RedirectResponse(url="/review", status_code=303)


# =========================================================================
# AJAX Entity Search API (onay kuyruğu için)
# =========================================================================


# ERP tablo arama eşlemesi: field_type -> (table, id_column, name_column(s), filter)
# name_column virgülle ayrılmış birden çok kolon olabilir (OR ile aranır).
_ENTITY_SEARCH_MAP = {
    "tedarikci": ("ERP.tedarikciler", "tid", "firma_adi", "AND sil = 0"),
    "hammadde": ("ERP.urunler", "urun_id", "isim", "AND sil = 0 AND onay = 1 AND recete = 0"),
    "ambalaj": ("ERP.ambalajlar", "ambalaj_id", "isim", ""),
    "firma": (
        "ERP.firma_isimleri", "firma_isim_id",
        "firma_isim,unvan", "AND firma_isim_id IS NOT NULL",
    ),
}


@app.get("/api/entities/search", response_class=JSONResponse)
async def search_entities(
    field_type: str = Query(...),
    q: str = Query(..., min_length=1),
    limit: int = Query(10, ge=1, le=50),
):
    """AJAX entity search: field_type'e göre ERP tablosunda LIKE ile ara.

    Args:
        field_type: tedarikci / hammadde / ambalaj / firma
        q: aranan metin
        limit: maksimum sonuç sayısı

    Returns:
        JSON list: [{id, name}, ...]
    """
    table_info = _ENTITY_SEARCH_MAP.get(field_type)
    if not table_info:
        return JSONResponse({"error": f"Geçersiz field_type: {field_type}"}, status_code=400)

    full_table, id_col, name_cols, extra_filter = table_info
    like_pattern = f"%{q}%"

    # Birden çok isim kolonu varsa OR ile ara
    name_conditions = [f"{c} LIKE %s" for c in name_cols.split(",")]
    where_clause = " OR ".join(name_conditions)
    params = tuple([like_pattern] * len(name_cols.split(",")))

    rows = fetch_all(
        f"SELECT {id_col} AS id, {name_cols.split(',')[0]} AS name FROM {full_table} "
        f"WHERE ({where_clause}) {extra_filter} ORDER BY name ASC LIMIT %s",
        params + (limit,),
    )

    # Türkçe karakter farkı nedeniyle sonuç bulunamadıysa,
    # normalize edilmiş sorgu (Ü→U, ü→u, İ→I, ı→i, ...) ile tekrar dene
    if not rows:
        normalized_q = normalize(q)
        if normalized_q != q.lower():
            like_pattern_norm = f"%{normalized_q}%"
            conditions_norm = [f"{c} LIKE %s" for c in name_cols.split(",")]
            rows = fetch_all(
                f"SELECT {id_col} AS id, {name_cols.split(',')[0]} AS name FROM {full_table} "
                f"WHERE ({' OR '.join(conditions_norm)}) {extra_filter} ORDER BY name ASC LIMIT %s",
                tuple([like_pattern_norm] * len(name_cols.split(","))) + (limit,),
            )

    return [{"id": r["id"], "name": r["name"]} for r in rows]


# =========================================================================
# Bellek Sayfası
# =========================================================================


@app.get("/settings", response_class=HTMLResponse)
async def settings_page():
    """Evolution API ayarlar sayfası."""
    html = _render("settings.html")
    return HTMLResponse(html)


@app.get("/memory", response_class=HTMLResponse)
async def memory_page(request: Request, q: Optional[str] = None):
    """Bellek arama ve listeleme sayfası."""
    results = []
    all_memories = []

    if q:
        results = memory_store.search_similar(q, limit=20)
    else:
        all_memories = memory_store.get_all_memories(limit=50)

    html = _render(
        "memory.html",
        query=q or "",
        results=results,
        all_memories=all_memories,
    )
    return HTMLResponse(html)


# =========================================================================
# Çalıştırma
# =========================================================================


def main():
    import uvicorn
    uvicorn.run("src.web.app:app", host="0.0.0.0", port=8000, reload=True)


if __name__ == "__main__":
    main()
