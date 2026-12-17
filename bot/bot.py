from __future__ import annotations

import asyncio
import os

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    MenuButtonWebApp,
    Message,
    WebAppInfo,
)

BOT_TOKEN = os.environ["BOT_TOKEN"]
BOARD_ID = os.getenv("BOARD_ID", "main").strip() or "main"
WEB_APP_URL = os.environ.get(
    "WEB_APP_URL",
    f"https://splusscoreboard.github.io/Scoreboard/?board={BOARD_ID}",
)


def remote_kb(url: str = WEB_APP_URL) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Открыть пульт табло", web_app=WebAppInfo(url=url))]
        ]
    )


async def on_startup(bot: Bot) -> None:
    await bot.set_chat_menu_button(
        menu_button=MenuButtonWebApp(
            text="Пульт",
            web_app=WebAppInfo(url=WEB_APP_URL),
        )
    )


async def open_remote(message: Message) -> None:
    await message.answer("Пульт управления табло:", reply_markup=remote_kb())


async def main() -> None:
    bot = Bot(token=BOT_TOKEN)
    dp = Dispatcher()
    dp.startup.register(on_startup)

    dp.message.register(open_remote, CommandStart())
    dp.message.register(open_remote, F.text)

    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
