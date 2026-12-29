"""Machine-specific settings. The credential file is read only by its consumers."""
import json
from pathlib import Path
import re


def read(path):
    """An unconfigured checkout can run tests, but cannot pair a bot."""
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
        name = data['telegram_bot'].strip().lower().removeprefix('@')
        keys = Path(data['key_file']).expanduser()
        if not re.fullmatch(r'[a-z0-9_]{2,29}bot', name) or not keys.is_absolute():
            raise ValueError
    except FileNotFoundError:
        return '', None
    except (AttributeError, KeyError, OSError, TypeError, ValueError, RuntimeError):
        raise ValueError('Check telegram_bot and key_file in .env.local.json.') from None
    return name, keys


BOT_NAME, KEYS = read(Path(__file__).resolve().parents[1] / '.env.local.json')
