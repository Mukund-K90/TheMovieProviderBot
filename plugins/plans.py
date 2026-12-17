"""
Premium plans & payments
========================

OWNER (ADMINS) commands
  /addplan            - guided wizard to create a plan (or one-liner: /addplan Name | price | days | feat1; feat2 | description)
  /manageplans        - list all plans, enable/disable or delete with buttons
  /editplan id field value   (field: name | price | days | features | desc)
  /toggleplan id      /delplan id
  /setpayment upi <upi-id> | name <payee> | note <text> | qr (reply to a photo, or give a URL) | clear <upi|name|note|qr>
  /paymentinfo        - show payment settings
  /pending            - list payments waiting for approval
  /approve PAYID      /reject PAYID [reason]
  /sales              - revenue statistics

USER commands
  /plans  (/plan, /premium)  - see plans, details and buy
  /myplan                    - current plan / time left
  /mypayments                - payment history

Payment methods
  1. Manual UPI: user pays to your UPI ID / QR, sends the screenshot, owner approves with one tap.
  2. Razorpay Payment Link (optional, automatic): enable by setting RAZORPAY_KEY_ID / RAZORPAY_KEY_SECRET
     (+ RAZORPAY_WEBHOOK_SECRET for instant activation). Without the webhook the user taps "Check payment status".
"""
import asyncio
import datetime
import functools
import hashlib
import hmac
import html
import json
import logging
import time

import aiohttp
import pytz
from aiohttp import web
from pyrogram import Client, filters, enums
from pyrogram.errors import MessageNotModified
from pyrogram.types import InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup

from database.users_chats_db import db
from info import (ADMINS, PREMIUM_LOGS, CURRENCY_SYMBOL, UPI_ID, UPI_QR, UPI_NAME, SUPPORT_CHAT,
                  RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET, RAZORPAY_WEBHOOK_SECRET, PAYMENT_TIMEOUT_MIN)
from plugins.route import routes

logger = logging.getLogger(__name__)


def final(func):
    """Run the handler, then stop the update from reaching the old handlers in group 0
    (Pyrogram's stop_propagation() raises, so it must be the LAST thing a handler does).
    A handler can `return False` to let the update continue to the other handlers."""
    @functools.wraps(func)
    async def wrapper(client, update):
        result = await func(client, update)
        if result is not False:
            update.stop_propagation()
    return wrapper


IST = pytz.timezone("Asia/Kolkata")
RZP_ENABLED = bool(RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET)
STATUS_ICON = {"created": "🕓", "awaiting_proof": "📸", "pending": "⏳", "approved": "✅",
               "rejected": "❌", "cancelled": "🚫", "expired": "⌛"}


# --------------------------------------------------------------------------- helpers
def esc(text):
    return html.escape(str(text), quote=False)


def money(value):
    return f"{CURRENCY_SYMBOL}{float(value):g}"


def days_text(days):
    return f"{days} day" + ("" if days == 1 else "s")


def mention(uid, name):
    return f'<a href="tg://user?id={uid}">{esc(name or uid)}</a>'


def to_ist(dt):
    return pytz.utc.localize(dt).astimezone(IST)


def fmt_dt(dt):
    return to_ist(dt).strftime("%d-%m-%Y %I:%M %p IST")


def left_text(expiry):
    delta = expiry - datetime.datetime.utcnow()
    secs = max(int(delta.total_seconds()), 0)
    d, rem = divmod(secs, 86400)
    h, rem = divmod(rem, 3600)
    return f"{d}d {h}h {rem // 60}m"


def is_admin(user):
    if not user:
        return False
    return user.id in ADMINS or (user.username and user.username in ADMINS) or \
        (user.username and "@" + user.username in ADMINS)


def parse_features(text):
    parts = text.replace("\n", ";").split(";")
    return [p.strip(" •-*\t") for p in parts if p.strip(" •-*\t")]


def plan_text(plan, with_status=False):
    feats = "\n".join(f"  ✔️ {esc(f)}" for f in plan.get("features", [])) or "  —"
    txt = (f"💎 <b>{esc(plan['name'])}</b>\n\n"
           f"💰 <b>Price:</b> {money(plan['price'])}\n"
           f"⏳ <b>Validity:</b> {days_text(plan['days'])}\n")
    if plan.get("description"):
        txt += f"\n📝 {esc(plan['description'])}\n"
    txt += f"\n🎁 <b>Features</b>\n{feats}"
    if with_status:
        txt += f"\n\n🆔 Plan ID: <code>{plan['plan_id']}</code>  |  {'🟢 Active' if plan.get('active') else '🔴 Disabled'}"
    return txt


async def show(query, text, markup=None):
    """Edit the message under a button; if it is a photo/media message, replace it with text."""
    msg = query.message
    try:
        if msg.photo or msg.document or msg.video or msg.animation:
            await msg.delete()
            await msg.reply_text(text, reply_markup=markup, quote=False, disable_web_page_preview=True)
        else:
            await msg.edit_text(text, reply_markup=markup, disable_web_page_preview=True)
    except MessageNotModified:
        pass
    except Exception:
        await msg.reply_text(text, reply_markup=markup, quote=False, disable_web_page_preview=True)


def support_button():
    if SUPPORT_CHAT and SUPPORT_CHAT.startswith("http") and SUPPORT_CHAT.strip("/") != "https://t.me":
        return [Btn("🆘 Contact Support", url=SUPPORT_CHAT)]
    return None


