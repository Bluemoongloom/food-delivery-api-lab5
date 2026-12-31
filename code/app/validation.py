"""请求字段校验。规则与公共 API 契约保持一致。"""

import math
import re

from .errors import bad_request

PROJECT = "food"
DEFAULT_ROLE = "customer"
ROLES = ("customer", "merchant", "courier", "admin")
STATUSES = ("active", "disabled")
ADMIN_DISPLAY_NAME = "课程业务管理员"

USERNAME_RE = re.compile(r"^[a-z][a-z0-9_.-]{2,31}$")
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
SURROGATE_RE = re.compile(r"[\ud800-\udfff]")
CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


def _scalar_text(value):
    return isinstance(value, str) and not SURROGATE_RE.search(value)


def username(value):
    if not isinstance(value, str) or not USERNAME_RE.fullmatch(value):
        raise bad_request("用户名须为3至32个小写字母、数字或_.-，并以小写字母开头。")
    return value


def password(value):
    if not _scalar_text(value) or not 8 <= len(value) <= 128:
        raise bad_request("密码长度须为8至128个Unicode标量。")
    return value


def display_name(value):
    if (
        not _scalar_text(value)
        or not 1 <= len(value) <= 80
        or not value.strip(" ")
        or CONTROL_RE.search(value)
    ):
        raise bad_request("显示名须为1至80个字符，不能含控制字符，也不能全为空格。")
    return value


def role(value):
    if not isinstance(value, str) or value not in ROLES:
        raise bad_request("不支持的角色。")
    return value


def status(value):
    if not isinstance(value, str) or value not in STATUSES:
        raise bad_request("账号状态只能是active或disabled。")
    return value


def item_value(value):
    if type(value) not in (int, float):
        raise bad_request("value须为0至1000000之间的整数金额（单位：分）。")
    if isinstance(value, float) and not math.isfinite(value):
        raise bad_request("value须为0至1000000之间的整数金额（单位：分）。")
    if value < 0 or value > 1_000_000 or value != int(value):
        raise bad_request("value须为0至1000000之间的整数金额（单位：分）。")
    return int(value)


def item_id(value):
    if not isinstance(value, str) or not ID_RE.fullmatch(value):
        raise bad_request("业务记录id格式不正确。")
    return value


def require_object(obj, allowed, required):
    if not isinstance(obj, dict):
        raise bad_request("请求正文须为JSON对象。")
    unknown = set(obj) - set(allowed)
    if unknown:
        raise bad_request("请求含有未声明的字段。")
    for name in required:
        if name not in obj:
            raise bad_request("缺少必填字段：" + name + "。")
    return obj
