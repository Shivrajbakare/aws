"""Point your Telegram bot at the deployed webhook.

Usage:
  python scripts/set_webhook.py --token <BOT_TOKEN> --url <WebhookUrl output> --secret <WebhookSecret>
"""
import argparse
import json
import urllib.request


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--token", required=True)
    parser.add_argument("--url", required=True)
    parser.add_argument("--secret", required=True)
    args = parser.parse_args()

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
    with urllib.request.urlopen(request, timeout=15) as response:
        print(json.loads(response.read()))


if __name__ == "__main__":
    main()
