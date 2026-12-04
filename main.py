"""Точка входа для хостингов, которые запускают main.py.

Веб-сервер для проверки живости поднимается внутри bot.py (если задана переменная PORT),
поэтому Flask больше не нужен.
"""
import asyncio

from bot import main

if __name__ == "__main__":
    asyncio.run(main())
