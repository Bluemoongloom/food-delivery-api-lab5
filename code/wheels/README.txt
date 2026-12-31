本项目仅使用Python 3.12标准库（http.server、sqlite3、hashlib、hmac、secrets等），requirements.txt中没有第三方包，因此wheels目录没有需要下载的.whl文件。

Dockerfile不执行pip install，构建和运行过程不需要联网，也不需要安装wheel。
