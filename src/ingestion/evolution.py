"""Evolution API webhook alıcısı.

Evolution API, WhatsApp instance'ından yeni mesaj geldiğinde
`MESSAGES_UPSERT` event'ini yapılandırılmış `Webhook URL`'e POST'lar.
Bu modül:

- Webhook payload'unu parse eder.
- Sadece dinlemek istediğimiz grup(lar) için filtre uygular.
- Mesaj metnini `staging_messages` tablosuna yazar (`source_message_id` unique).
- Mevcut pipeline'ı tetikler (ön filtre → LLM → ERP).

Webhook payload şeması (Evolution):
{
  "event": "messages.upsert",
  "instance": "<instance>",
  "data": {
    "key": {"remoteJid": "120363...@g.us", "fromMe": false, "id": "BAE5..."},
    "pushName": "Gönderici Adı",
    "message": {"conversation": "..."}  // ya da extendedTextMessage, vb.
    "messageType": "conversation" | "extendedTextMessage" | ...
    "messageTimestamp": 1703001234
  },
  "sender": "120363...@g.us",
  "server_url": "...",
  "apikey": "<instance api key>"
}
"""

import json
import logging
from typing import Any

import httpx
from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from pydantic import BaseModel, Field

from src.db.config import settings as env_settings
from src.db.connection import execute_insert, fetch_one
from src.pipeline import ProcessOutcome, _process_staging_record, _send_outcome_reply
from src.settings.service import settings_service

logger = logging.getLogger(__name__)

router = APIRouter()


# ---------------------------------------------------------------------------
# Gönderen adı çözümleme (ERP.wp_mesaj_hesaplar)
# ---------------------------------------------------------------------------


def _extract_phone_from_jid(jid: str) -> str | None:
    """WhatsApp JID'den telefon numarasını çıkar.

    Örnekler:
      905437443802@s.whatsapp.net  -> 905437443802
      905437443802@s.whatsapp.net/123456 -> 905437443802
      120363039847466139@g.us       -> None (grup JID'si, bireysel değil)
    """
    if not jid:
        return None
    # Bireysel JID: numara@s.whatsapp.net veya numara@s.whatsapp.net/device
    if "s.whatsapp.net" not in jid:
        return None
    return jid.split("@")[0]


def _lookup_sender_name(
    participant_jid: str | None, instance_id: str | None = None,
) -> str | None:
    """Gönderenin adını ERP.wp_mesaj_hesaplar tablosundan bul.

    İki yöntem dener:
      1. participant JID'den telefon numarası çıkar -> number ile eşle
      2. instance_id ile eşle (fromMe mesajlarda participant boş olur)

    Returns:
        isim değeri (ör. "SATIŞ OĞUZHAN 5589") veya None.
    """
    if participant_jid:
        phone = _extract_phone_from_jid(participant_jid)
        if phone:
            try:
                row = fetch_one(
                    "SELECT isim FROM ERP.wp_mesaj_hesaplar "
                    "WHERE number = %s LIMIT 1",
                    (phone,),
                )
                if row and row.get("isim"):
                    return row["isim"]
            except Exception:
                logger.warning(
                    "wp_mesaj_hesaplar sorgu hatası (number): %s", phone,
                )

    if instance_id:
        try:
            row = fetch_one(
                "SELECT isim FROM ERP.wp_mesaj_hesaplar "
                "WHERE instance_id = %s LIMIT 1",
                (instance_id,),
            )
            if row and row.get("isim"):
                return row["isim"]
        except Exception:
            logger.warning(
                "wp_mesaj_hesaplar sorgu hatası (instance): %s", instance_id,
            )

    return None


_OUTBOUND_NOTIFICATION_PREFIXES = (
    "✅ Eklendi",
    "✅ Onaylandı ve eklendi",
    "🟡 Onay gerekiyor",
    "⛔ Eklenemedi",
)


# ---------------------------------------------------------------------------
# Pydantic modelleri
# ---------------------------------------------------------------------------


