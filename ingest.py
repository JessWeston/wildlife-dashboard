import email
import html
import imaplib
import logging
import os
import re
import time
from datetime import datetime, timedelta
from email.header import decode_header
from email.utils import parsedate_to_datetime
from pathlib import Path
from time import sleep

import requests
from dotenv import load_dotenv

from db import IMAGES_DIR, get_conn, init_db

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger(__name__)

GMAIL_USER = os.getenv("GMAIL_USER", "")
GMAIL_APP_PASSWORD = os.getenv("GMAIL_APP_PASSWORD", "")
IMAP_HOST = os.getenv("IMAP_HOST", "imap.gmail.com")
IMAP_PORT = int(os.getenv("IMAP_PORT", "993"))
SENDER_FILTER = os.getenv("SENDER_FILTER", "linckeazi.com")
POLL_INTERVAL = int(os.getenv("POLL_INTERVAL_SECONDS", "300"))
RETENTION_DAYS = int(os.getenv("RETENTION_DAYS", "90"))
MAX_EMAIL_AGE_DAYS = int(os.getenv("MAX_EMAIL_AGE_DAYS", "10"))


def decode_mime_header(value: str) -> str:
    if not value:
        return ""
    parts = decode_header(value)
    decoded = []
    for content, charset in parts:
        if isinstance(content, bytes):
            decoded.append(content.decode(charset or "utf-8", errors="replace"))
        else:
            decoded.append(content)
    return "".join(decoded)


def get_email_body(msg: email.message.Message) -> str:
    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            if ctype in ("text/html", "text/plain"):
                payload = part.get_payload(decode=True)
                if payload:
                    return payload.decode(part.get_content_charset() or "utf-8", errors="replace")
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            return payload.decode(msg.get_content_charset() or "utf-8", errors="replace")
    return ""


def parse_linckeazi_email(subject: str, body: str) -> dict | None:
    text = html.unescape(body)

    cam_match = re.search(r"\.jpg_([A-Za-z0-9_-]+)", subject, re.IGNORECASE)
    if not cam_match:
        return None
    camera_id = cam_match.group(1).strip().upper()

    date_match = re.search(r"Date:\s*(\d{2}\.\d{2}\.\d{4})", text, re.IGNORECASE)
    time_match = re.search(r"Time:\s*(\d{2}:\d{2}:\d{2})", text, re.IGNORECASE)
    if date_match and time_match:
        captured_at = datetime.strptime(
            f"{date_match.group(1)} {time_match.group(1)}", "%d.%m.%Y %H:%M:%S"
        )
    else:
        captured_at = datetime.now()

    batt_match = re.search(r"Battery:\s*(\d+)%", text, re.IGNORECASE)
    sd_match = re.search(
        r"SD card free space:\s*([\d.]+)\s*GB\s*of\s*([\d.]+)\s*GB\s*\((\d+)%\)",
        text,
        re.IGNORECASE,
    )
    temp_match = re.search(r"Temperature:\s*(-?\d+)", text, re.IGNORECASE)
    signal_match = re.search(r"Signal:\s*([A-Za-z0-9_-]+)", text, re.IGNORECASE)
    trigger_match = re.search(r"Trigger Mode:\s*([A-Za-z0-9_-]+)", text, re.IGNORECASE)
    img_match = re.search(r'<img[^>]+src="([^"]+)"', text, re.IGNORECASE)

    return {
        "camera_id": camera_id,
        "captured_at": captured_at,
        "battery_pct": int(batt_match.group(1)) if batt_match else None,
        "sd_free_gb": float(sd_match.group(1)) if sd_match else None,
        "sd_total_gb": float(sd_match.group(2)) if sd_match else None,
        "sd_free_pct": int(sd_match.group(3)) if sd_match else None,
        "temperature_c": int(temp_match.group(1)) if temp_match else None,
        "signal": signal_match.group(1) if signal_match else None,
        "trigger_mode": trigger_match.group(1) if trigger_match else None,
        "image_url": img_match.group(1) if img_match else None,
    }


