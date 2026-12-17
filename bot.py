import asyncio
import logging
import logging.config
from datetime import date, datetime

import pytz
from aiohttp import web
from pyrogram import __version__, idle
from pyrogram.raw.all import layer

# ---- logging -------------------------------------------------------------
logging.config.fileConfig('logging.conf')
logging.getLogger().setLevel(logging.INFO)
logging.getLogger("pyrogram").setLevel(logging.ERROR)
logging.getLogger("imdbpy").setLevel(logging.ERROR)
logging.getLogger("aiohttp").setLevel(logging.ERROR)
logging.getLogger("aiohttp.web").setLevel(logging.ERROR)

from database.ia_filterdb import Media
from database.users_chats_db import db
from info import *
from utils import temp
from Script import script
from plugins import web_server
from lazybot import LazyPrincessBot
from lazybot.clients import initialize_clients
from util.keepalive import ping_server


async def Lazy_start():
    print('\nInitializing The Movie Provider Bot')

    # Pyrogram loads every file inside /plugins by itself (plugins={"root": "plugins"}),
    # so there is no need to import them manually a second time.
    await LazyPrincessBot.start()
    bot_info = await LazyPrincessBot.get_me()
    await initialize_clients()

    if KEEP_ALIVE:
        asyncio.create_task(ping_server())

    from plugins.plans import expiry_watcher
    asyncio.create_task(expiry_watcher(LazyPrincessBot))

    b_users, b_chats = await db.get_banned()
    temp.BANNED_USERS = b_users
    temp.BANNED_CHATS = b_chats
    await Media.ensure_indexes()
    await db.ensure_indexes()

    temp.ME = bot_info.id
    temp.U_NAME = bot_info.username
    temp.B_NAME = bot_info.first_name
    LazyPrincessBot.username = '@' + bot_info.username
    logging.info(f"{bot_info.first_name} with Pyrogram v{__version__} (Layer {layer}) started on {bot_info.username}.")
    logging.info(LOG_STR)
    logging.info(script.LOGO)

    tz = pytz.timezone('Asia/Kolkata')
    now = datetime.now(tz)
    try:
        await LazyPrincessBot.send_message(
            chat_id=LOG_CHANNEL,
            text=script.RESTART_TXT.format(date.today(), now.strftime("%H:%M:%S %p")),
        )
    except Exception as e:  # a wrong LOG_CHANNEL must not stop the bot from running
        logging.error(f"Could not send start message to LOG_CHANNEL ({LOG_CHANNEL}): {e}")

    # Web server: needed by Render (health check / open port) and for stream links + payment webhook
    runner = web.AppRunner(await web_server())
    await runner.setup()
    await web.TCPSite(runner, BIND_ADRESS, PORT).start()
    logging.info(f"Web server listening on {BIND_ADRESS}:{PORT}")

    await idle()
    await LazyPrincessBot.stop()


if __name__ == '__main__':
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        loop.run_until_complete(Lazy_start())
    except KeyboardInterrupt:
        logging.info('Service Stopped Bye 👋')
