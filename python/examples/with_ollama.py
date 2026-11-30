#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""挂 Ollama 示例。

前置：
    1. 装 Ollama 并拉一个模型：ollama pull qwen2.5:3b
    2. Ollama 默认监听 11434

运行：
    python examples/with_ollama.py
然后在 http://127.0.0.1:8090/v1 用任何 OpenAI 兼容客户端访问。
"""

import os
import subprocess
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
PROXY = os.path.join(_ROOT, "zhouruler_proxy.py")

if __name__ == "__main__":
    cmd = [sys.executable, "-X", "utf8", PROXY,
           "--port", "8090",
           "--backend", "http://127.0.0.1:11434/v1"]
    print("启动：", " ".join(cmd))
    print("客户端把 baseURL 指向 http://127.0.0.1:8090/v1 即可")
    subprocess.run(cmd)
