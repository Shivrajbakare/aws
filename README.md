# 🔥 Angithi Alert

**Every winter in North India, people die in their sleep from carbon monoxide given off by coal angithis and heaters burning in closed rooms.** Most victims are elders, and their families find out the next morning.

Angithi Alert is a Telegram bot that looks after a parent or grandparent through the night:

1. **🌙 Every night**, the elder gets a reminder in Hindi to put out the angithi and open a window. It comes as text plus a voice note, so it works for elders who don't read.
2. **🌅 Every morning**, the elder gets a check-in with one big **"✅ मैं ठीक हूँ"** button.
3. **🔔 No reply after 15 minutes:** a gentle nudge.
4. **⚠️ No reply after 30 minutes:** every linked family member is alerted with what to do (call, send a neighbour, open windows, dial 112).
5. **🚨 If the elder replies "theek nahi" or "help"**, the family is alerted immediately.
6. **✅ When the elder replies**, the family gets a relief message.

Built for **WeMakeDevs × AWS Winter Hacks 2026** (Dec 17–20).

## Architecture

```mermaid
flowchart LR
    S[EventBridge Scheduler<br/>every 5 min] --> T[Lambda: tick]
    T --> D[(DynamoDB)]
    T --> P[Amazon Polly<br/>Hindi voice]
    T --> TG[Telegram Bot API]
    T -. optional .-> SNS[Amazon SNS SMS]
    U[Family web app] --> A[API Gateway HTTP API] --> L[Lambda: api]
    L --> D
    TG -- elder taps OK --> W[Lambda: webhook] --> D
```

| AWS service | What it does here |
|---|---|
| **EventBridge Scheduler** | Wakes the system every 5 minutes to send whatever is due |
| **Lambda** (Python 3.12, arm64) | Scheduling logic, API, Telegram webhook |
| **DynamoDB** | Households, linked chats, check-in state |
| **Amazon Polly** (Kajal, hi-IN) | Turns every reminder into a Hindi voice note |
| **API Gateway HTTP API** | Registration and status API for the family web app, plus the Telegram webhook |
| **Amazon SNS** (optional) | SMS backup for family alerts |
| **AWS SAM** | The whole stack as code: `sam deploy` |

**Why Telegram and not SMS?** SMS to Indian numbers needs TRAI DLT registration, which takes days. Telegram is free, instant, two-way (the OK button), and plays voice notes. SNS SMS is already wired in as a backup channel.

## Run the tests (no AWS account needed)

```bash
python -m unittest discover -s tests -v
```

## Deploy

**Prerequisites:** an AWS account, [AWS CLI v2](https://aws.amazon.com/cli/) (`aws configure`, region `ap-south-1`), [AWS SAM CLI](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html), and Python 3.12.

1. **Create the bot.** In Telegram, message **@BotFather**, send `/newbot`, and note the **token** and **username**.
2. **Deploy:**
   ```bash
   sam build
   sam deploy --guided --stack-name angithi-alert --region ap-south-1 --capabilities CAPABILITY_IAM
   ```
   Enter the bot token, the username, and a random `WebhookSecret` of at least 16 letters or digits.
3. **Connect Telegram to your API**, using the `WebhookUrl` output from the deploy:
   ```bash
   python scripts/set_webhook.py --token <BOT_TOKEN> --url <WebhookUrl> --secret <WebhookSecret>
   ```

## Try it

```powershell
$api = "<ApiUrl output>"
# Register Dadi. Use escalate_after_min 2 for a fast demo.
$hh = Invoke-RestMethod -Method Post "$api/households" -ContentType "application/json" `
      -Body '{"elder_name":"Dadi","language":"hi","night_time":"22:00","morning_time":"07:00","escalate_after_min":30}'
$hh.elder_link    # open on the elder's phone
$hh.family_link   # open on each family member's phone

# Demo: trigger any step immediately
Invoke-RestMethod -Method Post "$api/households/$($hh.household_id)/simulate" -ContentType "application/json" -Body '{"step":"morning"}'
Invoke-RestMethod -Method Post "$api/households/$($hh.household_id)/simulate" -ContentType "application/json" -Body '{"step":"escalate"}'
Invoke-RestMethod "$api/households/$($hh.household_id)"
```

## API

| Method | Path | Purpose |
|---|---|---|
| POST | `/households` | Register: `elder_name`, `language` (`hi`/`en`), `night_time`, `morning_time` (HH:MM IST), `escalate_after_min` (1–240), `family_phones` (optional, `+91…`) |
| GET | `/households/{id}` | Status: `ok`, `waiting_for_reply`, `family_alerted`, `waiting_for_elder_to_link` |
| POST | `/households/{id}/simulate` | Demo: `{"step": "night" \| "morning" \| "nudge" \| "escalate"}` |
| POST | `/telegram/webhook` | Telegram updates (checked with a secret token) |

## Project layout

```
template.yaml            SAM: DynamoDB, HTTP API, 3 Lambdas, scheduler
src/angithi/core.py      pure scheduling rules (what is due, and when)
src/angithi/app.py       Lambda handlers
src/angithi/notifier.py  Telegram + Polly + SNS sending
src/angithi/store.py     DynamoDB access (+ in-memory store for tests)
src/angithi/messages.py  Hindi and English text
tests/                   end-to-end tests with fake Telegram/Polly
```

## Known limits (hackathon scope)

- The scheduler scans the table every 5 minutes. That's fine for thousands of households; a time-bucket index would be needed beyond that.
- Anyone with a household ID can read its status, and the IDs are random 10-character hex strings. Production would add login (Cognito).
- The bot token is passed as a NoEcho parameter. Production would keep it in Secrets Manager.

## AI tools used

Built with help from Claude Code (Anthropic) for scaffolding, code and tests.
