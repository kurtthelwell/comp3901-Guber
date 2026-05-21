"""
Entry point — run with: python run.py
"""
from dotenv import load_dotenv
load_dotenv()

from app.routes import create_app

app = create_app()

if __name__ == "__main__":
    import os
    debug = os.environ.get("FLASK_DEBUG", "false").lower() == "true"
    app.run(host="0.0.0.0", port=5000, debug=debug)
