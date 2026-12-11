"""Personal HTTP Basic accounts for Excel's read-only OData connection."""

import argparse
import base64
import binascii
import getpass
import hashlib
import hmac
import os
import secrets
import warnings

from psycopg.errors import UniqueViolation

from backend.db import connect


ITERATIONS = 600_000
REALM = 'Basic realm="Ryadom", charset="UTF-8"'


def valid_login(login):
    return (0 < len(login) <= 128 and login == login.strip() and ":" not in login
            and all(c.isprintable() for c in login))


def valid_password(password):
    return (0 < len(password.encode("utf-8")) <= 1024
            and not any(ord(c) < 32 or ord(c) == 127 for c in password))


def password_hash(password, salt, iterations):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)


def new_hash(password):
    if not valid_password(password):
        raise ValueError("Введите непустой пароль до 1024 байт без управляющих символов.")
    salt = secrets.token_bytes(16)
    return salt, ITERATIONS, password_hash(password, salt, ITERATIONS)


def credentials(header):
    if not header or len(header) > 4096:
        return None
    scheme, _, encoded = header.partition(" ")
    if scheme.lower() != "basic":
        return None
    try:
        decoded = base64.b64decode(encoded.lstrip(" "), validate=True).decode("utf-8")
    except (ValueError, binascii.Error):
        return None
    login, separator, password = decoded.partition(":")
    if not separator or not valid_login(login) or not valid_password(password):
        return None
    return login, password


class Accounts:
    def __init__(self, dsn):
        self.dsn = dsn
        self._key = secrets.token_bytes(32)
        self._verified = {}

    def initialize(self, login=None, password=None):
        if bool(login) != bool(password):
            raise ValueError("Для первого запуска задайте вместе ODATA_USER и ODATA_PASSWORD.")
        with connect(self.dsn) as conn:
            conn.execute("SELECT pg_advisory_xact_lock(hashtext('ryadom:http_accounts'))")
            conn.execute("""CREATE TABLE IF NOT EXISTS public.http_accounts (
                login text PRIMARY KEY, salt bytea NOT NULL, iterations integer NOT NULL,
                password_hash bytea NOT NULL, role text NOT NULL CHECK (role IN ('reader','operator')),
                enabled boolean NOT NULL DEFAULT true)""")
            if login and not conn.execute("SELECT 1 FROM public.http_accounts LIMIT 1").fetchone():
                self._insert(conn, login, password, "reader")

    @staticmethod
    def _insert(conn, login, password, role):
        if not valid_login(login):
            raise ValueError("Введите логин до 128 символов без двоеточия и крайних пробелов.")
        conn.execute("""INSERT INTO public.http_accounts (login, salt, iterations, password_hash, role)
                        VALUES (%s, %s, %s, %s, %s)""", (login, *new_hash(password), role))

    def create(self, login, password, operator=False):
        with connect(self.dsn) as conn:
            self._insert(conn, login, password, "operator" if operator else "reader")

    def change_password(self, login, password):
        with connect(self.dsn) as conn:
            result = conn.execute("""UPDATE public.http_accounts SET salt=%s, iterations=%s, password_hash=%s
                                     WHERE login=%s""", (*new_hash(password), login))
            if not result.rowcount:
                raise ValueError("Учётная запись не найдена.")

    def disable(self, login):
        with connect(self.dsn) as conn:
            if not conn.execute("UPDATE public.http_accounts SET enabled=false WHERE login=%s", (login,)).rowcount:
                raise ValueError("Учётная запись не найдена.")

    def verify(self, header):
        pair = credentials(header)
        if not pair:
            return None
        return self.verify_password(*pair)

    def verify_password(self, login, password):
        with connect(self.dsn) as conn:
            row = conn.execute("""SELECT salt, iterations, password_hash, role FROM public.http_accounts
                                  WHERE login=%s AND enabled""", (login,)).fetchone()
        if not row:
            # Unknown or disabled accounts take the same slow path as a wrong password.
            password_hash(password, self._key[:16], ITERATIONS)
            return None
        # Excel sends the same credentials for metadata and each collection.
        # Always re-read the account. A reset changes the salt and invalidates the tag.
        tag = hmac.digest(self._key, row["salt"] + row["password_hash"] + password.encode("utf-8"), "sha256")
        if not hmac.compare_digest(self._verified.get(login, b""), tag):
            candidate = password_hash(password, row["salt"], row["iterations"])
            if not hmac.compare_digest(candidate, row["password_hash"]):
                return None
            self._verified[login] = tag
        return row["role"]


def main():
    parser = argparse.ArgumentParser(description="Учётные записи платформы «Рядом» для Excel OData")
    commands = parser.add_subparsers(dest="action", required=True)
    create = commands.add_parser("create", help="Создать учётную запись")
    create.add_argument("--operator", action="store_true", help=argparse.SUPPRESS)
    for sub in (create, commands.add_parser("passwd"), commands.add_parser("disable")):
        sub.add_argument("login", metavar="ЛОГИН")
    args = parser.parse_args()
    accounts = Accounts(os.environ.get("DATABASE_URL", ""))
    try:
        if args.action == "disable":
            accounts.disable(args.login)
        else:
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                password = getpass.getpass("Новый пароль: ")
                if password != getpass.getpass("Повторите пароль: "):
                    raise ValueError("Пароли не совпали.")
            if args.action == "create":
                accounts.create(args.login, password, args.operator)
            else:
                accounts.change_password(args.login, password)
    except UniqueViolation:
        parser.exit(1, "Этот логин уже используется.\n")
    except getpass.GetPassWarning:
        parser.exit(1, "Откройте интерактивный терминал для скрытого ввода пароля.\n")
    except ValueError as exc:
        parser.exit(1, f"{exc}\n")
    print({"create": "Учётная запись создана.", "passwd": "Пароль обновлён.",
           "disable": "Учётная запись отключена."}[args.action])


if __name__ == "__main__":
    main()
