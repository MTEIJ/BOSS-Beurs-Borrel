"""Start the BOSS Beurs Borrel from source.

    python run.py              window (if pywebview is installed) or your browser
    python run.py --headless   only the servers; open http://127.0.0.1:8000 yourself

Settings: .env (keys, PINs, links - via the setup page) and the data/ folder (via the admin page).
"""
import sys

from beurs.main import main

if __name__ == "__main__":
    sys.exit(main())
