"""Point your Telegram bot at the deployed webhook.

Usage:
  python scripts/set_webhook.py --token <BOT_TOKEN> --url <WebhookUrl output> --secret <WebhookSecret>
"""
import argparse
import json
import urllib.error
import urllib.request


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--token", required=True)
    parser.add_argument("--url", required=True)
    parser.add_argument("--secret", required=True)
    args = parser.parse_args()
    args.token, args.url, args.secret = args.token.strip(), args.url.strip(), args.secret.strip()

    if "<" in args.token or "<" in args.url or "<" in args.secret:
        raise SystemExit("Replace <BOT_TOKEN>, <WebhookUrl> and <WebhookSecret> with your real values.")
    if ":" not in args.token:
        raise SystemExit("That doesn't look like a bot token. It should look like 1234567890:AAH...")

    payload = {
        "url": args.url,
        "secret_token": args.secret,
        "allowed_updates": ["message", "callback_query"],
        "drop_pending_updates": True,
    }
    request = urllib.request.Request(
        f"https://api.telegram.org/bot{args.token}/setWebhook",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            print(json.loads(response.read()))
    except urllib.error.HTTPError as error:
        hint = " (wrong bot token?)" if error.code in (401, 404) else ""
        raise SystemExit(f"Telegram said {error.code}{hint}: {error.read().decode()}")


if __name__ == "__main__":
    main()
