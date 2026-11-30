# 接入指南

## 三种接入方式

| 方式 | 适合 | 改动量 |
|---|---|---|
| **作为中间件**（推荐） | 已有客户端、不想改代码 | 改一个 baseURL |
| **作为库** | 自己的 Python 服务 | 3 行代码 |
| **作为子进程** | 非 Python 项目 | 起一个进程，走 HTTP |

---

## 方式一：作为中间件（推荐）

起一个代理，客户端把 baseURL 指过来即可。

```bash
python zhouruler_proxy.py --port 8090 --backend <你的后端>/v1
```

### 挂各种后端

```bash
# Ollama
python zhouruler_proxy.py --port 8090 --backend http://127.0.0.1:11434/v1

# llama.cpp（llama-server 默认端口 8080）
python zhouruler_proxy.py --port 8090 --backend http://127.0.0.1:8080/v1

# vLLM
python zhouruler_proxy.py --port 8090 --backend http://127.0.0.1:8000/v1

# LM Studio
python zhouruler_proxy.py --port 8090 --backend http://127.0.0.1:1234/v1

# OpenAI
python zhouruler_proxy.py --port 8090 --backend https://api.openai.com/v1 \
    --backend-key sk-xxx

# 本项目的兄弟项目 PanguDual（扩散服务）
python zhouruler_proxy.py --port 8090 --backend http://127.0.0.1:8092/v1
```

### 环境变量代替参数

```bash
export ZHOURULER_PORT=8090
export ZHOURULER_BACKEND=http://127.0.0.1:11434/v1
export ZHOURULER_BACKEND_KEY=sk-xxx
export ZHOURULER_RULES=./rules
export ZHOURULER_THRESHOLD=0.6
export ZHOURULER_LOG=./zhouruler.log
python zhouruler_proxy.py
```

### 验证

```bash
curl http://127.0.0.1:8090/health
# {"status":"ok","engine":"ZhouRuler","backend":"...","stats":{...}}

curl http://127.0.0.1:8090/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model":"any","messages":[{"role":"user","content":"1+1=?"}]}'
# 0.02 秒返回 2，响应里带 "zhouruler":{"fired":["direct_math"]}
```

### 响应里的诊断字段

命中规则时，响应会多一个 `zhouruler` 字段：

```json
{
  "choices": [{"message": {"role": "assistant", "content": "2"}, ...}],
  "zhouruler": {
    "fired": ["direct_math"],
    "cf": [{"rule": "direct_math", "cf": 0.99, "decision": "action"}]
  }
}
```

**这个字段可以帮你排查**：为什么这个问题没走模型、或者为什么走了模型。
标准 OpenAI 客户端会忽略它。

---

## 方式二：作为库

```python
import sys
sys.path.insert(0, "./zhouruler")
import engine as zr

# 全局只创建一次（内部有缓存）
e = zr.get_engine(rules_dir="./rules", threshold=0.6)

def handle(user_text, ocr_text="", has_image=False, n_tools=0):
    wm = zr.WorkingMemory(
        text=user_text,
        ocr_text=ocr_text,
        has_image=has_image,
        n_tools=n_tools,
    )
    res = e.infer(wm)
    if res:
        kind, val = res
        if kind == "reply":
            return val                                    # 规则直答
        if kind == "prompt":
            user_text = val                               # 改写后继续
    # 走模型
    answer = call_your_model(user_text)
    return e.clean_output(wm, answer)                     # 输出清洗
```

### `WorkingMemory` 的字段

| 字段 | 类型 | 说明 |
|---|---|---|
| `text` | `str` | 用户输入（最后一条 user 消息的纯文本） |
| `ocr_text` | `str` | 图片 OCR 出来的文字（没图就空串） |
| `has_image` | `bool` | 请求带不带图 |
| `n_tools` | `int` | 客户端传了几个工具 |
| `model_output` | `str` | **输出侧用**：模型回答的原文 |
| `facts` | `dict` | 自定义事实，供 `any_fact` 条件用 |

### `infer()` 的返回值

| 返回 | 含义 |
|---|---|
| `("reply", "文本")` | 直接返回这段文本，**不要调模型** |
| `("prompt", "改写后的输入")` | 用新输入去调模型 |
| `None` | 规则不干预，原样调模型 |

### `clean_output()`

```python
clean = e.clean_output(wm, model_answer)
```

跑输出侧规则（削客套、削复读、削自我吹嘘）。
**流式场景用不了**（流出去的内容改不回来）。

---

## 方式三：作为子进程

任何语言都能调：

```python
import subprocess, json

p = subprocess.Popen(
    ["python", "zhouruler_proxy.py", "--port", "8090", "--backend", "http://.../v1"],
    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
)
# 然后用 HTTP 访问 127.0.0.1:8090
```

