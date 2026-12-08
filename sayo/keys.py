"""API keys for the cloud engines, kept in the macOS Keychain (never in Sayo's database)."""
import keyring

SERVICE = "Sayo"
PROVIDERS = {"claude": "Anthropic API key", "openai": "OpenAI API key"}


def get(provider: str) -> str | None:
    try:
        return keyring.get_password(SERVICE, provider) or None
    except Exception:  # noqa: BLE001 - Keychain locked or unavailable
        return None


def set(provider: str, key: str):  # noqa: A001
    if provider not in PROVIDERS:
        raise ValueError("unknown provider")
    key = (key or "").strip()
    if key:
        keyring.set_password(SERVICE, provider, key)
    else:
        clear(provider)


def clear(provider: str):
    try:
        keyring.delete_password(SERVICE, provider)
    except Exception:  # noqa: BLE001 - nothing stored
        pass


def masked(provider: str) -> str | None:
    k = get(provider)
    return f"…{k[-4:]}" if k else None
