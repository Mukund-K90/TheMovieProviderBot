# Deploy & Premium-Plans Guide

## 1. What you need first
| Item | Where to get it |
|---|---|
| `API_ID`, `API_HASH` | https://my.telegram.org → API development tools |
| `BOT_TOKEN` | @BotFather → /newbot |
| `DATABASE_URI` | https://www.mongodb.com/atlas → free M0 cluster → Connect → Drivers → copy the `mongodb+srv://…` string (Network Access: allow `0.0.0.0/0`) |
| `ADMINS` | Your numeric Telegram id (ask @userinfobot). First id = owner. |
| `LOG_CHANNEL` | Create a private channel, add the bot as **admin**, forward a message from it to @userinfobot to get the id (`-100…`) |
| `CHANNELS` | Id(s) of the channel(s) that hold your movie files (bot must be admin) |

## 2. Deploy on Render (recommended)
1. Create a GitHub account → **New repository** (private is fine) → upload ALL files of this project.
2. https://render.com → sign in with GitHub → **New +** → **Blueprint** → pick your repo → it reads `render.yaml`.
   (Or **New + → Web Service**: Runtime *Python 3*, Build `pip install -r requirements.txt`, Start `python3 bot.py`, Health check path `/health`.)
3. Fill the environment variables Render asks for (table above). **`PYTHON_VERSION` must stay `3.10.13`.**
4. Deploy. In the logs you should see `…started on @yourbot` and `Web server listening`. Open your bot and send /start.
5. In MongoDB Atlas nothing else is needed — the bot creates its collections itself.

**Free vs paid:** a free Render web service goes to sleep after 15 min without traffic. The bot pings its own
`/health` URL every 5 min (`KEEP_ALIVE`) which normally keeps it awake, but free instances can still restart/sleep.
For a bot that sells subscriptions use the **Starter** plan ($7/mo) — change `plan: free` to `plan: starter`.

## 3. Vercel — why it does NOT work for this bot
Vercel runs short-lived serverless functions (seconds). This bot keeps a permanent MTProto connection to Telegram
(Pyrogram), runs a background expiry-reminder job and streams large files. It cannot run on Vercel.
Use Render, Railway, Koyeb, Fly.io, a VPS, or Docker (`docker compose up -d`).

## 4. Set up selling premium (all inside Telegram)
Send these to your bot as the owner/admin:

1. **Payment details**
   - `/setpayment upi yourname@bank`
   - `/setpayment name Your Name`
   - `/setpayment qr` — send your QR image with this as the caption (or reply to the QR photo with it)
   - `/setpayment note Pay the exact amount. Approval takes 5-10 min.` (optional)
   - `/paymentinfo` shows what users will see.
2. **Create plans** — `/addplan` starts a step-by-step wizard (name → price → days → features → description).
   One-liner: `/addplan Gold | 180 | 90 | No ads; Direct files; Priority support | Best value`
3. **Manage plans** — `/manageplans` (tap to enable/disable/delete), `/editplan 1 price 199`,
   `/editplan 1 features No ads; Direct files`.

### What the user sees
`/plans` → list of plans → plan page (price, validity, features) → **Buy Now** → pays by UPI/QR (or Razorpay) →
**I've Paid** → sends screenshot → you get the screenshot in `PREMIUM_LOGS` (and in your DM) with **✅ Approve / ❌ Reject** buttons →
on Approve premium is activated instantly and the user is notified. Buying again **adds** days on top of the remaining time.
`/myplan` shows plan + time left, `/mypayments` shows history. Users get a reminder 24 h before expiry and a message when it ends.
(The existing "Buy subscription" buttons in the bot now open this new plan list too.)

### Other owner commands
`/pending` (payments waiting), `/approve PAYID`, `/reject PAYID reason`, `/sales` (revenue today/7d/30d/all + per plan),
`/add_premium user_id 1 month`, `/remove_premium user_id`, `/premium_users`, `/get_premium user_id`.

### Optional: automatic payments with Razorpay
1. Razorpay Dashboard → Settings → API Keys → add `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET` to the host env vars.
2. *(Optional, makes activation instant)* Dashboard → Webhooks → Add: URL `https://YOUR-APP.onrender.com/razorpay/webhook`,
   event **payment_link.paid**, set a secret → put it in `RAZORPAY_WEBHOOK_SECRET`.
3. Users now also see **⚡ Pay Online**; without the webhook they tap **Check payment status** and it activates automatically.
Razorpay needs a KYC-verified account. Payments are only accepted if the paid amount ≥ plan price.

## 5. Security notes
* The original repo shipped real API keys (`STREAM_API`, `SHORTLINK_API`) and the original owner's UPI id / Telegram id in code.
  All were removed — set your own through env vars. If you used those keys anywhere, rotate them.
* Never commit `.env` or paste your bot token publicly.

## 6. Tests
`pip install pytest mongomock-motor` then, with the env vars from `.env.sample` set: `pytest -q tests`
(runs the whole purchase/approval/Razorpay flow offline with a fake database).