# --------------------------------------------------------------------------- user: plan list / details
async def plans_screen(user_mention, user_id):
    plans = await db.get_plans(only_active=True)
    if not plans:
        return ("😔 <b>No premium plans are available right now.</b>\n\nPlease check back later or contact the admin.",
                Markup([[Btn("❌ Close", callback_data="close_data")]]))
    txt = f"👋 Hey {user_mention},\n\n💎 <b>Premium Plans</b>\nSelect a plan to see all its features and buy it:\n\n"
    rows = []
    for p in plans:
        txt += f"• <b>{esc(p['name'])}</b> — {money(p['price'])} / {days_text(p['days'])}\n"
        rows.append([Btn(f"💎 {p['name']} • {money(p['price'])} • {days_text(p['days'])}",
                         callback_data=f"plan_view_{p['plan_id']}")])
    if not await db.check_trial_status(user_id):
        rows.append([Btn("🎁 Claim Free Trial", callback_data="give_trial")])
    rows.append([Btn("📊 My Plan", callback_data="plan_my"), Btn("❌ Close", callback_data="close_data")])
    return txt, Markup(rows)


async def send_plans_message(message):
    """Used by /plans and by /start premium."""
    txt, markup = await plans_screen(message.from_user.mention, message.from_user.id)
    await message.reply_text(txt, reply_markup=markup, disable_web_page_preview=True)


@Client.on_message(filters.command(["plans", "plan", "premium"]), group=-1)
@final
async def plans_cmd(client, message):
    if message.from_user:
        await send_plans_message(message)


@Client.on_callback_query(filters.regex(
    r"^(seeplans|premium_info|purchase|free|broze|silver|gold|platinum|diamond|other|plan_list)$"), group=-1)
@final
async def plans_cb(client, query):
    txt, markup = await plans_screen(query.from_user.mention, query.from_user.id)
    await query.answer()
    await show(query, txt, markup)


@Client.on_callback_query(filters.regex(r"^plan_view_(\w+)$"), group=-1)
@final
async def plan_view_cb(client, query):
    plan = await db.get_plan(query.matches[0].group(1))
    if not plan or not plan.get("active"):
        await query.answer("This plan is no longer available.", show_alert=True)
        return
    await query.answer()
    markup = Markup([[Btn(f"💳 Buy Now • {money(plan['price'])}", callback_data=f"plan_buy_{plan['plan_id']}")],
                     [Btn("⬅️ All Plans", callback_data="plan_list")]])
    await show(query, plan_text(plan), markup)


# --------------------------------------------------------------------------- user: buying
@Client.on_callback_query(filters.regex(r"^plan_buy_(\w+)$"), group=-1)
@final
async def plan_buy_cb(client, query):
    plan = await db.get_plan(query.matches[0].group(1))
    if not plan or not plan.get("active"):
        await query.answer("This plan is no longer available.", show_alert=True)
        return
    pid = plan["plan_id"]
    pay_settings = await db.get_payment_settings()
    upi_ready = bool(pay_settings.get("upi") or UPI_ID or pay_settings.get("qr") or UPI_QR)
    rows = []
    if RZP_ENABLED:
        rows.append([Btn("⚡ Pay Online (UPI / Card / NetBanking)", callback_data=f"plan_rzp_{pid}")])
    if upi_ready:
        rows.append([Btn("📲 Pay via UPI + Screenshot", callback_data=f"plan_upi_{pid}")])
    if not rows:
        await query.answer("Payments are not set up yet. Please contact the admin.", show_alert=True)
        return
    rows.append([Btn("⬅️ Back", callback_data=f"plan_view_{pid}")])
    await query.answer()
    await show(query, f"{plan_text(plan)}\n\n<b>Choose a payment method:</b>", Markup(rows))


@Client.on_callback_query(filters.regex(r"^plan_upi_(\w+)$"), group=-1)
@final
async def plan_upi_cb(client, query):
    plan = await db.get_plan(query.matches[0].group(1))
    if not plan or not plan.get("active"):
        await query.answer("This plan is no longer available.", show_alert=True)
        return
    s = await db.get_payment_settings()
    upi = s.get("upi") or UPI_ID
    payee = s.get("name") or UPI_NAME
    qr = s.get("qr") or UPI_QR
    note = s.get("note")
    pay = await db.create_payment(query.from_user.id, query.from_user.first_name, plan, "upi")

    txt = (f"💳 <b>Pay via UPI</b>\n\n"
           f"📦 Plan: <b>{esc(plan['name'])}</b> ({days_text(plan['days'])})\n"
           f"💰 Amount: <b>{money(plan['price'])}</b>\n")
    if upi:
        txt += f"🏦 UPI ID: <code>{esc(upi)}</code> (tap to copy)\n"
    if payee:
        txt += f"👤 Name: {esc(payee)}\n"
    txt += (f"🧾 Order ID: <code>{pay['payment_id']}</code>\n\n"
            f"1️⃣ Pay the <b>exact amount</b>{' to the UPI ID / QR' if qr or upi else ''}.\n"
            f"2️⃣ Take a screenshot of the successful payment.\n"
            f"3️⃣ Tap <b>I've Paid</b> and send the screenshot here.\n")
    if note:
        txt += f"\nℹ️ {esc(note)}"
    markup = Markup([[Btn("✅ I've Paid — Send Screenshot", callback_data=f"plan_paid_{pay['payment_id']}")],
                     [Btn("❌ Cancel", callback_data=f"plan_cancel_{pay['payment_id']}")]])
    await query.answer()
    try:
        await query.message.delete()
    except Exception:
        pass
    sent = False
    if qr:
        try:
            await client.send_photo(query.message.chat.id, qr, caption=txt[:1024], reply_markup=markup)
            sent = True
        except Exception as e:
            logger.warning("Could not send QR image: %s", e)
    if not sent:
        await client.send_message(query.message.chat.id, txt, reply_markup=markup, disable_web_page_preview=True)


