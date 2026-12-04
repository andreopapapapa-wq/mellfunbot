import os
import threading
from flask import Flask
from bot import dp, bot
import asyncio

app = Flask(__name__)

@app.route('/')
def health():
    return "Bot is running"

def run_flask():
    # Flask запускаем в фоне, чтобы он не мешал боту
    port = int(os.environ.get("PORT", 8080))
    app.run(host="0.0.0.0", port=port)

async def run_bot():
    # Бот запускается в ГЛАВНОМ потоке, как требует Python
    await dp.start_polling(bot)

if __name__ == "__main__":
    # 1. Сначала запускаем Flask в отдельном потоке
    threading.Thread(target=run_flask, daemon=True).start()
    # 2. А бота запускаем в главном потоке
    asyncio.run(run_bot())