class WebhookKey(BaseModel):
    remoteJid: str  # noqa: N815 (Evolution API şeması)
    fromMe: bool = False  # noqa: N815
    id: str | None = None
    participant: str | None = None  # noqa: N815


class WebhookData(BaseModel):
    key: WebhookKey
    pushName: str | None = None  # noqa: N815
    message: dict[str, Any] = Field(default_factory=dict)
    messageType: str | None = None  # noqa: N815
    messageTimestamp: int | None = None  # noqa: N815


class EvolutionWebhookPayload(BaseModel):
    event: str
    instance: str | None = None
    data: WebhookData
    sender: str | None = None
    server_url: str | None = None
    apikey: str | None = None


# ---------------------------------------------------------------------------
# Mesaj metni çıkarma
# ---------------------------------------------------------------------------


def _extract_text_from_message(message: Any) -> str:
    """Evolution payload'ındaki `message` alanından okunabilir metni çıkar.

    Desteklenen formatlar:
      - conversation           -> message.conversation
      - extendedTextMessage    -> message.extendedTextMessage.text
      - imageMessage           -> message.imageMessage.caption
      - videoMessage           -> message.videoMessage.caption
      - documentMessage        -> message.documentMessage.caption
    """
    if not isinstance(message, dict):
        return ""

    if "conversation" in message and isinstance(message["conversation"], str):
        return message["conversation"]

    ext = message.get("extendedTextMessage")
    if isinstance(ext, dict) and isinstance(ext.get("text"), str):
        return ext["text"]

    for media_key in ("imageMessage", "videoMessage", "documentMessage"):
        media = message.get(media_key)
        if isinstance(media, dict) and isinstance(media.get("caption"), str):
            return media["caption"]

    return ""


def _is_outbound_notification(text: str) -> bool:
    """Uygulamanın kendi ürettiği WhatsApp durum bildirimini tanı."""
    normalized = text.lstrip()
    return normalized.startswith(_OUTBOUND_NOTIFICATION_PREFIXES)


# ---------------------------------------------------------------------------
# Konfigürasyon doğrulama
# ---------------------------------------------------------------------------


def _allowed_group_jids() -> set[str]:
    """İzinli grup JID'leri. Settings'ten, yoksa .env'den (virgülle ayrılmış)."""
    return set(settings_service.get_group_jids())


def _verify_secret(request: Request) -> None:
    """Webhook secret header doğrulaması (opsiyonel).

    `EVOLUTION_WEBHOOK_SECRET` tanımlıysa header'da eşleşme arar.
    Aksi halde doğrulama atlanır (development kolaylığı).
    """
    expected = env_settings.evolution_webhook_secret.strip()
    if not expected:
        return
    received = request.headers.get("x-webhook-secret", "")
    if received != expected:
        logger.warning("Evolution webhook secret uyuşmuyor")
        raise HTTPException(status_code=401, detail="invalid secret")


# ---------------------------------------------------------------------------
# Idempotent kayıt
# ---------------------------------------------------------------------------


def _staging_idempotent_insert(
    source_message_id: str, raw_text: str,
    source_remote_jid: str | None = None,
    sender_name: str | None = None,
    instance_id: str | None = None,
) -> tuple[int, bool]:
    """Mesajı staging'e yaz. source_message_id zaten varsa o satırı döndür.

    Race condition: aynı anda iki webhook aynı mesajı insert etmeye çalışırsa
    MySQL `UNIQUE` kısıtı patlar; burada hatayı yutuyoruz ve mevcut satırı
    geri getiriyoruz.

    Returns:
        (staging_id, is_new)  is_new=True ise yeni satır eklendi.
    """
    try:
        new_id = execute_insert(
            "INSERT INTO staging_messages "
            "(source_message_id, source_remote_jid, instance_id, sender_name, "
            "raw_text, status) "
            "VALUES (%s, %s, %s, %s, %s, 'pending')",
            (source_message_id, source_remote_jid, instance_id, sender_name, raw_text),
        )
        return new_id, True
    except Exception:  # mysql.connector.IntegrityError
        logger.debug("Duplicate source_message_id=%s, mevcut satır okunuyor", source_message_id)
        row = fetch_one(
            "SELECT id FROM staging_messages WHERE source_message_id = %s "
            "ORDER BY id ASC LIMIT 1",
            (source_message_id,),
        )
        if not row:
            logger.exception(
                "Beklenmeyen duplicate sonrası satır bulunamadı: %s",
                source_message_id,
            )
            raise
        return row["id"], False