@Client.on_callback_query(filters.regex(r"^plan_paid_(\w+)$"), group=-1)
@final
async def plan_paid_cb(client, query):
    pay = await db.transition_payment(query.matches[0].group(1), ("created", "awaiting_proof"), "awaiting_proof")
    if not pay or pay["user_id"] != query.from_user.id:
        await query.answer("This order is not active any more. Please start again from /plans", show_alert=True)
        return
    await query.answer()
    text = (f"📸 <b>Send your payment screenshot now</b> (as a photo).\n\n"
            f"Order: <code>{pay['payment_id']}</code> • {money(pay['amount'])}\n"
            f"You may add the UTR / transaction ID as the photo caption.\n\n"
            f"Send /cancel to stop.")
    try:
        await query.message.edit_caption(text) if query.message.photo else await query.message.edit_text(text)
    except Exception:
        await query.message.reply_text(text, quote=False)


@Client.on_callback_query(filters.regex(r"^plan_cancel_(\w+)$"), group=-1)
@final
async def plan_cancel_cb(client, query):
    pay = await db.get_payment(query.matches[0].group(1))
    if pay and pay["user_id"] == query.from_user.id:
        await db.transition_payment(pay["payment_id"], ("created", "awaiting_proof"), "cancelled")
    await query.answer("Order cancelled.")
    try:
        await query.message.delete()
    except Exception:
        pass


@Client.on_message(filters.private & filters.command("cancel"), group=-1)
@final
async def cancel_proof_cmd(client, message):
    """User typed /cancel while we were waiting for a screenshot."""
    pay = await db.get_awaiting_proof(message.from_user.id)
    if not pay:
        return False          # not ours -> let the normal /cancel handlers run
    await db.transition_payment(pay["payment_id"], ("awaiting_proof",), "cancelled")
    await message.reply_text("🚫 Order cancelled. Use /plans whenever you want to buy.")


async def _awaiting_proof(_, __, m):
    return bool(m.from_user) and bool(await db.get_awaiting_proof(m.from_user.id))

awaiting_proof = filters.create(_awaiting_proof)


@Client.on_message(filters.private & (filters.photo | filters.document) & awaiting_proof, group=-1)
@final
async def receive_proof(client, message):
    if message.document and not ((message.document.mime_type or "").startswith("image/")
                                 or message.document.mime_type == "application/pdf"):
        await message.reply_text("⚠️ Please send the payment <b>screenshot as a photo</b> (or send /cancel).")
        return
    pay = await db.get_awaiting_proof(message.from_user.id)
    if not pay:
        return False
    is_photo = bool(message.photo)
    file_id = message.photo.file_id if is_photo else message.document.file_id
    utr = (message.caption or "").strip()[:100]
    pay = await db.transition_payment(pay["payment_id"], ("awaiting_proof",), "pending",
                                      {"proof_file_id": file_id, "proof_is_photo": is_photo, "utr": utr})
    if not pay:
        return False
    await message.reply_text(
        f"✅ <b>Screenshot received!</b>\n\nOrder <code>{pay['payment_id']}</code> is now waiting for admin approval. "
        f"You'll get a message here as soon as it is verified.\n\nCheck anytime: /myplan")
    await notify_admins_new_payment(client, pay)


def review_markup(payment_id):
    return Markup([[Btn("✅ Approve", callback_data=f"pay_ok_{payment_id}"),
                    Btn("❌ Reject", callback_data=f"pay_no_{payment_id}")]])


def review_caption(pay):
    cap = (f"#Payment_Pending\n\n🧾 <code>{pay['payment_id']}</code>\n"
           f"👤 {mention(pay['user_id'], pay.get('user_name'))} (<code>{pay['user_id']}</code>)\n"
           f"📦 {esc(pay['plan_name'])} • {days_text(pay['days'])}\n"
           f"💰 Amount to verify: <b>{money(pay['amount'])}</b>\n"
           f"🕒 {fmt_dt(pay['created_at'])}")
    if pay.get("utr"):
        cap += f"\n🔖 UTR / note: <code>{esc(pay['utr'])}</code>"
    return cap


async def send_review(client, chat_id, pay):
    cap, markup = review_caption(pay), review_markup(pay["payment_id"])
    try:
        if pay.get("proof_is_photo", True):
            await client.send_photo(chat_id, pay["proof_file_id"], caption=cap, reply_markup=markup)
        else:
            await client.send_document(chat_id, pay["proof_file_id"], caption=cap, reply_markup=markup)
        return True
    except Exception as e:
        logger.warning("Could not send review to %s: %s", chat_id, e)
        return False


async def notify_admins_new_payment(client, pay):
    targets = []
    for t in [PREMIUM_LOGS] + [a for a in ADMINS if isinstance(a, int)]:
        if t not in targets:
            targets.append(t)
    for t in targets:
        await send_review(client, t, pay)


