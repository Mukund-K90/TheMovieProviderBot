# SPECIAL THANKS TO [Rishikesh Sharma] @Rk_botowner FOR THESE AMAZING CODES
# SPECIAL THANKS TO @DeletedFromEarth FOR MODIFYING THESE AMAZING CODES

from datetime import timedelta
import pytz
import datetime, time
from Script import script 
from info import ADMINS, PREMIUM_LOGS
from utils import get_seconds
from database.users_chats_db import db 
from pyrogram import Client, filters 
from pyrogram.errors.exceptions.bad_request_400 import MessageTooLong
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup


IST = pytz.timezone("Asia/Kolkata")


def _ist(dt):
    """Expiry times are stored as naive UTC in MongoDB."""
    return pytz.utc.localize(dt).astimezone(IST)


def _fmt(dt):
    return _ist(dt).strftime("%d-%m-%Y\n⏱️ ᴇxᴘɪʀʏ ᴛɪᴍᴇ : %I:%M:%S %p")


def _left(dt):
    secs = max(int((dt - datetime.datetime.utcnow()).total_seconds()), 0)
    d, rem = divmod(secs, 86400)
    h, rem = divmod(rem, 3600)
    return f"{d} days, {h} hours, {rem // 60} minutes"


@Client.on_message(filters.command("remove_premium") & filters.user(ADMINS))
async def remove_premium(client, message):
    if len(message.command) == 2:
        user_id = int(message.command[1])
        if await db.remove_premium_access(user_id):
            await message.reply_text("ᴜꜱᴇʀ ʀᴇᴍᴏᴠᴇᴅ ꜱᴜᴄᴄᴇꜱꜱꜰᴜʟʟʏ !")
            try:
                await client.send_message(
                    chat_id=user_id,
                    text="<b>ʏᴏᴜʀ ᴘʀᴇᴍɪᴜᴍ ᴀᴄᴄᴇss ʜᴀs ʙᴇᴇɴ ʀᴇᴍᴏᴠᴇᴅ.\nᴛʜᴀɴᴋ ʏᴏᴜ ꜰᴏʀ ᴜsɪɴɢ ᴏᴜʀ sᴇʀᴠɪᴄᴇ 😊\nᴄʟɪᴄᴋ ᴏɴ /plans ᴛᴏ ᴄʜᴇᴄᴋ ᴏᴜᴛ ᴘʟᴀɴꜱ.</b>")
            except Exception:
                pass
        else:
            await message.reply_text("ᴜɴᴀʙʟᴇ ᴛᴏ ʀᴇᴍᴏᴠᴇ ᴜꜱᴇʀ !\nᴀʀᴇ ʏᴏᴜ ꜱᴜʀᴇ, ɪᴛ ᴡᴀꜱ ᴀ ᴘʀᴇᴍɪᴜᴍ ᴜꜱᴇʀ ɪᴅ ?")
    else:
        await message.reply_text("ᴜꜱᴀɢᴇ : /remove_premium user_id")


@Client.on_message(filters.command("get_premium") & filters.user(ADMINS))
async def get_premium(client, message):
    if len(message.command) != 2:
        return await message.reply_text("ᴜꜱᴀɢᴇ : /get_premium user_id")
    user_id = int(message.command[1])
    data = await db.get_user(user_id)
    exp = data.get("expiry_time") if data else None
    if isinstance(exp, datetime.datetime) and exp > datetime.datetime.utcnow():
        await message.reply_text(
            f"⚜️ ᴘʀᴇᴍɪᴜᴍ ᴜꜱᴇʀ ᴅᴀᴛᴀ :\n\n⚡ ᴜꜱᴇʀ ɪᴅ : <code>{user_id}</code>\n"
            f"📦 ᴘʟᴀɴ : {data.get('plan_name') or 'Premium'}\n⏰ ᴛɪᴍᴇ ʟᴇꜰᴛ : {_left(exp)}\n⌛️ ᴇxᴘɪʀʏ ᴅᴀᴛᴇ : {_fmt(exp)}")
    else:
        await message.reply_text("ɴᴏ ᴀᴄᴛɪᴠᴇ ᴘʀᴇᴍɪᴜᴍ ꜰᴏᴜɴᴅ ꜰᴏʀ ᴛʜɪꜱ ᴜꜱᴇʀ !")


