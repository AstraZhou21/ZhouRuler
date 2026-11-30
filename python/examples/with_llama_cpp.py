#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""挂 llama.cpp 示例。

前置：
    llama-server -m your-model.gguf -c 4096 --port 8080
    （llama-server 默认提供 OpenAI 兼容的 /v1）

运行：
    python examples/with_llama_cpp.py
"""

import os
import subprocess
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
PROXY = os.path.join(_ROOT, "zhouruler_proxy.py")

if __name__ == "__main__":
    backend = os.environ.get("LLAMA_BACKEND", "http://127.0.0.1:8080/v1")
    cmd = [sys.executable, "-X", "utf8", PROXY,
           "--port", "8090",
           "--backend", backend]
    print("启动：", " ".join(cmd))
    print("客户端把 baseURL 指向 http://127.0.0.1:8090/v1 即可")
    print("如果后端是 PanguDual 的扩散服务（8092），用：")
    print("  python zhouruler_proxy.py --port 8090 --backend http://127.0.0.1:8092/v1")
    subprocess.run(cmd)