# --------------------------------------------------------------------------- admin: approve / reject
async def finalize_payment(client, payment_id, from_statuses, reviewer):
    """Approve payment & activate premium exactly once. Returns (payment, expiry) or (None, None)."""
    pay = await db.transition_payment(payment_id, from_statuses, "approved", {"reviewed_by": reviewer})
    if not pay:
        return None, None
    expiry = await db.activate_premium(pay["user_id"], pay["days"], pay["plan_name"])
    try:
        await client.send_message(
            pay["user_id"],
            f"🎉 <b>Payment verified — Premium activated!</b>\n\n"
            f"📦 Plan: <b>{esc(pay['plan_name'])}</b> (+{days_text(pay['days'])})\n"
            f"⌛ Valid until: <b>{fmt_dt(expiry)}</b>\n\nEnjoy! Check anytime with /myplan")
    except Exception as e:
        logger.warning("Could not notify user %s: %s", pay["user_id"], e)
    try:
        await client.send_message(
            PREMIUM_LOGS,
            f"#Premium_Activated\n\n🧾 <code>{pay['payment_id']}</code> ({pay['method']})\n"
            f"👤 {mention(pay['user_id'], pay.get('user_name'))} (<code>{pay['user_id']}</code>)\n"
            f"📦 {esc(pay['plan_name'])} • {money(pay['amount'])}\n⌛ Until {fmt_dt(expiry)}\n👮 By: {reviewer}")
    except Exception as e:
        logger.warning("Could not log activation: %s", e)
    return pay, expiry


async def reject_payment(client, payment_id, reviewer, reason=""):
    pay = await db.transition_payment(payment_id, ("pending", "awaiting_proof", "created"), "rejected",
                                      {"reviewed_by": reviewer, "reject_reason": reason})
    if not pay:
        return None
    txt = (f"❌ <b>Payment not verified</b>\n\n🧾 Order <code>{pay['payment_id']}</code> "
           f"({esc(pay['plan_name'])}, {money(pay['amount'])}) could not be verified.")
    if reason:
        txt += f"\nReason: {esc(reason)}"
    txt += "\n\nIf you already paid, please contact support with your receipt."
    rows = [support_button()] if support_button() else []
    try:
        await client.send_message(pay["user_id"], txt, reply_markup=Markup(rows) if rows else None)
    except Exception as e:
        logger.warning("Could not notify user %s: %s", pay["user_id"], e)
    return pay


@Client.on_callback_query(filters.regex(r"^pay_(ok|no)_(\w+)$"), group=-1)
@final
async def review_cb(client, query):
    action, payment_id = query.matches[0].group(1), query.matches[0].group(2)
    if not is_admin(query.from_user):
        await query.answer("Only the bot owner / admins can do this.", show_alert=True)
        return
    reviewer = query.from_user.id
    if action == "ok":
        pay, expiry = await finalize_payment(client, payment_id, ("pending",), reviewer)
        result = (f"✅ APPROVED by {esc(query.from_user.first_name)} — premium active till {fmt_dt(expiry)}"
                  if pay else None)
    else:
        pay = await reject_payment(client, payment_id, reviewer)
        result = f"❌ REJECTED by {esc(query.from_user.first_name)}" if pay else None
    if not pay:
        await query.answer("Already processed (or not found).", show_alert=True)
        try:
            await query.message.edit_reply_markup(None)
        except Exception:
            pass
        return
    await query.answer("Done ✔️")
    try:
        base = query.message.caption.html if query.message.caption else (query.message.text.html if query.message.text else "")
        new = f"{base}\n\n{result}"
        if query.message.caption is not None:
            await query.message.edit_caption(new[:1024])
        else:
            await query.message.edit_text(new)
    except Exception:
        try:
            await query.message.edit_reply_markup(None)
        except Exception:
            pass


@Client.on_message(filters.command("approve") & filters.user(ADMINS), group=-1)
@final
async def approve_cmd(client, message):
    if len(message.command) != 2:
        await message.reply_text("Usage: <code>/approve PAYMENT_ID</code>")
        return
    pay, expiry = await finalize_payment(client, message.command[1].upper(),
                                         ("pending", "awaiting_proof", "created"), message.from_user.id)
    await message.reply_text(f"✅ Approved. Premium till {fmt_dt(expiry)}" if pay else "❌ Not found or already processed.")


@Client.on_message(filters.command("reject") & filters.user(ADMINS), group=-1)
@final
async def reject_cmd(client, message):
    if len(message.command) < 2:
        await message.reply_text("Usage: <code>/reject PAYMENT_ID [reason]</code>")
        return
    reason = " ".join(message.command[2:])
    pay = await reject_payment(client, message.command[1].upper(), message.from_user.id, reason)
    await message.reply_text("❌ Rejected and user notified." if pay else "❌ Not found or already processed.")


@Client.on_message(filters.command("pending") & filters.user(ADMINS), group=-1)
@final
async def pending_cmd(client, message):
    pays = await db.get_pending_payments()
    if not pays:
        await message.reply_text("✅ No pending payments.")
        return
    await message.reply_text(f"⏳ {len(pays)} pending payment(s):")
    for p in pays:
        await send_review(client, message.chat.id, p)


