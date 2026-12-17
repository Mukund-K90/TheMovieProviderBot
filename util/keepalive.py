import asyncio
import logging
import aiohttp
from info import URL, PING_INTERVAL


async def ping_server():
    """Ping our own public URL so free hosts (Render free tier) do not put the service to sleep."""
    while True:
        await asyncio.sleep(PING_INTERVAL)
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
                async with session.get(URL + "health") as resp:
                    logging.info("Keep-alive ping -> %s", resp.status)
        except asyncio.TimeoutError:
            logging.warning("Keep-alive: could not reach %s (timeout)", URL)
        except Exception as e:
            logging.warning("Keep-alive error: %s", e)
