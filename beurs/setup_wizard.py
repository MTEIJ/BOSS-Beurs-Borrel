"""First-run questions: creates config.yaml (and the key files) so nobody has to edit YAML."""
from __future__ import annotations

import random
import re
from pathlib import Path

LINE = "  " + "-" * 58


def _ask(question: str, default: str = "") -> str:
    hint = f" [{default}]" if default else ""
    try:
        answer = input(f"  {question}{hint}: ").strip()
    except EOFError:
        answer = ""
    return answer or default


def _yes(question: str, default: bool = False) -> bool:
    a = _ask(question + (" (Y/n)" if default else " (y/N)")).lower()
    return default if not a else a.startswith(("y", "j"))


def _set(text: str, key: str, value: str) -> str:
    """Replace the first `key: ...` line (keeps the comments in the file)."""
    pattern = re.compile(rf"^(\s*{re.escape(key)}:)[^\n#]*?(\s*#.*)?$", re.M)
    if not pattern.search(text):
        raise KeyError(key)
    return pattern.sub(lambda m: f"{m.group(1)} {value}{m.group(2) or ''}", text, count=1)


def _q(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def run_wizard(config_path: Path) -> None:
    base = config_path.parent
    text = (base / "config.example.yaml").read_text(encoding="utf-8")

    print(f"""
{LINE}
   BOSS Beurs Borrel - first-time setup
   Answer a few questions (press Enter to accept the [default]).
   You can change everything later in config.yaml.
{LINE}
""")
    rnd = random.SystemRandom()
    pin = _ask("Admin PIN for the control panel (at least 6 digits)", f"{rnd.randint(0, 999999):06d}")
    text = _set(text, "admin_pin", _q(pin))
    till = _ask("Till PIN for the bar tablet (can only sell, not change prices)", f"{rnd.randint(0, 999999):06d}")
    if till == pin:
        till = f"{rnd.randint(0, 999999):06d}"
        print(f"  Till PIN must differ from the admin PIN - using {till}")
    text = _set(text, "till_pin", _q(till))

    print("\n  ZETTLE - paste your Zettle API key, or press Enter for demo mode (fake sales).")
    print("  (my.zettle.com -> Apps -> API keys; scopes READ:PURCHASE + READ:PRODUCT,")
    print("   and WRITE:PRODUCT if the app may set the prices in the till)")
    key = _ask("Zettle API key")
    if key:
        (base / "zettle_api_key.txt").write_text(key.strip() + "\n", encoding="utf-8")
        write = _yes("Let the app change the prices in Zettle? (backup + restore are automatic)")
        text = _set(text, "mode", "zettle-write" if write else "zettle-read")
        cat = _ask("Only use this Zettle category (Enter = all products)")
        text = _set(text, "category", _q(cat))
    else:
        text = _set(text, "mode", "demo")

    print("\n  PUBLIC LINK - so guests can follow the market on their phone.")
    print("  Paste your Cloudflare tunnel token for a fixed link (e.g. beurs.mteij.nl),")
    print("  or press Enter for a free temporary link (changes each time you start).")
    token = _ask("Cloudflare tunnel token")
    if token:
        token = token.split()[-1]  # also accept the whole "cloudflared ... install <token>" line
        (base / "cloudflare_token.txt").write_text(token + "\n", encoding="utf-8")
        host = _ask("Public address set up in Cloudflare", "beurs.mteij.nl")
        host = host.removeprefix("https://").removeprefix("http://").strip("/")
        text = _set(text, "cloudflare_hostname", host)
        print("  -> In Cloudflare, the route for this address must point to  HTTP  localhost:8001")
    text = _set(text, "provider", "cloudflare")

    config_path.write_text(text, encoding="utf-8")
    print(f"\n  Saved {config_path.name}. Admin PIN: {pin}   Till PIN: {till}\n{LINE}\n")