def download_image(url: str, camera_id: str, captured_at: datetime) -> str:
    month_folder = IMAGES_DIR / camera_id / captured_at.strftime("%Y-%m")
    month_folder.mkdir(parents=True, exist_ok=True)
    filename = f"{captured_at.strftime('%Y%m%d_%H%M%S')}.jpg"
    dest = month_folder / filename

    if not dest.exists():
        resp = requests.get(url, timeout=30)
        resp.raise_for_status()
        dest.write_bytes(resp.content)

    return str(Path(camera_id) / captured_at.strftime("%Y-%m") / filename)


def cleanup_old_images() -> None:
    cutoff = datetime.now() - timedelta(days=RETENTION_DAYS)
    cutoff_str = cutoff.strftime("%Y-%m-%d %H:%M:%S")
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, file_path FROM images WHERE captured_at < ?", (cutoff_str,)
        ).fetchall()
        for row in rows:
            full_path = IMAGES_DIR / row["file_path"]
            if full_path.exists():
                try:
                    full_path.unlink()
                    logger.info("Deleted expired image: %s", full_path)
                except OSError as exc:
                    logger.warning("Could not delete %s: %s", full_path, exc)

def mark_email_processed(conn, message_id: str, status: str, note: str = "") -> None:
    conn.execute(
        """
        INSERT INTO processed_emails (message_id, status, processed_at, note)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(message_id) DO UPDATE SET
            status = excluded.status,
            processed_at = excluded.processed_at,
            note = excluded.note
        """,
        (message_id, status, datetime.now().strftime("%Y-%m-%d %H:%M:%S"), note),
    )
    conn.commit()