@Client.on_message(filters.command("sales") & filters.user(ADMINS), group=-1)
@final
async def sales_cmd(client, message):
    st = await db.sales_stats()
    txt = "📊 <b>Sales report</b>\n\n"
    for key, label in (("today", "Last 24h"), ("7d", "Last 7 days"), ("30d", "Last 30 days"), ("all", "All time")):
        c, r = st[key]
        txt += f"• {label}: <b>{money(r)}</b> ({c} sale{'s' if c != 1 else ''})\n"
    txt += f"\n⭐ Active premium users: <b>{st['premium_active']}</b>\n⏳ Pending approvals: <b>{st['pending']}</b>\n"
    if st["by_plan"]:
        txt += "\n<b>By plan</b>\n" + "\n".join(
            f"• {esc(r['_id'])}: {r['count']} × → {money(r['revenue'])}" for r in st["by_plan"])
    await message.reply_text(txt)


# --------------------------------------------------------------------------- user: my plan / history
async def myplan_text(user_id):
    data = await db.get_user(user_id)
    exp = data.get("expiry_time") if data else None
    if isinstance(exp, datetime.datetime) and exp > datetime.datetime.utcnow():
        return (f"⚜️ <b>Your Premium</b>\n\n📦 Plan: <b>{esc((data or {}).get('plan_name') or 'Premium')}</b>\n"
                f"⏰ Time left: <b>{left_text(exp)}</b>\n⌛ Expires: <b>{fmt_dt(exp)}</b>\n\n"
                f"Buy again to extend — new days are added on top of your current time."), True
    return ("You don't have an active premium plan.\n\nTap below to see plans and get premium 👇"), False


def myplan_markup(active):
    return Markup([[Btn("🔄 Renew / Extend" if active else "💎 See Premium Plans", callback_data="plan_list")],
                   [Btn("❌ Close", callback_data="close_data")]])


@Client.on_message(filters.command("myplan"), group=-1)
@final
async def myplan_cmd(client, message):
    if message.from_user:
        txt, active = await myplan_text(message.from_user.id)
        await message.reply_text(txt, reply_markup=myplan_markup(active))


@Client.on_callback_query(filters.regex(r"^plan_my$"), group=-1)
@final
async def myplan_cb(client, query):
    txt, active = await myplan_text(query.from_user.id)
    await query.answer()
    await show(query, txt, myplan_markup(active))


@Client.on_message(filters.command("mypayments"), group=-1)
@final
async def mypayments_cmd(client, message):
    pays = await db.get_user_payments(message.from_user.id)
    if not pays:
        await message.reply_text("You have no payments yet. See /plans")
    else:
        lines = [f"{STATUS_ICON.get(p['status'], '•')} <code>{p['payment_id']}</code> • {esc(p['plan_name'])} • "
                 f"{money(p['amount'])} • {p['status']} • {to_ist(p['created_at']).strftime('%d-%m-%y')}" for p in pays]
        await message.reply_text("🧾 <b>Your payments</b>\n\n" + "\n".join(lines))


# --------------------------------------------------------------------------- admin: plan management
WIZ = {}   # admin_id -> {"step": str, "data": dict}
WIZ_STEPS = {
    "name": "✏️ <b>Plan name?</b>  (e.g. Gold Plan)",
    "price": f"💰 <b>Price?</b>  (number only, e.g. 180)",
    "days": "⏳ <b>Validity in days?</b>  (e.g. 30)",
    "features": "🎁 <b>Features?</b>\nSend each feature on a new line (or separate with <code>;</code>).\n"
                "Example:\nNo ads\nDirect files\nPriority support",
    "desc": "📝 <b>Short description?</b>  (or send /skip)",
}


def _wiz_active(_, __, m):
    return bool(m.from_user) and m.from_user.id in WIZ

wiz_filter = filters.create(_wiz_active)


async def create_plan_from(data, admin_id):
    return await db.add_plan(data["name"], data["price"], data["days"], data["features"],
                             data.get("description", ""), created_by=admin_id)


@Client.on_message(filters.command("addplan") & filters.user(ADMINS), group=-1)
@final
async def addplan_cmd(client, message):
    raw = message.text.split(None, 1)
    if len(raw) == 1:                               # guided wizard
        WIZ[message.from_user.id] = {"step": "name", "data": {}}
        return await message.reply_text("🛠 <b>Create a new plan</b> (send /cancel to stop)\n\n" + WIZ_STEPS["name"])
    parts = [p.strip() for p in raw[1].split("|")]
    try:
        if len(parts) < 4:
            raise ValueError
        price, days = float(parts[1]), int(parts[2])
        if price <= 0 or days <= 0:
            raise ValueError
    except ValueError:
        return await message.reply_text(
            "❌ Format:\n<code>/addplan Name | price | days | feature 1; feature 2 | description (optional)</code>\n\n"
            "Example:\n<code>/addplan Gold | 180 | 90 | No ads; Direct files; Fast support | Best value</code>\n\n"
            "or just send <code>/addplan</code> for the step-by-step wizard.")
    plan = await create_plan_from(dict(name=parts[0], price=price, days=days, features=parse_features(parts[3]),
                                       description=parts[4] if len(parts) > 4 else ""), message.from_user.id)
    await message.reply_text("✅ <b>Plan created!</b>\n\n" + plan_text(plan, with_status=True))