或者干脆不起 proxy，直接把 `engine.py` 当命令行工具：

```bash
python -c "import sys; sys.path.insert(0,'./zhouruler'); import engine as zr; \
e=zr.get_engine(rules_dir='./rules'); \
wm=zr.WorkingMemory(text=sys.argv[1],ocr_text='',has_image=False,n_tools=0); \
print(e.infer(wm))" "1+1=?"
```

---

## 配合 PanguDual

[PanguDual-miOCRvision-llama](https://github.com/AstraZhou21/PanguDual-miOCRvision-llama)
是盘古 R-7B-Diffusion 的 llama.cpp 移植版，带 OCR 和工具循环。

**它的痛点**：盘古扩散 7B 一次回答要 20~160 秒，而且答「今天几号」会编日期。

**接上 ZhouRuler 之后**：

```
用户 → ZhouRuler(8090) ─┬─ 命中 → 0.02 秒返回
                        └─ 没命中 → PanguDual(8092) → 20~160 秒
```

### 配置

```bash
# 1. 起 PanguDual 的扩散服务（见它自己的文档）
#    监听 8092

# 2. 起 ZhouRuler 挂着它
python zhouruler_proxy.py --port 8090 --backend http://127.0.0.1:8092/v1

# 3. 客户端（Cherry Studio / 任何 OpenAI 客户端）baseURL 改成
#    http://127.0.0.1:8090/v1
```

### 效果（实测）

| 问题 | 只挂 PanguDual | 挂 ZhouRuler 之后 |
|---|---|---|
| `1+1=?` | 160 s，输出 300 字思考链 | **0.02 s，输出 `2`** |
| `今天几号` | 90 s 超时，答错 | **0.02 s，正确** |
| `1公里等于多少米` | 100 s 左右 | **0.02 s，正确** |
| 回答里的「好的，我来帮你」 | 每句都有 | 削掉 |
| 回答开头的块扩散复读 | 常见重复 3 遍 | 削掉 |

**模型该慢的仍然慢，但不再慢在垃圾问题上。**

---

## Cherry Studio 配置

1. 设置 → 模型服务 → 添加
2. 名称：`ZhouRuler + 盘古`
3. API 地址：`http://127.0.0.1:8090/v1`
4. API 密钥：随便填（代理不校验）
5. 模型：填你后端支持的模型名

**注意**：如果后端是 PanguDual，模型名填 `pangu-diffusion-7b`。

---

## 故障排查

| 现象 | 原因 | 解决 |
|---|---|---|
| 所有请求都慢 | 规则目录不对，没加载 | 看启动日志「规则引擎就绪：输入 N 条」 |
| 规则不生效 | 改了 JSON 没等 3 秒 | 等 3 秒；或重启 |
| 502 后端连不上 | `--backend` 写错 | `curl <backend>/models` 验证 |
| 明明该命中却走了模型 | 正则不匹配 | 用 `python -c` 直接测 `e.infer(wm)` |
| 流式回答没被清洗 | 流式无法回头改 | 正常现象；要清洗就得关流式 |
| `zhouruler.log` 没内容 | 权限问题 | 设 `ZHOURULER_LOG` 到可写路径 |

### 调试单条规则

```python
import engine as zr
e = zr.get_engine(rules_dir="./rules")
wm = zr.WorkingMemory(text="你的测试输入", ocr_text="", has_image=False, n_tools=0)
res = e.infer(wm)
print("结果:", res)
print("命中:", wm.fired)
print("追踪:", wm.trace)
```

`wm.trace` 会告诉你**每条规则为什么没命中**（CF 不够？条件不满足？）。

---

## 性能

| 操作 | 耗时 |
|---|---|
| 引擎加载（14+8 条规则） | ~15 ms |
| 单次 `infer()` | 0.1~2 ms |
| 热重载检查 | < 0.1 ms（每 3 秒一次 mtime 检查） |
| 输出清洗 | < 1 ms |

**内存占用**：约 8 MB（Python 进程本身占大头）。

**并发**：`ThreadingHTTPServer`，每连接一线程。
`Engine` 内部有 `threading.Lock`，`infer()` 是串行的（毫秒级，不成瓶颈）。

---

## 安全提醒

**`read_file` 和 `list_dir` 动作能读本机任意路径。**

部署给不可信用户时，需要：

1. 改 `_act_read_file` / `_act_list_dir` 加路径白名单
2. 或者把这两个动作的规则删掉
3. 或者整个进程跑在沙箱里

**`web_search` 会发外网请求**，内网环境要禁掉。

`zhouruler_proxy.py` 本身只监听 `127.0.0.1`（`ZHOURULER_HOST` 可改）。
**不要直接暴露到公网**——它没有鉴权。
