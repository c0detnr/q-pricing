-- Migration 0003: WhatsApp reply için kaynak sohbet JID'sini sakla
-- İleri tarih: 2026-08-03

ALTER TABLE staging_messages
    ADD COLUMN source_remote_jid VARCHAR(255) NULL AFTER source_message_id;