@Client.on_message(filters.private & filters.text & filters.user(ADMINS) & wiz_filter, group=-2)
@final
async def wizard_input(client, message):
    uid = message.from_user.id
    st = WIZ[uid]
    text = message.text.strip()
    cmd = text.split()[0].lower().lstrip("/").split("@")[0] if text.startswith("/") else None
    if cmd == "cancel":
        WIZ.pop(uid, None)
        await message.reply_text("🚫 Plan creation cancelled.")
        return
    if cmd and cmd != "skip":          # some other command -> leave the wizard, let that command run
        WIZ.pop(uid, None)
        return False
    step, data = st["step"], st["data"]
    try:
        if step == "name":
            data["name"], st["step"] = text[:40], "price"
        elif step == "price":
            data["price"] = float(text)
            if data["price"] <= 0:
                raise ValueError
            st["step"] = "days"
        elif step == "days":
            data["days"] = int(text)
            if data["days"] <= 0:
                raise ValueError
            st["step"] = "features"
        elif step == "features":
            data["features"] = parse_features(text)
            if not data["features"]:
                raise ValueError
            st["step"] = "desc"
        elif step == "desc":
            data["description"] = "" if cmd == "skip" else text[:300]
            WIZ.pop(uid, None)
            plan = await create_plan_from(data, uid)
            return await message.reply_text("✅ <b>Plan created!</b> Users can buy it now.\n\n"
                                            + plan_text(plan, with_status=True))
    except ValueError:
        return await message.reply_text("⚠️ Invalid value, please try again.\n\n" + WIZ_STEPS[step])
    await message.reply_text(WIZ_STEPS[st["step"]])


def manage_markup(plans):
    rows = []
    for p in plans:
        rows.append([Btn(f"{'🟢' if p.get('active') else '🔴'} #{p['plan_id']} {p['name']} • {money(p['price'])}",
                         callback_data=f"mp_tg_{p['plan_id']}"),
                     Btn("🗑", callback_data=f"mp_del_{p['plan_id']}")])
    rows.append([Btn("❌ Close", callback_data="close_data")])
    return Markup(rows)


MANAGE_HELP = ("🛠 <b>Manage plans</b>\nTap a plan to enable/disable it, 🗑 to delete.\n"
               "Edit: <code>/editplan ID name|price|days|features|desc value</code>\nAdd: /addplan")


@Client.on_message(filters.command(["manageplans", "allplans"]) & filters.user(ADMINS), group=-1)
@final
async def manageplans_cmd(client, message):
    plans = await db.get_plans(only_active=False)
    if not plans:
        await message.reply_text("No plans yet. Create one with /addplan")
    else:
        body = "\n\n".join(plan_text(p, with_status=True) for p in plans)
        await message.reply_text(body[:3500], reply_markup=manage_markup(plans))


@Client.on_callback_query(filters.regex(r"^mp_(tg|del|delc)_(\w+)$"), group=-1)
@final
async def manage_cb(client, query):
    if not is_admin(query.from_user):
        await query.answer("Admins only.", show_alert=True)
        return
    action, plan_id = query.matches[0].group(1), query.matches[0].group(2)
    plan = await db.get_plan(plan_id)
    if not plan:
        await query.answer("Plan not found.", show_alert=True)
        return
    if action == "tg":
        await db.update_plan(plan_id, {"active": not plan.get("active")})
        await query.answer("Updated ✔️")
    elif action == "del":
        await query.answer()
        await query.message.edit_reply_markup(Markup([[Btn(f"⚠️ Yes, delete #{plan_id} {plan['name']}", callback_data=f"mp_delc_{plan_id}")],
                                                      [Btn("↩️ No, keep it", callback_data=f"mp_tg_{plan_id}")]]))
        return
    else:
        await db.delete_plan(plan_id)
        await query.answer("Deleted 🗑")
    plans = await db.get_plans(only_active=False)
    if plans:
        body = "\n\n".join(plan_text(p, with_status=True) for p in plans)
        try:
            await query.message.edit_text(body[:3500], reply_markup=manage_markup(plans))
        except MessageNotModified:
            pass
    else:
        await query.message.edit_text("No plans left. Create one with /addplan")


@Client.on_message(filters.command("editplan") & filters.user(ADMINS), group=-1)
@final
async def editplan_cmd(client, message):
    parts = message.text.split(None, 3)
    usage = "Usage: <code>/editplan ID name|price|days|features|desc new value</code>"
    if len(parts) < 4:
        return await message.reply_text(usage)
    _, plan_id, field, value = parts
    field = field.lower()
    try:
        if field == "name":
            upd = {"name": value[:40]}
        elif field == "price":
            upd = {"price": float(value)}
            assert upd["price"] > 0
        elif field == "days":
            upd = {"days": int(value)}
            assert upd["days"] > 0
        elif field in ("features", "feature"):
            upd = {"features": parse_features(value)}
        elif field in ("desc", "description"):
            upd = {"description": value[:300]}
        else:
            return await message.reply_text(usage)
    except (ValueError, AssertionError):
        return await message.reply_text("❌ Invalid value.\n" + usage)
    if not await db.update_plan(plan_id, upd):
        return await message.reply_text("❌ Plan not found.")
    await message.reply_text("✅ Updated.\n\n" + plan_text(await db.get_plan(plan_id), with_status=True))


