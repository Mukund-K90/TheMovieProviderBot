"""Offline end-to-end test of the plan / payment flow (no Telegram, in-memory MongoDB).
Run:  pip install pytest mongomock-motor  &&  API_ID=1 API_HASH=x BOT_TOKEN=1:x DATABASE_URI=mongodb://x DATABASE_NAME=t ADMINS=111 LOG_CHANNEL=-100 pytest -q tests
"""
import asyncio, datetime, hashlib, hmac, json, re, sys, os
from unittest.mock import AsyncMock, MagicMock

import pytest
from mongomock_motor import AsyncMongoMockClient
from pyrogram import StopPropagation

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from database.users_chats_db import db
import plugins.plans as plans


@pytest.fixture(autouse=True)
def fresh_db():
    client = AsyncMongoMockClient()
    db._client = client
    d = client["test"]
    db.db = d
    db.col, db.grp, db.users, db.req = d.users, d.groups, d.uersz, d.requests
    db.plans, db.payments, db.counters, db.bsettings = d.plans, d.payments, d.counters, d.bot_settings
    plans.WIZ.clear()


def run(coro):
    try:
        return asyncio.get_event_loop().run_until_complete(coro)
    except StopPropagation:
        return "stopped"


def make_msg(text, uid=111, name="Admin", photo=False):
    m = MagicMock()
    m.text, m.caption, m.photo, m.document = text, None, None, None
    # Pyrogram strips the leading "/" from message.command[0]
    m.command = ([text.split()[0].lstrip("/")] + text.split()[1:]) if text.startswith("/") else None
    m.from_user.id, m.from_user.first_name, m.from_user.username = uid, name, None
    m.from_user.mention = f"<a>{name}</a>"
    m.chat.id = uid
    m.reply_text = AsyncMock()
    m.reply_to_message = None
    if photo:
        m.text = None
        m.photo = MagicMock(); m.photo.file_id = "FILEID123"
        m.caption = "UTR 123456789012"
    return m


def make_query(data, uid=555, name="Buyer"):
    q = MagicMock()
    q.data = data
    q.matches = [re.match(r".*", data)]
    q.from_user.id, q.from_user.first_name, q.from_user.username = uid, name, None
    q.from_user.mention = f"<a>{name}</a>"
    q.answer = AsyncMock()
    q.message.chat.id = uid
    q.message.photo = q.message.document = q.message.video = q.message.animation = None
    q.message.edit_text = AsyncMock(); q.message.reply_text = AsyncMock(); q.message.delete = AsyncMock()
    q.message.edit_caption = AsyncMock(); q.message.edit_reply_markup = AsyncMock()
    q.message.caption = None; q.message.text = "x"
    return q


def cb(pattern, data, uid=555, name="Buyer"):
    q = make_query(data, uid, name)
    q.matches = [re.match(pattern, data)]
    return q


client = MagicMock()
client.send_message = AsyncMock(); client.send_photo = AsyncMock(); client.send_document = AsyncMock()


def test_plan_crud_and_listing():
    run(plans.addplan_cmd(client, make_msg("/addplan Gold | 180 | 90 | No ads; Direct files; Fast support | Best value")))
    run(plans.addplan_cmd(client, make_msg("/addplan Bronze | 10 | 7 | No ads")))
    p = run(db.get_plans())
    assert [x["name"] for x in p] == ["Bronze", "Gold"]          # sorted by price
    assert p[1]["features"] == ["No ads", "Direct files", "Fast support"] and p[1]["days"] == 90
    # bad input must not crash or create
    m = make_msg("/addplan Broken | abc | 1 | x"); run(plans.addplan_cmd(client, m))
    assert len(run(db.get_plans())) == 2 and "Format" in m.reply_text.call_args[0][0]
    # edit / toggle / delete
    run(plans.editplan_cmd(client, make_msg("/editplan 1 price 200")))
    assert run(db.get_plan("1"))["price"] == 200
    run(plans.editplan_cmd(client, make_msg("/editplan 1 features A; B")))
    assert run(db.get_plan("1"))["features"] == ["A", "B"]
    run(plans.delplan_cmd(client, make_msg("/toggleplan 2")))
    assert [x["name"] for x in run(db.get_plans())] == ["Gold"]
    run(plans.delplan_cmd(client, make_msg("/delplan 2")))
    assert run(db.get_plan("2")) is None
    # user screen
    txt, markup = run(plans.plans_screen("u", 555))
    assert "Gold" in txt and markup.inline_keyboard[0][0].callback_data == "plan_view_1"


