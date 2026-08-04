"""Agent veya operatör için staging kaydına WhatsApp reply CLI'si."""

import argparse

from src.ingestion.evolution import reply_to_staging_message


def main() -> int:
    """CLI argümanlarını okuyup staging kaydının WhatsApp mesajına reply at."""
    parser = argparse.ArgumentParser(
        description="Bir staging kaydının kaynak WhatsApp mesajına reply gönder.",
    )
    parser.add_argument("staging_id", type=int, help="staging_messages.id")
    parser.add_argument("text", help="Gönderilecek reply metni")
    args = parser.parse_args()

    if reply_to_staging_message(args.staging_id, args.text):
        print("reply sent")
        return 0

    print("reply not sent")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