@Client.on_message(filters.command(["delplan", "toggleplan"]) & filters.user(ADMINS), group=-1)
@final
async def delplan_cmd(client, message):
    if len(message.command) != 2:
        return await message.reply_text(f"Usage: <code>/{message.command[0]} PLAN_ID</code>  (see /manageplans)")
    plan = await db.get_plan(message.command[1])
    if not plan:
        return await message.reply_text("❌ Plan not found.")
    if message.command[0] == "delplan":
        await db.delete_plan(plan["plan_id"])
        await message.reply_text(f"🗑 Deleted plan #{plan['plan_id']} {esc(plan['name'])}.")
    else:
        await db.update_plan(plan["plan_id"], {"active": not plan.get("active")})
        await message.reply_text(f"{'🔴 Disabled' if plan.get('active') else '🟢 Enabled'} plan #{plan['plan_id']} {esc(plan['name'])}.")


# --------------------------------------------------------------------------- admin: payment settings
@Client.on_message(filters.command("setpayment") & filters.user(ADMINS), group=-1)
@final
async def setpayment_cmd(client, message):
    parts = message.text.split(None, 2)
    usage = ("<b>Payment settings</b>\n"
             "<code>/setpayment upi yourname@bank</code>\n"
             "<code>/setpayment name Payee Name</code>\n"
             "<code>/setpayment note Any extra instruction</code>\n"
             "<code>/setpayment qr</code> — send/reply to your QR <b>photo</b> with this command (or give an image URL)\n"
             "<code>/setpayment clear upi|name|note|qr</code>\n\nView: /paymentinfo")
    if len(parts) < 2:
        return await message.reply_text(usage)
    key = parts[1].lower()
    if key == "clear" and len(parts) == 3 and parts[2].lower() in ("upi", "name", "note", "qr"):
        await db.set_payment_setting(parts[2].lower(), "")
        return await message.reply_text(f"🧹 Cleared {parts[2].lower()}.")
    if key == "qr":
        src = message.reply_to_message or message
        if src.photo:
            await db.set_payment_setting("qr", src.photo.file_id)
            return await message.reply_text("✅ QR saved. Users will see it on the payment screen.")
        if len(parts) == 3 and parts[2].startswith("http"):
            await db.set_payment_setting("qr", parts[2].strip())
            return await message.reply_text("✅ QR URL saved.")
        return await message.reply_text("Reply to a photo with <code>/setpayment qr</code> (or add a direct image URL).")
    if key in ("upi", "name", "note") and len(parts) == 3:
        await db.set_payment_setting(key, parts[2].strip())
        return await message.reply_text(f"✅ {key.upper()} saved.\nSee /paymentinfo")
    await message.reply_text(usage)


@Client.on_message(filters.command("paymentinfo") & filters.user(ADMINS), group=-1)
@final
async def paymentinfo_cmd(client, message):
    s = await db.get_payment_settings()
    txt = ("💳 <b>Payment settings</b>\n\n"
           f"🏦 UPI ID: <code>{esc(s.get('upi') or UPI_ID or '— not set —')}</code>\n"
           f"👤 Payee: {esc(s.get('name') or UPI_NAME or '— not set —')}\n"
           f"🖼 QR: {'✅ set' if (s.get('qr') or UPI_QR) else '— not set —'}\n"
           f"ℹ️ Note: {esc(s.get('note') or '— none —')}\n"
           f"⚡ Razorpay auto-pay: {'✅ enabled' if RZP_ENABLED else '❌ off (set RAZORPAY_KEY_ID / RAZORPAY_KEY_SECRET)'}\n"
           f"🔔 Razorpay webhook: {'✅ configured' if RAZORPAY_WEBHOOK_SECRET else '— not configured (users tap “Check status”)'}")
    if s.get("qr") and not str(s["qr"]).startswith("http") or (not s.get("qr") and UPI_QR):
        try:
            await message.reply_photo(s.get("qr") or UPI_QR, caption=txt)
            return
        except Exception:
            pass
    await message.reply_text(txt)


# --------------------------------------------------------------------------- Razorpay (optional, automatic)
async def rzp_request(method, path, body=None):
    auth = aiohttp.BasicAuth(RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET)
    async with aiohttp.ClientSession(auth=auth, timeout=aiohttp.ClientTimeout(total=20)) as session:
        async with session.request(method, "https://api.razorpay.com/v1" + path, json=body) as resp:
            data = await resp.json(content_type=None)
            if resp.status >= 400:
                raise RuntimeError((data or {}).get("error", {}).get("description", f"HTTP {resp.status}"))
            return data


@Client.on_callback_query(filters.regex(r"^plan_rzp_(\w+)$"), group=-1)
@final
async def plan_rzp_cb(client, query):
    plan = await db.get_plan(query.matches[0].group(1))
    if not RZP_ENABLED or not plan or not plan.get("active"):
        await query.answer("Online payment is not available right now.", show_alert=True)
        return
    await query.answer("Creating your secure payment link…")
    pay = await db.create_payment(query.from_user.id, query.from_user.first_name, plan, "razorpay")
    try:
        link = await rzp_request("POST", "/payment_links", {
            "amount": int(round(float(plan["price"]) * 100)),
            "currency": "INR",
            "accept_partial": False,
            "reference_id": pay["payment_id"],
            "description": f"{plan['name']} premium plan ({days_text(plan['days'])})",
            "expire_by": int(time.time()) + max(PAYMENT_TIMEOUT_MIN, 20) * 60,
            "reminder_enable": False,
            "notes": {"payment_id": pay["payment_id"], "user_id": str(query.from_user.id)},
        })
    except Exception as e:
        logger.error("Razorpay link creation failed: %s", e)
        await db.transition_payment(pay["payment_id"], ("created",), "cancelled")
        await query.message.reply_text("⚠️ Could not create the payment link right now. Please try again later or use UPI.",
                                       quote=False)
        return
    await db.update_payment(pay["payment_id"], {"rp_link_id": link["id"], "rp_url": link["short_url"]})
    txt = (f"⚡ <b>Secure online payment</b>\n\n📦 {esc(plan['name'])} • {days_text(plan['days'])}\n"
           f"💰 Amount: <b>{money(plan['price'])}</b>\n🧾 Order: <code>{pay['payment_id']}</code>\n\n"
           f"1️⃣ Tap <b>Pay Now</b> and pay with UPI / Card / NetBanking.\n"
           f"2️⃣ Premium is activated automatically. If it doesn't arrive in a minute tap <b>Check payment status</b>.\n"
           f"⏱ Link valid for {max(PAYMENT_TIMEOUT_MIN, 20)} minutes.")
    markup = Markup([[Btn(f"💳 Pay Now • {money(plan['price'])}", url=link["short_url"])],
                     [Btn("🔄 Check payment status", callback_data=f"plan_chk_{pay['payment_id']}")],
                     [Btn("❌ Cancel", callback_data=f"plan_cancel_{pay['payment_id']}")]])
    await show(query, txt, markup)