def test_wizard():
    run(plans.addplan_cmd(client, make_msg("/addplan")))
    assert 111 in plans.WIZ
    for answer in ["Platinum", "250", "180", "No ads\nDirect files", "/skip"]:
        run(plans.wizard_input(client, make_msg(answer)))
    assert 111 not in plans.WIZ
    pl = run(db.get_plans())[0]
    assert (pl["name"], pl["price"], pl["days"], pl["features"]) == ("Platinum", 250.0, 180, ["No ads", "Direct files"])
    # invalid number re-asks, /cancel aborts
    run(plans.addplan_cmd(client, make_msg("/addplan")))
    run(plans.wizard_input(client, make_msg("X")))
    m = make_msg("abc"); run(plans.wizard_input(client, m)); assert "Invalid" in m.reply_text.call_args[0][0]
    run(plans.wizard_input(client, make_msg("/cancel"))); assert 111 not in plans.WIZ


def test_manual_upi_purchase_and_approval():
    run(plans.addplan_cmd(client, make_msg("/addplan Silver | 60 | 30 | No ads")))
    run(plans.setpayment_cmd(client, make_msg("/setpayment upi shop@upi")))
    run(plans.setpayment_cmd(client, make_msg("/setpayment name Movie Shop")))
    q = cb(r"^plan_buy_(\w+)$", "plan_buy_1"); run(plans.plan_buy_cb(client, q))
    assert any("plan_upi_1" == b.callback_data for r in q.message.edit_text.call_args[1]["reply_markup"].inline_keyboard for b in r)
    client.send_message.reset_mock()
    q = cb(r"^plan_upi_(\w+)$", "plan_upi_1"); run(plans.plan_upi_cb(client, q))
    assert "shop@upi" in client.send_message.call_args[0][1]
    pay = run(db.payments.find_one({}))
    assert pay["status"] == "created" and pay["amount"] == 60
    pid = pay["payment_id"]
    # someone else cannot hijack the order
    q = cb(r"^plan_paid_(\w+)$", f"plan_paid_{pid}", uid=999); run(plans.plan_paid_cb(client, q))
    assert "not active" in q.answer.call_args[0][0]
    # owner clicks paid -> awaiting proof -> screenshot
    q = cb(r"^plan_paid_(\w+)$", f"plan_paid_{pid}"); run(plans.plan_paid_cb(client, q))
    assert run(db.get_payment(pid))["status"] == "awaiting_proof"
    client.send_photo.reset_mock()
    m = make_msg("", uid=555, photo=True); run(plans.receive_proof(client, m))
    pay = run(db.get_payment(pid)); assert pay["status"] == "pending" and pay["utr"].startswith("UTR")
    assert client.send_photo.call_count >= 1                      # admins got the screenshot + buttons
    # non-admin cannot approve
    q = cb(r"^pay_(ok|no)_(\w+)$", f"pay_ok_{pid}", uid=777); run(plans.review_cb(client, q))
    assert "Only" in q.answer.call_args[0][0] and run(db.get_payment(pid))["status"] == "pending"
    # admin approves
    q = cb(r"^pay_(ok|no)_(\w+)$", f"pay_ok_{pid}", uid=111, name="Admin"); run(plans.review_cb(client, q))
    assert run(db.get_payment(pid))["status"] == "approved"
    assert run(db.has_premium_access(555)) is True
    exp1 = run(db.get_user(555))["expiry_time"]
    assert 29.9 < (exp1 - datetime.datetime.utcnow()).total_seconds() / 86400 <= 30
    # double click => no double activation
    q = cb(r"^pay_(ok|no)_(\w+)$", f"pay_ok_{pid}", uid=111); run(plans.review_cb(client, q))
    assert "Already processed" in q.answer.call_args[0][0]
    assert run(db.get_user(555))["expiry_time"] == exp1
    # buying again extends on top of remaining time
    expiry2 = run(db.activate_premium(555, 30, "Silver"))
    assert 59.9 < (expiry2 - datetime.datetime.utcnow()).total_seconds() / 86400 <= 60
    stats = run(db.sales_stats())
    assert stats["all"] == (1, 60) and stats["premium_active"] == 1 and stats["by_plan"][0]["_id"] == "Silver"


