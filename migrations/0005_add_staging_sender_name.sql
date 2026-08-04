-- Add sender_name + instance_id columns to staging_messages for tracking
-- who sent the message. sender_name stores the isim from ERP.wp_mesaj_hesaplar,
-- resolved via (1) participant JID -> phone number, or (2) instance UUID.
ALTER TABLE `staging_messages`
  ADD COLUMN `sender_name` VARCHAR(255) DEFAULT NULL
  AFTER `source_remote_jid`,
  ADD COLUMN `instance_id` VARCHAR(255) DEFAULT NULL
  AFTER `sender_name`;