async def process_rzp_entity(client, entity):
    """Activate premium if this Razorpay payment link entity is genuinely paid for the right amount."""
    pay = await db.get_payment(entity.get("reference_id", ""))
    if not pay or pay["method"] != "razorpay" or pay.get("rp_link_id") != entity.get("id"):
        return None
    if entity.get("status") != "paid":
        return None
    if int(entity.get("amount_paid", 0)) < int(round(float(pay["amount"]) * 100)):
        logger.warning("Razorpay amount mismatch for %s", pay["payment_id"])
        return None
    done, _ = await finalize_payment(client, pay["payment_id"], ("created", "awaiting_proof"), "razorpay")
    return done


@Client.on_callback_query(filters.regex(r"^plan_chk_(\w+)$"), group=-1)
@final
async def plan_chk_cb(client, query):
    pay = await db.get_payment(query.matches[0].group(1))
    if not pay or pay["user_id"] != query.from_user.id or not pay.get("rp_link_id"):
        return await query.answer("Order not found.", show_alert=True)
    if pay["status"] == "approved":
        return await query.answer("✅ Already activated! See /myplan", show_alert=True)
    try:
        entity = await rzp_request("GET", f"/payment_links/{pay['rp_link_id']}")
    except Exception as e:
        logger.error("Razorpay status check failed: %s", e)
        return await query.answer("Could not check right now, try again in a moment.", show_alert=True)
    if entity.get("status") == "paid" and await process_rzp_entity(client, entity):
        return await query.answer("🎉 Payment received! Premium activated.", show_alert=True)
    if entity.get("status") in ("expired", "cancelled"):
        await db.transition_payment(pay["payment_id"], ("created",), "expired")
        return await query.answer("This payment link has expired. Please start again from /plans", show_alert=True)
    await query.answer("Payment not received yet. If you just paid, wait a few seconds and try again.", show_alert=True)


@routes.post("/razorpay/webhook")
async def razorpay_webhook(request):
    if not RAZORPAY_WEBHOOK_SECRET:
        return web.Response(status=503, text="webhook not configured")
    body = await request.read()
    expected = hmac.new(RAZORPAY_WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, request.headers.get("X-Razorpay-Signature", "")):
        return web.Response(status=400, text="bad signature")
    try:
        event = json.loads(body)
        if event.get("event") == "payment_link.paid":
            from lazybot import LazyPrincessBot
            entity = event["payload"]["payment_link"]["entity"]
            await process_rzp_entity(LazyPrincessBot, entity)
    except Exception:
        logger.exception("Razorpay webhook processing failed")
        return web.Response(status=500, text="error")   # Razorpay will retry
    return web.Response(text="ok")


# --------------------------------------------------------------------------- expiry reminders (started from bot.py)
async def expiry_watcher(client, interval=1800):
    while True:
        try:
            now = datetime.datetime.utcnow()
            for u in await db.users_expired(now):
                await db.users.update_one({"id": u["id"]}, {"$set": {"expiry_time": None, "reminded_for": None}})
                try:
                    await client.send_message(
                        u["id"], "⌛ <b>Your premium access has ended.</b>\n\nRenew anytime to remove ads & get direct files 👇",
                        reply_markup=Markup([[Btn("💎 See Premium Plans", callback_data="plan_list")]]))
                except Exception:
                    pass
                await asyncio.sleep(0.1)
            for u in await db.users_expiring_between(now, now + datetime.timedelta(hours=24)):
                is_trial = u.get("has_free_trial") and not u.get("plan_name")
                if is_trial or u.get("reminded_for") == u["expiry_time"]:
                    continue
                await db.users.update_one({"id": u["id"]}, {"$set": {"reminded_for": u["expiry_time"]}})
                try:
                    await client.send_message(
                        u["id"], f"⏰ <b>Your premium expires in {left_text(u['expiry_time'])}</b> "
                                 f"({fmt_dt(u['expiry_time'])}).\n\nRenew now — new days are added on top of your remaining time.",
                        reply_markup=Markup([[Btn("🔄 Renew Now", callback_data="plan_list")]]))
                except Exception:
                    pass
                await asyncio.sleep(0.1)
        except Exception:
            logger.exception("expiry_watcher error")
        await asyncio.sleep(interval)
