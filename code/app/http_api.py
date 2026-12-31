"""HTTP 适配层：解析报文、调用 Service、把结果映射为状态码。"""

import json
import re
import sqlite3
import sys
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, unquote_plus, urlsplit

from . import errors, validation

MAX_BODY = 1024 * 1024
DRAIN_LIMIT = 64 * 1024 * 1024
ACCESS_PATH = re.compile(r"^/v1/accounts/([^/]+)/access$")


class _DuplicateKey(Exception):
    pass


def _object_pairs(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise _DuplicateKey()
        obj[key] = value
    return obj


def _reject_constant(_name):
    raise ValueError("非标准JSON常量")


class ApiServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128
    allow_reuse_address = True


class ApiHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "YiCanBuWuAPI/1.0"
    sys_version = ""
    service = None

    # ---------- 报文工具 ----------

    def _bearer(self):
        value = self.headers.get("Authorization")
        if not value:
            return None
        parts = value.strip().split()
        if len(parts) != 2 or parts[0].lower() != "bearer":
            return None
        return parts[1]

    def _read_chunked(self):
        body = bytearray()
        too_large = False
        while True:
            line = self.rfile.readline(1024)
            if not line:
                raise errors.invalid_json("分块正文不完整。")
            size_text = line.split(b";", 1)[0].strip()
            try:
                size = int(size_text, 16)
            except ValueError:
                raise errors.invalid_json("分块长度无效。")
            if size < 0:
                raise errors.invalid_json("分块长度无效。")
            if size == 0:
                while True:
                    trailer = self.rfile.readline(8192)
                    if trailer in (b"\r\n", b"\n", b""):
                        break
                if too_large:
                    raise errors.ApiError(413, "PAYLOAD_TOO_LARGE", "请求正文过大。")
                return bytes(body)
            if not too_large and len(body) + size > MAX_BODY:
                too_large = True
                body = bytearray()
            chunk = self.rfile.read(size)
            if len(chunk) != size:
                raise errors.invalid_json("分块正文不完整。")
            if not too_large:
                body.extend(chunk)
            ending = self.rfile.read(2)
            if ending not in (b"\r\n", b"\n"):
                raise errors.invalid_json("分块正文结尾无效。")

    def _read_body(self):
        encoding = self.headers.get("Transfer-Encoding")
        if encoding is not None:
            if encoding.strip().lower() != "chunked":
                raise errors.unsupported_media("不支持的传输编码。")
            return self._read_chunked()
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            return b""
        raw_length = raw_length.strip()
        if not raw_length.isdigit():
            raise errors.invalid_json("Content-Length无效。")
        length = int(raw_length)
        if length > MAX_BODY:
            # 先把正文读到合理边界再返回413，避免客户端仍在发送时被重置连接。
            remaining = min(length, DRAIN_LIMIT)
            while remaining > 0:
                piece = self.rfile.read(min(65536, remaining))
                if not piece:
                    break
                remaining -= len(piece)
            raise errors.ApiError(413, "PAYLOAD_TOO_LARGE", "请求正文过大。")
        data = self.rfile.read(length)
        if len(data) != length:
            raise errors.invalid_json("请求正文不完整。")
        return data

    def _json_body(self):
        content_type = self.headers.get("Content-Type")
        if not content_type:
            raise errors.unsupported_media()
        parts = content_type.split(";")
        if parts[0].strip().lower() != "application/json":
            raise errors.unsupported_media()
        for part in parts[1:]:
            if "=" not in part:
                raise errors.unsupported_media()
            name, value = part.split("=", 1)
            if name.strip().lower() != "charset":
                continue
            if value.strip().strip('"').lower() not in ("utf-8", "utf8"):
                raise errors.unsupported_media()
        raw = self._read_body()
        try:
            text = raw.decode("utf-8")
            data = json.loads(
                text, object_pairs_hook=_object_pairs, parse_constant=_reject_constant
            )
        except (UnicodeDecodeError, ValueError, RecursionError, _DuplicateKey):
            raise errors.invalid_json()
        if not isinstance(data, dict):
            raise errors.bad_request("请求正文须为JSON对象。")
        return data

    @staticmethod
    def _query(parsed, allowed):
        raw = parsed.query
        if raw == "":
            return {}
        result = {}
        for part in raw.split("&"):
            if part == "":
                raise errors.bad_request("查询参数格式不正确。")
            name, _sep, value = part.partition("=")
            try:
                name = unquote_plus(name, encoding="utf-8", errors="strict")
                value = unquote_plus(value, encoding="utf-8", errors="strict")
            except UnicodeDecodeError:
                raise errors.bad_request("查询参数编码不正确。")
            if name in result:
                raise errors.bad_request("查询参数重复。")
            if name not in allowed:
                raise errors.bad_request("存在未知查询参数。")
            result[name] = value
        return result

    # ---------- 响应工具 ----------

    def _send_json(self, status, data, challenge=None, headers=None):
        body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode(
            "utf-8"
        )
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        if challenge:
            self.send_header("WWW-Authenticate", challenge)
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_empty(self, status):
        self.send_response(status)
        self.send_header("Content-Length", "0")
        self.send_header("Connection", "close")
        self.end_headers()

    def _send_error(self, error):
        self._send_json(
            error.status,
            {"code": error.code, "message": error.message},
            challenge=error.challenge,
            headers=error.headers,
        )

    @staticmethod
    def _allow(method, allowed):
        if method not in allowed:
            raise errors.method_not_allowed(allowed)

    # ---------- 路由处理 ----------

    def _dispatch(self, method):
        self.close_connection = True
        parsed = urlsplit(self.path)
        raw_path = parsed.path
        path = unquote(raw_path)
        try:
            if path == "/v1/ready":
                self._allow(method, ("GET",))
                return self._ready()
            if path == "/v1/bootstrap":
                self._allow(method, ("POST",))
                return self._bootstrap()
            if path == "/v1/accounts":
                self._allow(method, ("GET", "POST"))
                if method == "GET":
                    return self._list_accounts()
                return self._register()
            if path == "/v1/auth/login":
                self._allow(method, ("POST",))
                return self._login()
            if path == "/v1/auth/logout":
                self._allow(method, ("POST",))
                return self._logout()
            if path == "/v1/me":
                self._allow(method, ("GET",))
                return self._me()
            # 账号ID只解码一个路径段，避免%2F把/accounts/{id}/access拆成别的路径。
            match = ACCESS_PATH.fullmatch(raw_path)
            if match:
                self._allow(method, ("PUT",))
                return self._update_access(unquote(match.group(1)))
            if path == "/v1/item":
                self._allow(method, ("GET", "POST", "PATCH", "DELETE"))
                if method == "GET":
                    return self._read_item(parsed)
                if method == "POST":
                    return self._create_item(parsed)
                if method == "PATCH":
                    return self._update_item(parsed)
                return self._delete_item(parsed)
            raise errors.not_found("接口不存在。")
        except errors.ApiError as error:
            self._send_error(error)
        except sqlite3.Error:
            self.log_error("数据库错误：%s", traceback.format_exc())
            self._send_json(
                503, {"code": "NOT_READY", "message": "存储暂时不可用。"}
            )
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            self.log_error("未处理异常：%s", traceback.format_exc())
            try:
                self._send_json(
                    500, {"code": "INTERNAL_ERROR", "message": "服务内部错误。"}
                )
            except OSError:
                pass

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_PUT(self):
        self._dispatch("PUT")

    def do_PATCH(self):
        self._dispatch("PATCH")

    def do_DELETE(self):
        self._dispatch("DELETE")

    def log_message(self, fmt, *args):
        sys.stderr.write(
            "%s - - [%s] %s\n"
            % (self.address_string(), self.log_date_time_string(), fmt % args)
        )
        sys.stderr.flush()

    # ---------- 接口实现 ----------

    def _ready(self):
        self._send_json(200, self.service.ready())

    def _bootstrap(self):
        token = self._bearer()
        # 先校验初始化令牌，再读取和解析正文。
        if not self.service.bootstrap_token_valid(token):
            raise errors.unauthenticated("初始化令牌无效。")
        data = self._json_body()
        validation.require_object(data, ("username", "password"), ("username", "password"))
        username = validation.username(data["username"])
        password = validation.password(data["password"])
        account = self.service.bootstrap_admin(token, username, password)
        self._send_json(201, account)

    def _register(self):
        data = self._json_body()
        validation.require_object(
            data, ("username", "password", "displayName"), ("username", "password")
        )
        username = validation.username(data["username"])
        password = validation.password(data["password"])
        if "displayName" in data:
            display_name = validation.display_name(data["displayName"])
        else:
            display_name = username
        account = self.service.register_account(username, password, display_name)
        self._send_json(201, account)

    def _login(self):
        data = self._json_body()
        validation.require_object(data, ("username", "password"), ("username", "password"))
        username = validation.username(data["username"])
        password = validation.password(data["password"])
        result = self.service.login(username, password)
        self._send_json(200, result)

    def _logout(self):
        self.service.logout(self._bearer())
        self._send_empty(204)

    def _me(self):
        account = self.service.authenticate(self._bearer())
        self._send_json(200, account)

    def _list_accounts(self):
        token = self._bearer()
        actor = self.service.authenticate(token)
        self.service.require_admin(actor)
        self._send_json(200, self.service.list_accounts(token))

    def _update_access(self, account_id):
        token = self._bearer()
        actor = self.service.authenticate(token)
        self.service.require_admin(actor)
        # 目标账号的保护先于正文校验，避免已确定无权限时仍返回参数错误。
        self.service.check_access_target(actor, account_id)
        data = self._json_body()
        validation.require_object(data, ("role", "status"), ("role", "status"))
        role = validation.role(data["role"])
        status = validation.status(data["status"])
        account = self.service.update_access(token, account_id, role, status)
        self._send_json(200, account)

    def _create_item(self, parsed):
        token = self._bearer()
        actor = self.service.authenticate(token)
        self.service.require_admin(actor)
        self._query(parsed, ())
        data = self._json_body()
        validation.require_object(data, ("value",), ("value",))
        value = validation.item_value(data["value"])
        self._send_json(201, self.service.create_dish(token, value))

    def _read_item(self, parsed):
        token = self._bearer()
        self.service.authenticate(token)
        query = self._query(parsed, ("id",))
        if "id" in query:
            item_id = validation.item_id(query["id"])
            self._send_json(200, self.service.get_dish(token, item_id))
        else:
            self._send_json(200, self.service.list_dishes(token))

    def _update_item(self, parsed):
        token = self._bearer()
        actor = self.service.authenticate(token)
        self.service.require_admin(actor)
        query = self._query(parsed, ("id",))
        if "id" not in query:
            raise errors.bad_request("缺少查询参数id。")
        item_id = validation.item_id(query["id"])
        data = self._json_body()
        validation.require_object(data, ("value",), ("value",))
        value = validation.item_value(data["value"])
        self._send_json(200, self.service.update_dish_price(token, item_id, value))

    def _delete_item(self, parsed):
        token = self._bearer()
        actor = self.service.authenticate(token)
        self.service.require_admin(actor)
        query = self._query(parsed, ("id",))
        if "id" not in query:
            raise errors.bad_request("缺少查询参数id。")
        item_id = validation.item_id(query["id"])
        self.service.delete_dish(token, item_id)
        self._send_empty(204)
