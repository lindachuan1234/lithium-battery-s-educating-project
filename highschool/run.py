# -*- coding: utf-8 -*-
"""生产/演示启动入口（Windows 友好）。

用法：
    python run.py            # 默认 127.0.0.1:8080
    或设环境变量 PORT 指定端口
"""
import os

from waitress import serve

from app import create_app

if __name__ == "__main__":
    host = os.environ.get("HOST", "").strip() or "127.0.0.1"
    try:
        port = int(os.environ.get("PORT", "8080"))
        if not 1 <= port <= 65535:
            raise ValueError
    except ValueError:
        raise SystemExit("PORT 必须是 1 至 65535 之间的整数。")
    app = create_app()
    print(f"高中数学学习平台服务已启动： http://{host}:{port}")
    serve(app, host=host, port=port, threads=8)
