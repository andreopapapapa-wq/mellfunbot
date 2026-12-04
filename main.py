import os
import threading
from flask import Flask
from bot import dp, bot
import asyncio

app = Flask(__name__)

@app.route('/')
def health():
    return "Bot is running"

def run_bot():
    asyncio.run(dp.start_polling(bot))

if __name__ == "__main__":
    threading.Thread(target=run_bot, daemon=True).start()
    port = int(os.environ.get("PORT", 8080))
    app.run(host="0.0.0.0", port=port)