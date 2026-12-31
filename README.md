# 一餐不误 · 实验五：API 设计与 Docker 容器化

本仓库保存软件工程实验五的最终源码、匿名实验报告和匿名提交压缩包。服务端使用 Python 标准库实现 HTTP API，使用 SQLite 持久化数据，并提供 Docker 构建配置。

## 文件

- [运行与构建说明](code/README.md)：本地启动、Docker 构建与运行方法。
- [服务端源码](code/app/)：HTTP 接口、账号与令牌、菜品业务和数据校验。
- [Dockerfile](code/Dockerfile)：容器镜像构建配置。
- [实验报告](实验报告.pdf)：已清理个人信息的 PDF。
- [提交压缩包](lab5-submission.zip)：使用本仓库源码与匿名报告重新生成的压缩包。
- [公共 API 约定](实验五-公共API约定-v0.1.yaml)：课程接口约定。

## 快速开始

需要 Python 3.12，具体运行与 Docker 操作见 [code/README.md](code/README.md)。项目无第三方 Python 依赖。

```powershell
cd code
$env:COURSE_BOOTSTRAP_TOKEN = python -c "import secrets; print(secrets.token_urlsafe(32))"
$env:DATA_DIR = "$PWD\localdata"
python -m app.main
```

服务默认监听 `0.0.0.0:8080`。令牌由运行环境传入；运行时数据库保存在指定数据目录中。