def _run_pipeline(
    staging_id: int,
    raw_text: str,
    remote_jid: str | None = None,
    source_message_id: str | None = None,
    sender_name: str | None = None,
) -> None:
    """Arka planda pipeline'ı çalıştır (webhook'u bloklamamak için).

    remote_jid + source_message_id dolu ise sonuca göre WhatsApp grubuna reply yazar.
    """
    try:
        outcome = _process_staging_record(
            {"id": staging_id, "raw_text": raw_text, "sender_name": sender_name}
        )
        if not isinstance(outcome, ProcessOutcome):
            logger.error(
                "Pipeline geçersiz sonuç döndürdü, reply atlandı: "
                "staging_id=%d outcome_type=%s",
                staging_id,
                type(outcome).__name__,
            )
            return
        if remote_jid and source_message_id:
            _send_outcome_reply(
                outcome, remote_jid, source_message_id, source_message_text=raw_text,
            )
    except Exception:
        logger.exception("Arka plan pipeline hatası: staging_id=%d", staging_id)


# ---------------------------------------------------------------------------
# Endpoint
# ---------------------------------------------------------------------------


@router.post("/evolution/webhook")
async def receive_evolution_webhook(
    request: Request,
    background: BackgroundTasks,
) -> dict[str, Any]:
    """Evolution API webhook receiver.

    Evolution tarafı bu adrese POST atar. Akış:
    1. Secret doğrula (opsiyonel)
    2. Payload parse -> group JID filtresi
    3. Mesaj metnini çıkar
    4. staging_messages'e yaz (idempotent)
    5. Pipeline'ı arka planda çalıştır
    """
    _verify_secret(request)

    # Ham body al -> JSON parse et (Pydantic model_validate için sözlük gerekli)
    try:
        raw_body = await request.body()
        body = json.loads(raw_body) if raw_body else {}
    except json.JSONDecodeError:
        logger.warning("Evolution webhook: JSON parse hatası")
        raise HTTPException(status_code=400, detail="invalid json")

    try:
        payload = EvolutionWebhookPayload.model_validate(body)
    except Exception as exc:
        logger.warning("Evolution webhook payload şeması geçersiz: %s", exc)
        raise HTTPException(status_code=400, detail="payload schema mismatch") from exc

    # Sadece MESSAGES_UPSERT eventini işle
    if payload.event != "messages.upsert":
        logger.debug("Evolution webhook: yoksayılan event=%s", payload.event)
        return {"status": "ignored", "reason": "event not handled", "event": payload.event}

    # Grup filtresi (kullanıcının fromMe fiyat mesajları kabul edilir; uygulamanın
    # kendi durum reply'ları aşağıda ayrıca elenir).
    logger.debug(
        "Evolution webhook: event=%s remoteJid=%s fromMe=%s",
        payload.event,
        payload.data.key.remoteJid,
        payload.data.key.fromMe,
    )
    remote_jid = payload.data.key.remoteJid
    allowed = _allowed_group_jids()
    if allowed and remote_jid not in allowed:
        logger.debug("Evolution webhook: grup JID filtre dışı: %s", remote_jid)
        return {"status": "ignored", "reason": "group not allowed", "remoteJid": remote_jid}

    # Mesaj metnini çıkar
    text = _extract_text_from_message(payload.data.message)
    if not text.strip():
        return {"status": "ignored", "reason": "empty text"}
    if payload.data.key.fromMe and _is_outbound_notification(text):
        logger.debug(
            "Evolution webhook: uygulama bildirimi yoksayıldı remoteJid=%s",
            remote_jid,
        )
        return {"status": "ignored", "reason": "outbound notification"}

    # Mesaj ID'si: Evolution key.id yoksa timestamp+remoteJid'den deterministik üret
    source_id = payload.data.key.id or f"{remote_jid}:{payload.data.messageTimestamp}"

    # Gönderen adı: önce participant JID'den dene, olmazsa instance_id ile eşle
    # participant = mesajı yazan kişinin bireysel JID'si (grup mesajlarında)
    # instance = Evolution instance UUID'si (fromMe mesajlarda participant boş olur)
    sender_name = _lookup_sender_name(
        payload.data.key.participant, payload.instance,
    )

    # Idempotent insert (instance_id'yi de kaydet)
    staging_id, is_new = _staging_idempotent_insert(
        source_id, text, remote_jid,
        sender_name=sender_name, instance_id=payload.instance,
    )
    logger.info(
        "📨 Evolution mesajı staging'e yazıldı: staging_id=%d source_id=%s remoteJid=%s "
        "pushName=%s sender_name=%s is_new=%s",
        staging_id,
        source_id,
        remote_jid,
        payload.data.pushName,
        sender_name,
        is_new,
    )

    # Yeni kayıt ise pipeline'ı arka planda çalıştır (eski ise zaten işlenmiş)
    if is_new:
        background.add_task(
            _run_pipeline, staging_id, text, remote_jid, payload.data.key.id, sender_name,
        )

    return {
        "status": "accepted",
        "staging_id": staging_id,
        "is_new": is_new,
        "remoteJid": remote_jid,
        "messageType": payload.data.messageType,
    }


