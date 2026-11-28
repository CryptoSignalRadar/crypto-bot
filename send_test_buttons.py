import json
import os
import urllib.error
import urllib.request


def require_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Не задана переменная окружения: {name}")
    return value


def build_keyboard() -> dict:
    buttons = []

    ref_map = [
        ("Binance", "REFERRAL_LINK"),
        ("Bybit", "BYBIT_REF_LINK"),
        ("OKX", "OKX_REF_LINK"),
        ("MEXC", "MEXC_REF_LINK"),
    ]

    exchange_row = []
    for label, env_name in ref_map:
        url = os.getenv(env_name, "").strip()
        if url:
            exchange_row.append({"text": label, "url": url})

    if exchange_row:
        # Разбиваем по 2 кнопки в ряд, чтобы аккуратно смотрелось на мобильном экране
        for i in range(0, len(exchange_row), 2):
            buttons.append(exchange_row[i : i + 2])

    tg_url = os.getenv("TG_CHANNEL_URL", "https://t.me/CryptoSignalRadar2026").strip()
    if tg_url:
        buttons.append([{"text": "📡 Crypto Signal Radar", "url": tg_url}])

    return {"inline_keyboard": buttons}


def main() -> None:
    token = require_env("TELEGRAM_TOKEN")
    chat_id = require_env("CHANNEL_ID")

    text = (
        "🧪 <b>Test Signal & Referral Buttons Check</b>\n\n"
        "Pair: <code>BTC/USDT</code> (15m / 1H)\n"
        "Status: <code>One-time test message</code>\n\n"
        "Tap any exchange button below to verify and copy your active referral URL."
    )

    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
        "reply_markup": build_keyboard(),
    }

    api_url = f"https://api.telegram.org/bot{token}/sendMessage"
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        api_url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            result = json.loads(resp.read().decode("utf-8"))
            if result.get("ok"):
                msg_id = result["result"]["message_id"]
                print(f"[OK] Тестовое сообщение отправлено! message_id={msg_id}")
            else:
                print(f"[ERROR] Telegram API вернул ok=False: {result}")
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {e.code} при отправке в Telegram: {body}") from e


if __name__ == "__main__":
    main()