@Client.on_message(filters.command("add_premium") & filters.user(ADMINS))
async def give_premium_cmd_handler(client, message):
    usage = ("Usage : /add_premium user_id time (e.g., '1 day for days', '1 hour for hours', or '1 min for minutes', "
             "or '1 month for months' or '1 year for year')")
    if len(message.command) != 4:
        return await message.reply_text(usage)
    user_id = int(message.command[1])
    time_text = message.command[2] + " " + message.command[3]
    seconds = await get_seconds(time_text)
    if seconds <= 0:
        return await message.reply_text("Invalid time format. Please use '1 day for days', '1 hour for hours', "
                                        "or '1 min for minutes', or '1 month for months' or '1 year for year'")
    expiry = await db.activate_premium(user_id, seconds / 86400, plan_name="Manual")
    joined = datetime.datetime.now(IST).strftime("%d-%m-%Y\n⏱️ ᴊᴏɪɴɪɴɢ ᴛɪᴍᴇ : %I:%M:%S %p")
    try:
        user = await client.get_users(user_id)
        who = user.mention
    except Exception:
        who = f"<code>{user_id}</code>"
    await message.reply_text(
        f"ᴘʀᴇᴍɪᴜᴍ ᴀᴅᴅᴇᴅ ꜱᴜᴄᴄᴇꜱꜱꜰᴜʟʟʏ ✅\n\n👤 ᴜꜱᴇʀ : {who}\n⚡ ᴜꜱᴇʀ ɪᴅ : <code>{user_id}</code>\n"
        f"⏰ ᴘʀᴇᴍɪᴜᴍ ᴀᴄᴄᴇꜱꜱ : <code>{time_text}</code>\n\n⏳ ᴊᴏɪɴɪɴɢ ᴅᴀᴛᴇ : {joined}\n\n⌛️ ᴇxᴘɪʀʏ ᴅᴀᴛᴇ : {_fmt(expiry)}",
        disable_web_page_preview=True)
    try:
        await client.send_message(
            user_id,
            f"👋 ʜᴇʏ {who},\nᴛʜᴀɴᴋ ʏᴏᴜ ꜰᴏʀ ᴘᴜʀᴄʜᴀꜱɪɴɢ ᴘʀᴇᴍɪᴜᴍ.\nᴇɴᴊᴏʏ !! ✨🎉\n\n⏰ ᴘʀᴇᴍɪᴜᴍ ᴀᴄᴄᴇꜱꜱ : <code>{time_text}</code>\n"
            f"⏳ ᴊᴏɪɴɪɴɢ ᴅᴀᴛᴇ : {joined}\n\n⌛️ ᴇxᴘɪʀʏ ᴅᴀᴛᴇ : {_fmt(expiry)}", disable_web_page_preview=True)
    except Exception:
        await message.reply_text("⚠️ Premium added, but the user could not be messaged (they must start the bot first).")
    try:
        await client.send_message(PREMIUM_LOGS, text=f"#Added_Premium\n\n⚡ ᴜꜱᴇʀ ɪᴅ : <code>{user_id}</code>\n"
                                  f"⏰ ᴘʀᴇᴍɪᴜᴍ ᴀᴄᴄᴇꜱꜱ : <code>{time_text}</code>\n\n⌛️ ᴇxᴘɪʀʏ ᴅᴀᴛᴇ : {_fmt(expiry)}")
    except Exception:
        pass


@Client.on_message(filters.command("premium_users") & filters.user(ADMINS))
async def premium_user(client, message):
    wait = await message.reply_text("<i>ꜰᴇᴛᴄʜɪɴɢ...</i>")
    now = datetime.datetime.utcnow()
    new = "⚜️ ᴘʀᴇᴍɪᴜᴍ ᴜꜱᴇʀꜱ ʟɪꜱᴛ :\n\n"
    count = 0
    async for u in db.users.find({"expiry_time": {"$gt": now}}).sort("expiry_time", 1):
        count += 1
        new += (f"{count}. <a href='tg://user?id={u['id']}'>{u['id']}</a>\n📦 {u.get('plan_name') or 'Premium'}\n"
                f"⏳ ᴇxᴘɪʀʏ ᴅᴀᴛᴇ : {_fmt(u['expiry_time'])}\n⏰ ᴛɪᴍᴇ ʟᴇꜰᴛ : {_left(u['expiry_time'])}\n\n")
    if not count:
        return await wait.edit_text("No active premium users.")
    try:
        await wait.edit_text(new)
    except MessageTooLong:
        with open('usersplan.txt', 'w+') as outfile:
            outfile.write(new.replace("<a href='tg://user?id=", "").replace("</a>", "").replace("'>", " "))
        await message.reply_document('usersplan.txt', caption="Paid Users:")