def is_evolution_enabled() -> bool:
    """Evolution webhook endpoint'leri uvicorn'da mount edilmeli mi?

    Settings tablosu .env değerlerini override eder; ikisi de boşsa devre dışıdır.
    """
    return bool(env_settings.evolution_enabled and settings_service.is_evolution_enabled())


def _send_whatsapp_reply(
    remote_jid: str,
    text: str,
    source_message_id: str | None = None,
    source_message_text: str | None = None,
    timeout: int = 15,
) -> bool:
    """Evolution API üzerinden WhatsApp mesajı gönder.

    Evolution v2 send-text endpoint'i:
        POST {base_url}/message/sendText/{instance}
        Headers: apikey: <instance api key>
        Body: {
            "number":  "<remoteJid>",
            "text":    "...",
            "quoted":  { "message": { "conversation": "<orijinal mesaj metni>" },
                          "key": { "remoteJid": "...", "fromMe": false, "id": "<msg-id>" } }
        }

    Args:
        remote_jid: Mesajın gönderileceği grup/kişi (örn. "120363..@g.us").
        text: Gönderilecek metin.
        source_message_id: Reply olarak bağlanacak mesajın key.id değeri (opsiyonel).
        source_message_text: Quote içinde gösterilecek orijinal mesaj metni.
        timeout: İstek zaman aşımı (saniye).

    Returns:
        True başarı, False hata (loglanır, exception fırlatmaz).
    """
    if not is_evolution_enabled():
        logger.debug("Evolution devre dışı, reply gönderilmedi: %s", text[:60])
        return False

    base_url = settings_service.get_evolution_url().rstrip("/")
    instance_name = settings_service.get_instance_name()
    endpoint = f"{base_url}/message/sendText/{instance_name}"

    payload: dict[str, Any] = {"number": remote_jid, "text": text}

    # Context7 Evolution API v2 şeması: quoted.key.id + gerçek conversation metni.
    if source_message_id and source_message_text:
        payload["quoted"] = {
            "key": {"id": source_message_id},
            "message": {"conversation": source_message_text},
        }

    headers = {
        "apikey": settings_service.get_evolution_api_key(),
        "Content-Type": "application/json",
    }

    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.post(endpoint, json=payload, headers=headers)
        if resp.status_code >= 400:
            logger.warning(
                "Evolution reply başarısız: status=%d body=%s",
                resp.status_code,
                resp.text[:500],
            )
            return False
        logger.info(
            "Evolution reply gönderildi: remoteJid=%s msg_id=%s text=%r",
            remote_jid,
            source_message_id,
            text[:80],
        )
        return True
    except httpx.HTTPError as exc:
        logger.warning("Evolution reply hatası: %s", exc)
        return False