def test_reject_and_cancel():
    run(plans.addplan_cmd(client, make_msg("/addplan Silver | 60 | 30 | x")))
    plan = run(db.get_plan("1"))
    pay = run(db.create_payment(555, "B", plan, "upi"))
    run(db.update_payment(pay["payment_id"], {"status": "pending"}))
    q = cb(r"^pay_(ok|no)_(\w+)$", f"pay_no_{pay['payment_id']}", uid=111); run(plans.review_cb(client, q))
    assert run(db.get_payment(pay["payment_id"]))["status"] == "rejected" and not run(db.has_premium_access(555))
    p2 = run(db.create_payment(555, "B", plan, "upi"))
    q = cb(r"^plan_cancel_(\w+)$", f"plan_cancel_{p2['payment_id']}"); run(plans.plan_cancel_cb(client, q))
    assert run(db.get_payment(p2["payment_id"]))["status"] == "cancelled"


def test_razorpay_webhook_and_check(monkeypatch):
    run(plans.addplan_cmd(client, make_msg("/addplan Silver | 60 | 30 | x")))
    plan = run(db.get_plan("1"))
    pay = run(db.create_payment(555, "B", plan, "razorpay"))
    run(db.update_payment(pay["payment_id"], {"rp_link_id": "plink_1"}))
    monkeypatch.setattr(plans, "RAZORPAY_WEBHOOK_SECRET", "whsec")
    monkeypatch.setattr("lazybot.LazyPrincessBot", client, raising=False)

    def make_req(body, secret="whsec"):
        req = MagicMock()
        req.read = AsyncMock(return_value=body)
        req.headers = {"X-Razorpay-Signature": hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()}
        return req
    entity = {"id": "plink_1", "reference_id": pay["payment_id"], "status": "paid", "amount_paid": 6000}
    body = json.dumps({"event": "payment_link.paid", "payload": {"payment_link": {"entity": entity}}}).encode()
    # wrong signature rejected
    assert run(plans.razorpay_webhook(make_req(body, "wrong"))).status == 400
    assert not run(db.has_premium_access(555))
    # underpaid rejected
    bad = dict(entity, amount_paid=100)
    b2 = json.dumps({"event": "payment_link.paid", "payload": {"payment_link": {"entity": bad}}}).encode()
    assert run(plans.razorpay_webhook(make_req(b2))).status == 200 and not run(db.has_premium_access(555))
    # correct => activated, retry is idempotent
    assert run(plans.razorpay_webhook(make_req(body))).status == 200 and run(db.has_premium_access(555))
    exp = run(db.get_user(555))["expiry_time"]
    assert run(plans.razorpay_webhook(make_req(body))).status == 200
    assert run(db.get_user(555))["expiry_time"] == exp


def test_dispatch_registration_and_no_group_conflicts():
    """Every handler of plans.py is registered once and old premium commands are gone."""
    import importlib
    from lazybot import LazyPrincessBot
    LazyPrincessBot.load_plugins()
    run(asyncio.sleep(0.2))          # Pyrogram registers handlers via loop tasks
    cmds = {}

    def collect(flt):
        if flt is None:
            return []
        found = list(getattr(flt, "commands", None) or [])
        for attr in ("base", "other"):
            found += collect(getattr(flt, attr, None))
        return found
    for group, handlers in LazyPrincessBot.dispatcher.groups.items():
        for h in handlers:
            for c in collect(h.filters):
                cmds.setdefault(c, []).append((group, h.callback.__module__))
    for c in ("plans", "myplan", "addplan", "approve", "sales", "setpayment"):
        assert c in cmds, c
    assert all(mod == "plugins.plans" for _, mod in cmds["myplan"])
    assert len(cmds["myplan"]) == 1
