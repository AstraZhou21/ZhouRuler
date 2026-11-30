#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ZhouRuler 通用中间件 —— 把任何 OpenAI 兼容后端包一层规则引擎。

定位：不是替代模型，是在模型前面挡一层「确定性任务」。
算术、日期、单位换算、读文件、列目录、简单文本变换 —— 这些不需要神经网络，
规则 0.02 秒给出正确答案，而且永远不幻觉。

用法：
    # 挂 Ollama
    python zhouruler_proxy.py --port 8090 --backend http://127.0.0.1:11434/v1

    # 挂 llama.cpp
    python zhouruler_proxy.py --port 8090 --backend http://127.0.0.1:8080/v1

    # 挂任意 OpenAI 兼容服务
    python zhouruler_proxy.py --port 8090 --backend https://api.example.com/v1 \
        --backend-key sk-xxx

然后客户端把 baseURL 指向 http://127.0.0.1:8090/v1 即可。

环境变量（都可选）：
    ZHOURULER_PORT       监听端口，默认 8090
    ZHOURULER_BACKEND    后端 baseURL
    ZHOURULER_BACKEND_KEY 后端 API key
    ZHOURULER_RULES      规则目录，默认 ./rules
    ZHOURULER_THRESHOLD  规则确信度阈值，默认 0.6
    ZHOURULER_LOG        日志文件

