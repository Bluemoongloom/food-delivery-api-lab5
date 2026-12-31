"""服务入口：python -m app.main。

环境变量：
- COURSE_BOOTSTRAP_TOKEN：课程评测注入的初始化令牌，只用于 /v1/bootstrap。
- DATA_DIR：SQLite 数据目录，默认 /data。
- PORT：监听端口，默认 8080。
"""

import os
import signal
import sys

from .http_api import ApiHandler, ApiServer
from .service import Service


def main():
    data_dir = os.environ.get("DATA_DIR", "/data")
    port_text = os.environ.get("PORT", "8080")
    try:
        port = int(port_text)
        if not 0 < port < 65536:
            raise ValueError
    except ValueError:
        print("PORT必须是1到65535之间的整数。", file=sys.stderr)
        return 1
    token = os.environ.get("COURSE_BOOTSTRAP_TOKEN", "")
    db_path = os.path.join(data_dir, "course.db")
    try:
        service = Service(db_path, token)
    except Exception as error:  # 启动阶段给出明确原因，不输出任何凭据
        print("无法初始化数据目录或数据库：%s" % type(error).__name__, file=sys.stderr)
        return 1
    ApiHandler.service = service
    try:
        server = ApiServer(("0.0.0.0", port), ApiHandler)
    except OSError as error:
        print("无法监听端口%d：%s" % (port, error), file=sys.stderr)
        return 1

    def stop(_signum, _frame):
        raise KeyboardInterrupt

    try:
        signal.signal(signal.SIGTERM, stop)
    except (ValueError, OSError):
        pass
    print(
        "一餐不误API已启动：监听0.0.0.0:%d，数据目录%s" % (port, data_dir),
        flush=True,
    )
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
