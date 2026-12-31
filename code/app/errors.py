"""接口错误定义。HTTP 层只根据 ApiError 生成统一错误体。"""


class ApiError(Exception):
    def __init__(self, status, code, message, challenge=None, headers=None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.challenge = challenge
        self.headers = headers or {}


def bad_request(message="请求参数不符合约定。"):
    return ApiError(422, "INVALID_REQUEST", message)


def invalid_json(message="请求正文不是合法的JSON。"):
    return ApiError(400, "INVALID_JSON", message)


def unsupported_media(message="请求正文须为UTF-8编码的application/json。"):
    return ApiError(415, "UNSUPPORTED_MEDIA_TYPE", message)


def unauthenticated(message="缺少有效的Bearer令牌。"):
    return ApiError(401, "UNAUTHENTICATED", message, challenge="Bearer")


def invalid_credentials(message="用户名或密码错误。"):
    return ApiError(
        401,
        "INVALID_CREDENTIALS",
        message,
        challenge='CourseLogin realm="common-v1"',
    )


def forbidden(message="没有执行该操作的权限。"):
    return ApiError(403, "FORBIDDEN", message)


def not_found(message="目标不存在。"):
    return ApiError(404, "NOT_FOUND", message)


def not_initialized(message="服务尚未初始化。"):
    return ApiError(409, "NOT_INITIALIZED", message)


def username_taken(message="用户名已被占用。"):
    return ApiError(409, "USERNAME_TAKEN", message)


def already_initialized(message="初始管理员已经创建。"):
    return ApiError(409, "ALREADY_INITIALIZED", message)


def not_ready(message="服务尚未就绪。"):
    return ApiError(503, "NOT_READY", message)


def method_not_allowed(allowed):
    return ApiError(
        405,
        "METHOD_NOT_ALLOWED",
        "该资源不支持此HTTP方法。",
        headers={"Allow": ", ".join(allowed)},
    )
