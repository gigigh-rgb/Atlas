from cryptography.fernet import Fernet, InvalidToken


class TokenVault:
    """Шифрует токены Playerok перед записью в базу."""

    def __init__(self, key: str):
        try:
            self._fernet = Fernet(key.encode())
        except (ValueError, TypeError) as exc:
            raise SystemExit("SECRET_KEY некорректен. Сгенерируй: python crypto.py") from exc

    def encrypt(self, value: str) -> str:
        return self._fernet.encrypt(value.encode()).decode()

    def decrypt(self, value: str):
        try:
            return self._fernet.decrypt(value.encode()).decode()
        except InvalidToken:
            return None  # ключ сменили или данные повреждены


if __name__ == "__main__":
    print(Fernet.generate_key().decode())