def poll_inbox() -> None:
    if not GMAIL_USER or not GMAIL_APP_PASSWORD or "xxxx" in GMAIL_APP_PASSWORD:
        logger.warning("GMAIL_USER / GMAIL_APP_PASSWORD not configured yet. Waiting...")
        return

    since_date = (datetime.now() - timedelta(days=MAX_EMAIL_AGE_DAYS)).strftime("%d-%b-%Y")
    logger.info("Connecting to %s as %s (since %s)...", IMAP_HOST, GMAIL_USER, since_date)

    with imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT) as mail:
        mail.login(GMAIL_USER, GMAIL_APP_PASSWORD)
        mail.select("INBOX")

        # 1. Server-side filter: only examine emails from the last 10 days
        search_criteria = f'(FROM "{SENDER_FILTER}" SINCE "{since_date}")'
        status, messages = mail.search(None, search_criteria)
        if status != "OK" or not messages[0]:
            logger.info("No matching emails found since %s.", since_date)
            return

        email_ids = messages[0].split()
        logger.info("Found %d emails matching '%s' since %s.", len(email_ids), SENDER_FILTER, since_date)

        with get_conn() as conn:
            for eid in email_ids:
                # 2. Fetch only the Message-ID header first (very fast)
                res_hdr, hdr_data = mail.fetch(eid, "(BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)])")
                if res_hdr != "OK" or not hdr_data or not isinstance(hdr_data[0], tuple):
                    sleep(0.2)
                    continue

                hdr_msg = email.message_from_bytes(hdr_data[0][1])
                message_id = (hdr_msg.get("Message-ID") or "").strip()
                if not message_id:
                    sleep(0.2)
                    continue

                # Skip if already ingested, failed, or skipped previously
                already_done = conn.execute(
                    "SELECT 1 FROM processed_emails WHERE message_id = ? "
                    "UNION SELECT 1 FROM images WHERE message_id = ?",
                    (message_id, message_id),
                ).fetchone()
                if already_done:
                    # Sleep to avoid triggering disconnect by server
                    sleep(0.2)
                    continue

                # 3. Only now fetch the full email
                res, msg_data = mail.fetch(eid, "(RFC822)")
                if res != "OK" or not msg_data:
                    sleep(0.2)
                    continue

                raw_email = msg_data[0][1]
                msg = email.message_from_bytes(raw_email)
                subject = decode_mime_header(msg.get("Subject", ""))
                body = get_email_body(msg)
                parsed = parse_linckeazi_email(subject, body)

                if not parsed or not parsed["image_url"]:
                    logger.warning("Skipping unrecognized email subject: %s", subject)
                    mark_email_processed(conn, message_id, "skipped", subject[:120])
                    continue

                try:
                    rel_path = download_image(
                        parsed["image_url"], parsed["camera_id"], parsed["captured_at"]
                    )
                except requests.HTTPError as exc:
                    status_code = exc.response.status_code if exc.response is not None else None
                    if status_code in (403, 404, 410):
                        logger.warning(
                            "Image expired/unavailable (%s) for %s — marking failed so it won't retry.",
                            status_code,
                            parsed["camera_id"],
                        )
                        mark_email_processed(
                            conn, message_id, f"failed_{status_code}", parsed["image_url"][:200]
                        )
                    else:
                        logger.error("Temporary HTTP error %s for %s: %s", status_code, parsed["camera_id"], exc)
                    continue
                except Exception as exc:
                    logger.error("Failed to download image for %s: %s", parsed["camera_id"], exc)
                    continue

                try:
                    received_dt = parsedate_to_datetime(msg.get("Date"))
                    received_str = received_dt.strftime("%Y-%m-%d %H:%M:%S")
                except Exception:
                    received_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

                captured_str = parsed["captured_at"].strftime("%Y-%m-%d %H:%M:%S")

                cur = conn.execute(
                    """
                    INSERT INTO images (
                        camera_id, message_id, captured_at, received_at,
                        battery_pct, sd_free_pct, sd_free_gb, sd_total_gb,
                        temperature_c, signal, trigger_mode, file_path
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        parsed["camera_id"],
                        message_id,
                        captured_str,
                        received_str,
                        parsed["battery_pct"],
                        parsed["sd_free_pct"],
                        parsed["sd_free_gb"],
                        parsed["sd_total_gb"],
                        parsed["temperature_c"],
                        parsed["signal"],
                        parsed["trigger_mode"],
                        rel_path,
                    ),
                )
                image_id = cur.lastrowid

                existing_cam = conn.execute(
                    "SELECT last_captured_at FROM cameras WHERE camera_id = ?",
                    (parsed["camera_id"],),
                ).fetchone()

                if not existing_cam or (existing_cam["last_captured_at"] or "") <= captured_str:
                    conn.execute(
                        """
                        INSERT INTO cameras (
                            camera_id, last_captured_at, last_received_at,
                            last_battery_pct, last_sd_free_pct, last_sd_free_gb,
                            last_sd_total_gb, last_signal, last_image_id
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(camera_id) DO UPDATE SET
                            last_captured_at = excluded.last_captured_at,
                            last_received_at = excluded.last_received_at,
                            last_battery_pct = excluded.last_battery_pct,
                            last_sd_free_pct = excluded.last_sd_free_pct,
                            last_sd_free_gb = excluded.last_sd_free_gb,
                            last_sd_total_gb = excluded.last_sd_total_gb,
                            last_signal = excluded.last_signal,
                            last_image_id = excluded.last_image_id
                        """,
                        (
                            parsed["camera_id"],
                            captured_str,
                            received_str,
                            parsed["battery_pct"],
                            parsed["sd_free_pct"],
                            parsed["sd_free_gb"],
                            parsed["sd_total_gb"],
                            parsed["signal"],
                            image_id,
                        ),
                    )
                mark_email_processed(conn, message_id, "ingested", parsed["camera_id"])
                logger.info("Ingested %s (%s)", parsed["camera_id"], captured_str)

def main() -> None:
    init_db()
    last_cleanup = datetime.min
    while True:
        try:
            poll_inbox()
            if (datetime.now() - last_cleanup).total_seconds() > 86400:
                cleanup_old_images()
                last_cleanup = datetime.now()
        except Exception as exc:
            logger.exception("Worker error: %s", exc)
        time.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    main()
