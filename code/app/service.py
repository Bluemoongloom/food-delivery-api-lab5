"""账号与菜品业务。HTTP 层不直接接触 SQLite。

原桌面版的业务规则在 core.c 中，这里按同样的语义迁移成服务方法：
账号注册只产生默认角色，权限变更由业务管理员执行，菜品以分计价。
"""

import hashlib
import hmac
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager

from . import errors, validation

PBKDF2_ITERATIONS = 150_000
TOKEN_BYTES = 32
DEFAULT_STORE_ID = 1
DEFAULT_STORE_NAME = "一餐不误·校园店"
DEFAULT_STORE_REGION = "校园东区"
DEFAULT_STORE_DELIVERY_FEE = 300
DEFAULT_PACKAGING_FEE = 100
DEFAULT_STOCK = 20

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    role TEXT NOT NULL,
    status TEXT NOT NULL,
    salt BLOB NOT NULL,
    password_hash BLOB NOT NULL,
    is_bootstrap INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS tokens (
    token_hash TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS stores (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    region TEXT NOT NULL,
    open INTEGER NOT NULL,
    delivery_fee_fen INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS dishes (
    id TEXT PRIMARY KEY,
    store_id INTEGER NOT NULL REFERENCES stores(id),
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    price_fen INTEGER NOT NULL CHECK (price_fen BETWEEN 0 AND 1000000),
    packaging_fen INTEGER NOT NULL,
    available INTEGER NOT NULL CHECK (available BETWEEN 0 AND 999),
    on_shelf INTEGER NOT NULL,
    version INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
"""

SEED = """
INSERT OR IGNORE INTO stores (id, name, region, open, delivery_fee_fen)
VALUES (1, '一餐不误·校园店', '校园东区', 1, 300);
INSERT OR IGNORE INTO meta (key, value) VALUES ('next_account', '1');
INSERT OR IGNORE INTO meta (key, value) VALUES ('next_item', '1');
"""


def _hash_password(password, salt=None):
    if salt is None:
        salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS, dklen=32
    )
    return salt, digest


def _check_password(password, salt, expected):
    _, digest = _hash_password(password, salt)
    return hmac.compare_digest(digest, expected)


def _token_hash(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _account(row):
    return {
        "id": row["id"],
        "username": row["username"],
        "displayName": row["display_name"],
        "role": row["role"],
        "status": row["status"],
    }


def _item(row):
    return {"id": row["id"], "value": row["price_fen"]}


class Service:
    def __init__(self, db_path, bootstrap_token=""):
        self.db_path = db_path
        self.bootstrap_token = bootstrap_token or ""
        self._prepare()

    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=15, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 10000")
        conn.execute("PRAGMA synchronous = FULL")
        return conn

    def _prepare(self):
        directory = os.path.dirname(os.path.abspath(self.db_path))
        os.makedirs(directory, exist_ok=True)
        conn = self._connect()
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(SCHEMA)
            conn.executescript(SEED)
        finally:
            conn.close()

    @contextmanager
    def _read(self):
        conn = self._connect()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def _write(self):
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()

    @staticmethod
    def _initialized(conn):
        row = conn.execute(
            "SELECT value FROM meta WHERE key = 'initialized'"
        ).fetchone()
        return row is not None and row["value"] == "1"

    @staticmethod
    def _next_sequence(conn, key):
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        number = int(row["value"])
        conn.execute(
            "UPDATE meta SET value = ? WHERE key = ?", (str(number + 1), key)
        )
        return number

    def _token_row(self, conn, token):
        if not isinstance(token, str) or not token:
            raise errors.unauthenticated()
        row = conn.execute(
            "SELECT a.* FROM tokens t JOIN accounts a ON a.id = t.account_id "
            "WHERE t.token_hash = ?",
            (_token_hash(token),),
        ).fetchone()
        if row is None or row["status"] != "active":
            raise errors.unauthenticated()
        return row

    def _bootstrap_matches(self, token):
        expected = self.bootstrap_token
        if not expected or not isinstance(token, str) or not token:
            return False
        return hmac.compare_digest(token.encode("utf-8"), expected.encode("utf-8"))

    def bootstrap_token_valid(self, token):
        return self._bootstrap_matches(token)

    # ---------- 公共查询 ----------

    def ready(self):
        with self._read() as conn:
            conn.execute("SELECT 1 FROM meta LIMIT 1").fetchone()
            initialized = self._initialized(conn)
        return {
            "ready": True,
            "contract": "common-v1",
            "project": validation.PROJECT,
            "initialized": initialized,
        }

    def authenticate(self, token):
        with self._read() as conn:
            return _account(self._token_row(conn, token))

    @staticmethod
    def require_admin(account):
        if account["role"] != "admin":
            raise errors.forbidden("该操作仅限业务管理员。")

    # ---------- 账号 ----------

    def bootstrap_admin(self, token, username, password):
        if not self._bootstrap_matches(token):
            raise errors.unauthenticated("初始化令牌无效。")
        salt, digest = _hash_password(password)
        now = int(time.time())
        with self._write() as conn:
            if self._initialized(conn) or conn.execute(
                "SELECT 1 FROM accounts LIMIT 1"
            ).fetchone():
                raise errors.already_initialized()
            number = self._next_sequence(conn, "next_account")
            account_id = "u%06d" % number
            conn.execute(
                "INSERT INTO accounts (id, username, display_name, role, status, "
                "salt, password_hash, is_bootstrap, created_at) "
                "VALUES (?, ?, ?, 'admin', 'active', ?, ?, 1, ?)",
                (
                    account_id,
                    username,
                    validation.ADMIN_DISPLAY_NAME,
                    salt,
                    digest,
                    now,
                ),
            )
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES ('initialized', '1')"
            )
            row = conn.execute(
                "SELECT * FROM accounts WHERE id = ?", (account_id,)
            ).fetchone()
        return _account(row)

    def register_account(self, username, password, display_name):
        salt, digest = _hash_password(password)
        now = int(time.time())
        with self._write() as conn:
            if not self._initialized(conn):
                raise errors.not_initialized("请先创建初始业务管理员。")
            duplicate = conn.execute(
                "SELECT 1 FROM accounts WHERE username = ?", (username,)
            ).fetchone()
            if duplicate is not None:
                raise errors.username_taken()
            number = self._next_sequence(conn, "next_account")
            account_id = "u%06d" % number
            conn.execute(
                "INSERT INTO accounts (id, username, display_name, role, status, "
                "salt, password_hash, is_bootstrap, created_at) "
                "VALUES (?, ?, ?, ?, 'active', ?, ?, 0, ?)",
                (
                    account_id,
                    username,
                    display_name,
                    validation.DEFAULT_ROLE,
                    salt,
                    digest,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM accounts WHERE id = ?", (account_id,)
            ).fetchone()
        return _account(row)

    def login(self, username, password):
        with self._write() as conn:
            row = conn.execute(
                "SELECT * FROM accounts WHERE username = ?", (username,)
            ).fetchone()
            if row is None:
                # 用户名不存在时也执行一次同样代价的计算，避免时序差异过明显。
                _hash_password(password, b"\x00" * 16)
                raise errors.invalid_credentials()
            if not _check_password(password, row["salt"], row["password_hash"]):
                raise errors.invalid_credentials()
            if row["status"] != "active":
                raise errors.invalid_credentials("账号已停用。")
            token = None
            for _ in range(5):
                candidate = secrets.token_urlsafe(TOKEN_BYTES)
                try:
                    conn.execute(
                        "INSERT INTO tokens (token_hash, account_id, created_at) "
                        "VALUES (?, ?, ?)",
                        (_token_hash(candidate), row["id"], int(time.time())),
                    )
                    token = candidate
                    break
                except sqlite3.IntegrityError:
                    continue
            if token is None:
                raise RuntimeError("无法生成唯一令牌。")
        return {"accessToken": token, "tokenType": "Bearer", "user": _account(row)}

    def logout(self, token):
        with self._write() as conn:
            self._token_row(conn, token)
            conn.execute(
                "DELETE FROM tokens WHERE token_hash = ?", (_token_hash(token),)
            )

    def list_accounts(self, token):
        with self._read() as conn:
            actor = self._token_row(conn, token)
            if actor["role"] != "admin":
                raise errors.forbidden("该操作仅限业务管理员。")
            rows = conn.execute(
                "SELECT * FROM accounts ORDER BY id COLLATE BINARY ASC"
            ).fetchall()
        return {"items": [_account(row) for row in rows]}

    def check_access_target(self, actor, target_id):
        with self._read() as conn:
            target = conn.execute(
                "SELECT * FROM accounts WHERE id = ?", (target_id,)
            ).fetchone()
        # 目标不存在属于处理阶段的 404，等正文校验完成后再判断；
        # 但修改本人或初始管理员已经是权限问题，必须先于正文解析返回 403。
        if target is not None and (
            target["id"] == actor["id"] or target["is_bootstrap"]
        ):
            raise errors.forbidden("不能修改本人或初始业务管理员。")

    def update_access(self, token, target_id, role, status):
        with self._write() as conn:
            actor = self._token_row(conn, token)
            if actor["role"] != "admin":
                raise errors.forbidden("该操作仅限业务管理员。")
            target = conn.execute(
                "SELECT * FROM accounts WHERE id = ?", (target_id,)
            ).fetchone()
            if target is None:
                raise errors.not_found("目标账号不存在。")
            if target["id"] == actor["id"] or target["is_bootstrap"]:
                raise errors.forbidden("不能修改本人或初始业务管理员。")
            if target["role"] != role or target["status"] != status:
                conn.execute(
                    "UPDATE accounts SET role = ?, status = ? WHERE id = ?",
                    (role, status, target_id),
                )
                # 角色或状态一旦实际变化，目标账号的全部会话立即失效。
                conn.execute(
                    "DELETE FROM tokens WHERE account_id = ?", (target_id,)
                )
            row = conn.execute(
                "SELECT * FROM accounts WHERE id = ?", (target_id,)
            ).fetchone()
        return _account(row)

    # ---------- 菜品记录 ----------

    def create_dish(self, token, value):
        with self._write() as conn:
            actor = self._token_row(conn, token)
            if actor["role"] != "admin":
                raise errors.forbidden("新增菜品需要业务管理员身份。")
            number = self._next_sequence(conn, "next_item")
            item_id = "I%06d" % number
            now = int(time.time())
            conn.execute(
                "INSERT INTO dishes (id, store_id, name, category, price_fen, "
                "packaging_fen, available, on_shelf, version, created_at, updated_at) "
                "VALUES (?, ?, ?, '主食', ?, ?, ?, 1, 1, ?, ?)",
                (
                    item_id,
                    DEFAULT_STORE_ID,
                    "默认菜品%06d" % number,
                    value,
                    DEFAULT_PACKAGING_FEE,
                    DEFAULT_STOCK,
                    now,
                    now,
                ),
            )
        return {"id": item_id}

    def list_dishes(self, token):
        with self._read() as conn:
            self._token_row(conn, token)
            rows = conn.execute(
                "SELECT * FROM dishes ORDER BY id COLLATE BINARY ASC"
            ).fetchall()
        return {"items": [_item(row) for row in rows]}

    def get_dish(self, token, item_id):
        with self._read() as conn:
            self._token_row(conn, token)
            row = conn.execute(
                "SELECT * FROM dishes WHERE id = ?", (item_id,)
            ).fetchone()
        if row is None:
            raise errors.not_found("业务记录不存在。")
        return _item(row)

    def update_dish_price(self, token, item_id, value):
        with self._write() as conn:
            actor = self._token_row(conn, token)
            if actor["role"] != "admin":
                raise errors.forbidden("修改菜品需要业务管理员身份。")
            row = conn.execute(
                "SELECT * FROM dishes WHERE id = ?", (item_id,)
            ).fetchone()
            if row is None:
                raise errors.not_found("业务记录不存在。")
            conn.execute(
                "UPDATE dishes SET price_fen = ?, version = version + 1, "
                "updated_at = ? WHERE id = ?",
                (value, int(time.time()), item_id),
            )
        return {"id": item_id, "value": value}

    def delete_dish(self, token, item_id):
        with self._write() as conn:
            actor = self._token_row(conn, token)
            if actor["role"] != "admin":
                raise errors.forbidden("删除菜品需要业务管理员身份。")
            row = conn.execute(
                "SELECT 1 FROM dishes WHERE id = ?", (item_id,)
            ).fetchone()
            if row is None:
                raise errors.not_found("业务记录不存在。")
            conn.execute("DELETE FROM dishes WHERE id = ?", (item_id,))
