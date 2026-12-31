# 一餐不误服务端（实验五）

实验三、四的桌面版是 C11 加 Win32。本次把账号和菜品相关的业务规则迁到服务端，使用 Python 3.12 标准库实现 HTTP 接口，用 SQLite 保存数据。除标准库外没有第三方依赖，因此构建镜像时不需要联网安装 wheel，`wheels/README.txt`只说明这一点，目录里没有需要安装的 wheel 包。

## 目录

- `app/main.py`：入口，读取环境变量并启动 HTTP 服务。
- `app/http_api.py`：路由、报文解析、状态码和响应头。
- `app/service.py`：账号、令牌、菜品规则和 SQLite 存取。
- `app/validation.py`：字段校验与项目角色。
- `app/errors.py`：统一错误码。

## 本地运行（不使用容器）

在 `code` 目录执行：

```powershell
$env:COURSE_BOOTSTRAP_TOKEN = python -c "import secrets; print(secrets.token_urlsafe(32))"
$env:DATA_DIR = "$PWD\localdata"
python -m app.main
```

服务监听 `0.0.0.0:8080`，数据库文件是数据目录下的 `course.db`。不设置 `DATA_DIR` 时默认使用 `/data`。演示数据放在 `localdata` 中，不要打包提交。

## 构建和启动容器

在 `code` 目录执行：

```sh
docker pull --platform linux/amd64 python:3.12-slim
docker build --platform linux/amd64 --network=none --pull=false --no-cache -t yican-api:lab5 .
docker run -d --name yican-lab5 -p 127.0.0.1:8080:8080 \
  --mount source=yican-lab5-data,target=/data \
  -e COURSE_BOOTSTRAP_TOKEN yican-api:lab5
```

镜像基于 `python:3.12-slim`，默认命令为 `python -m app.main`，进程以普通用户 `appuser` 运行，`/data` 是声明的数据卷。`COURSE_BOOTSTRAP_TOKEN` 只从运行环境传入，不写入镜像。

构建前需在当前终端生成并导出 `COURSE_BOOTSTRAP_TOKEN`，运行时通过 `-e` 传入。基础镜像的拉取是联网准备步骤；已有基础镜像后，构建的 RUN 步骤禁用网络，且不主动拉取镜像。2026年12月31日实际镜像内读得 Python 3.12.16、SQLite 3.46.1；公开评测器 `--image yican-api:lab5` 模式6/6通过，含真实同卷重建。

## 菜品映射

`POST /v1/item` 的 `value` 对应 `dishes.price_fen`（每份单价，单位分）。服务端准备默认店铺“一餐不误·校园店”、菜名“默认菜品000001”、分类“主食”、包装费100分、库存20和上架状态，再写入数据库。`PATCH /v1/item?id=...` 只修改单价并递增版本号，店铺、菜名和库存保持不变。