作者：Astra Zhou
许可：MIT
"""

import argparse
import json
import os
import sys
import threading
import time
import urllib.request
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


# --------------------------------------------------------------------------
# 导入引擎（同目录或子目录都行）
# --------------------------------------------------------------------------

_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (_HERE, os.path.join(_HERE, "zhouruler")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import engine as zr  # noqa: E402


# --------------------------------------------------------------------------
# 配置
# --------------------------------------------------------------------------

HOST = os.environ.get("ZHOURULER_HOST", "127.0.0.1")
PORT = int(os.environ.get("ZHOURULER_PORT", "8090"))
BACKEND = os.environ.get("ZHOURULER_BACKEND", "http://127.0.0.1:11434/v1").rstrip("/")
BACKEND_KEY = os.environ.get("ZHOURULER_BACKEND_KEY", "")
RULES_DIR = os.environ.get("ZHOURULER_RULES", os.path.join(_HERE, "rules"))
THRESHOLD = float(os.environ.get("ZHOURULER_THRESHOLD", "0.6"))
LOG_FILE = os.environ.get("ZHOURULER_LOG", os.path.join(_HERE, "zhouruler.log"))

_LOCK = threading.Lock()
_ENGINE = None
_STATS = {"total": 0, "hit": 0, "passthrough": 0}


def log(msg):
    line = "[zhouruler %s] %s" % (time.strftime("%H:%M:%S"), msg)
    try:
        if sys.stderr is not None:
            sys.stderr.write(line + "\n")
            sys.stderr.flush()
    except Exception:
        pass
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def get_engine():
    global _ENGINE
    with _LOCK:
        if _ENGINE is None:
            _ENGINE = zr.get_engine(rules_dir=RULES_DIR, log=log, threshold=THRESHOLD)
        return _ENGINE


# --------------------------------------------------------------------------
# 消息工具
# --------------------------------------------------------------------------

def _text_of(content):
    """把 content 拍平成纯文本（字符串或 part 数组）。"""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        out = []
        for p in content:
            if isinstance(p, dict) and p.get("type") == "text":
                out.append(p.get("text") or "")
        return "\n".join(out)
    return ""


def _last_user_text(payload):
    for m in reversed(payload.get("messages") or []):
        if m.get("role") == "user":
            return _text_of(m.get("content")).strip()
    return ""


def _system_text(payload):
    for m in payload.get("messages") or []:
        if m.get("role") == "system":
            return _text_of(m.get("content"))
    return ""


def _build_wm(payload):
    return zr.WorkingMemory(
        text=_last_user_text(payload),
        ocr_text="",
        has_image=False,
        n_tools=len(payload.get("tools") or []),
    )


def _rewrite_user(payload, new_text):
    for m in reversed(payload.get("messages") or []):
        if m.get("role") == "user":
            m["content"] = new_text
            return True
    return False


# --------------------------------------------------------------------------
# 后端转发
# --------------------------------------------------------------------------

def backend_call(body_bytes, stream):
    """转发到后端，返回 (status, headers, raw_response)。stream=True 时返回可迭代对象。"""
    url = BACKEND + "/chat/completions"
    req = urllib.request.Request(url, data=body_bytes, method="POST")
    req.add_header("Content-Type", "application/json")
    if BACKEND_KEY:
        req.add_header("Authorization", "Bearer " + BACKEND_KEY)
    try:
        resp = urllib.request.urlopen(req, timeout=1800)
        return resp
    except urllib.error.HTTPError as e:
        return e
    except Exception as e:
        raise RuntimeError("后端连不上：%s（%s）" % (BACKEND, e))


# --------------------------------------------------------------------------
# HTTP handler
# --------------------------------------------------------------------------

def _sse(obj):
    return ("data: " + json.dumps(obj, ensure_ascii=False) + "\n\n").encode("utf-8")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "ZhouRuler/0.1"

    def log_message(self, fmt, *args):
        pass  # 自己记日志，不刷屏

    # ---------------- 通用响应 ----------------

    def _send(self, code, body, ctype="application/json"):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        self.wfile.flush()

    def _json(self, obj):
        self._send(200, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def _err(self, code, msg):
        self._send(code, json.dumps({"error": {"message": msg, "type": "zhouruler_error"}},
                                    ensure_ascii=False).encode("utf-8"))

    def _reply_stream(self, text):
        """把固定回答包成 SSE。"""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        self.wfile.write(_sse({"choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}}]}))
        self.wfile.write(_sse({"choices": [{"index": 0, "delta": {"content": text}}]}))
        self.wfile.write(_sse({"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}))
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()

    # ---------------- GET ----------------

    def do_GET(self):
        p = self.path.split("?")[0]
        if p in ("/health", "/healthz"):
            return self._json({"status": "ok", "engine": "ZhouRuler",
                               "backend": BACKEND, "stats": _STATS})
        if p == "/v1/models":
            try:
                with urllib.request.urlopen(BACKEND + "/models", timeout=10) as r:
                    return self._send(200, r.read())
            except Exception:
                return self._json({"object": "list", "data": []})
        if p == "/v1/stats":
            return self._json(_STATS)
        return self._err(404, "not found")

    # ---------------- POST ----------------

    def do_POST(self):
        p = self.path.split("?")[0]
        if p != "/v1/chat/completions":
            return self._err(404, "只支持 /v1/chat/completions")

        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        try:
            req = json.loads(raw.decode("utf-8"))
        except Exception as e:
            return self._err(400, "请求体不是合法 JSON：%s" % e)

        want_stream = bool(req.get("stream"))
        _STATS["total"] += 1

        # ---- 规则优先 ----
        try:
            eng = get_engine()
            wm = _build_wm(req)
            res = eng.infer(wm)
            if res:
                kind, val = res
                if kind == "reply":
                    _STATS["hit"] += 1
                    log("命中 %s → %s" % (",".join(wm.fired), (val or "")[:50]))
                    if want_stream:
                        return self._reply_stream(val or "")
                    return self._json({
                        "id": "zhouruler-" + str(int(time.time() * 1000)),
                        "object": "chat.completion",
                        "created": int(time.time()),
                        "model": req.get("model") or "zhouruler",
                        "choices": [{"index": 0,
                                     "message": {"role": "assistant", "content": val or ""},
                                     "finish_reason": "stop"}],
                        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
                        "zhouruler": {"fired": wm.fired, "cf": wm.trace},
                    })
                if kind == "prompt" and val:
                    _STATS["hit"] += 1
                    _rewrite_user(req, val)
                    raw = json.dumps(req, ensure_ascii=False).encode("utf-8")
                    log("改写 prompt：%s" % ",".join(wm.fired))
        except Exception as e:
            log("规则引擎出错（继续转发）：%s" % e)
            wm = None

        _STATS["passthrough"] += 1

        # ---- 转发后端 ----
        try:
            resp = backend_call(raw, want_stream)
        except Exception as e:
            return self._err(502, str(e))

        status = getattr(resp, "status", 200) or 200
        ctype = resp.headers.get("Content-Type", "application/json") if resp.headers else "application/json"

        if want_stream:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            try:
                while True:
                    chunk = resp.read(4096)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    self.wfile.flush()
            except Exception as e:
                log("流式转发中断：%s" % e)
            finally:
                try:
                    resp.close()
                except Exception:
                    pass
            return

        body = resp.read()
        try:
            resp.close()
        except Exception:
            pass

        # ---- 输出侧清洗（只对非流式做，流式无法回头改）----
        try:
            obj = json.loads(body.decode("utf-8"))
            ch = obj.get("choices") or []
            if ch and wm is not None:
                msg = ch[0].get("message") or {}
                txt = msg.get("content") or ""
                if txt:
                    cleaned = eng.clean_output(wm, txt)
                    if cleaned != txt:
                        msg["content"] = cleaned
                        ch[0]["message"] = msg
                        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                        log("输出清洗：%d → %d 字符" % (len(txt), len(cleaned)))
        except Exception as e:
            log("输出清洗跳过：%s" % e)

        self._send(status, body, ctype)


# --------------------------------------------------------------------------
# 入口
# --------------------------------------------------------------------------

def main():
    global PORT, BACKEND, BACKEND_KEY, RULES_DIR, THRESHOLD
    ap = argparse.ArgumentParser(description="ZhouRuler 通用中间件")
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--backend", default=BACKEND, help="后端 baseURL，如 http://127.0.0.1:11434/v1")
    ap.add_argument("--backend-key", default=BACKEND_KEY)
    ap.add_argument("--rules", default=RULES_DIR)
    ap.add_argument("--threshold", type=float, default=THRESHOLD)
    a = ap.parse_args()

    PORT = a.port
    BACKEND = a.backend.rstrip("/")
    BACKEND_KEY = a.backend_key
    RULES_DIR = a.rules
    THRESHOLD = a.threshold

    eng = get_engine()
    log("引擎就绪：输入 %d 条 / 输出 %d 条（阈值 %.2f）"
        % (len(eng.input_rules), len(eng.output_rules), THRESHOLD))
    log("监听 http://%s:%d/v1  →  后端 %s" % (HOST, PORT, BACKEND))

    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        log("收到 Ctrl+C，退出")
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
