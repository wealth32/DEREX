import os
from dotenv import load_dotenv

load_dotenv()

from derex import create_app
from derex.extensions import socketio

app = create_app()

if __name__ == "__main__":
    socketio.run(
        app,
        debug=os.getenv("FLASK_DEBUG", "false").lower() == "true",
        host="127.0.0.1",
        port=5000,
        allow_unsafe_werkzeug=True,
    )