def reply_to_staging_message(staging_id: int, text: str) -> bool:
    """Staging kaydının kaynak WhatsApp mesajına reply gönder."""
    staging = fetch_one(
        "SELECT source_remote_jid, source_message_id, raw_text "
        "FROM staging_messages WHERE id = %s",
        (staging_id,),
    )
    if not staging or not staging.get("source_remote_jid"):
        logger.info("WhatsApp kaynağı yok, reply atlandı: staging_id=%d", staging_id)
        return False

    return _send_whatsapp_reply(
        staging["source_remote_jid"],
        text,
        staging.get("source_message_id"),
        staging.get("raw_text"),
    )


# ---------------------------------------------------------------------------
# Evolution API listeleme (ayarlar sayfası için)
# ---------------------------------------------------------------------------


def fetch_instances() -> list[dict[str, Any]]:
    """Evolution API'den tüm instance'ları listele.

    `GET {url}/instance/fetchInstances` — apikey header ile.
    Global API key tüm instance'ları, instance key yalnızca kendisini döndürür.

    Returns:
        [{"instanceName", "status", "owner", ...}]  boş liste olabilir.

    Raises:
        HTTPException(502): Evolution'a ulaşılamadı veya yetki hatası.
    """
    base_url = settings_service.get_evolution_url().rstrip("/")
    endpoint = f"{base_url}/instance/fetchInstances"
    headers = {"apikey": settings_service.get_evolution_api_key()}

    try:
        with httpx.Client(timeout=15) as client:
            resp = client.get(endpoint, headers=headers)
    except httpx.HTTPError as exc:
        logger.warning("Evolution instance listesi alınamadı: %s", exc)
        raise HTTPException(status_code=502, detail=f"Evolution API'ye ulaşılamadı: {exc}")

    if resp.status_code == 401 or resp.status_code == 403:
        raise HTTPException(
            status_code=502,
            detail="API key yetkisiz (global key gerekli olabilir)",
        )
    if resp.status_code >= 400:
        raise HTTPException(status_code=502, detail=f"Evolution hata: {resp.status_code}")

    try:
        data = resp.json()
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="Evolution geçersiz yanıt") from exc

    if isinstance(data, dict):
        data = data.get("instances", []) or []
    return [item.get("instance", item) for item in data]


def fetch_groups(instance_name: str) -> list[dict[str, Any]]:
    """Evolution API'den bir instance'a ait grupları listele.

    `GET {url}/group/fetchAllGroups/{instance}` — apikey header ile.

    Returns:
        [{"groupJid", "subject", ...}]  boş liste olabilir.

    Raises:
        HTTPException(502): Evolution'a ulaşılamadı veya yetki hatası.
    """
    base_url = settings_service.get_evolution_url().rstrip("/")
    endpoint = f"{base_url}/group/fetchAllGroups/{instance_name}"
    headers = {"apikey": settings_service.get_evolution_api_key()}

    try:
        with httpx.Client(timeout=15) as client:
            resp = client.get(endpoint, headers=headers)
    except httpx.HTTPError as exc:
        logger.warning("Evolution grup listesi alınamadı: %s", exc)
        raise HTTPException(status_code=502, detail=f"Evolution API'ye ulaşılamadı: {exc}")

    if resp.status_code in (401, 403):
        raise HTTPException(status_code=502, detail="API key yetkisiz")
    if resp.status_code >= 400:
        raise HTTPException(status_code=502, detail=f"Evolution hata: {resp.status_code}")

    try:
        data = resp.json()
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="Evolution geçersiz yanıt") from exc

    if isinstance(data, dict):
        data = data.get("groups", []) or []
    return list(data)
