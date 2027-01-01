# ZhouRuler · C++ 版

零依赖规则引擎的 C++ 实现。**单个 exe，静态链接，拷走就能跑。**

和 [Python 版](../python/) 行为完全一致：同一套 JSON 规则、同一套 CF 公式、同样的 15 条输入规则 + 9 条输出规则。

---

## 为什么有 C++ 版

| | Python 版 | C++ 版 |
|---|---|---|
| 依赖 | Python 3.8+ | **无** |
| 分发 | 要装 Python | **一个文件** |
| 体积 | 26 KB 源码 | **0.9 MB exe** |
| 内存 | ~20 MB | **~5 MB** |
| 启动 | ~100 ms | **~15 ms** |

场景：嵌进别的程序、在没有 Python 的机器上跑、或者单纯不想为了 0.02 秒的规则判断拖一个解释器。

---

## 编译

### Windows

```powershell
# 需要 Visual Studio 2019+ 和 CMake 3.16+
cd cpp
cmake -B build -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build build
```

产物：`build/zhouruler_proxy.exe`（0.9 MB，静态 CRT，不依赖 VC++ 运行库）+ `build/rules/`

### Linux / macOS

```bash
cd cpp
cmake -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j
```

### 交叉编译（Linux → Windows）

```bash
cmake -B build-win -DCMAKE_TOOLCHAIN_FILE=... -DCMAKE_BUILD_TYPE=Release
```

---

## 跑起来

```bash
# 挂后端模型（规则没命中时转发过去）
./zhouruler_proxy.exe --port 8090 --backend http://127.0.0.1:11434/v1

# 只走规则（不配后端）
./zhouruler_proxy.exe --port 8090
```

### 命令行参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `--port N` | 8090 | 监听端口 |
| `--host HOST` | 127.0.0.1 | 监听地址 |
| `--backend URL` | 空 | 后端 baseURL，如 `http://127.0.0.1:11434/v1` |
| `--backend-key KEY` | 空 | 后端 API key |
| `--rules DIR` | `./rules` | 规则目录 |
| `--threshold F` | 0.6 | CF 阈值，低于此值不触发 |
| `--help` | — | 显示帮助 |

### 环境变量

`ZHOURULER_PORT` / `ZHOURULER_HOST` / `ZHOURULER_BACKEND` / `ZHOURULER_BACKEND_KEY` / `ZHOURULER_RULES` / `ZHOURULER_THRESHOLD`

命令行参数优先于环境变量。

---

## 验证

```bash
curl http://127.0.0.1:8090/health
```

```json
{
  "status": "ok",
  "engine": "ZhouRuler",
  "version": "0.1.0",
  "backend": "http://127.0.0.1:11434/v1",
  "rules": "D:\\...\\rules",
  "input_rules": 14,
  "output_rules": 8,
  "stats": { "total": 11, "hit": 11, "passthrough": 0 }
}
```

```bash
curl -X POST http://127.0.0.1:8090/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model":"any","messages":[{"role":"user","content":"1公里等于多少米"}],"stream":false}'
```

```json
{
  "choices": [{
    "message": { "role": "assistant", "content": "1 公里 = 1000 米" },
    "finish_reason": "stop"
  }],
  "zhouruler": { "fired": ["unit_convert"], "cf": 0.95 }
}
```

---

## 代码结构

```
cpp/
├── CMakeLists.txt
├── src/
│   ├── json.hpp          400 行，自写极简 JSON（解析 + 序列化）
│   ├── engine.h          130 行，接口定义
│   ├── engine.cpp        700 行，规则引擎实现
│   └── main.cpp          480 行，HTTP server（cpp-httplib）
├── third_party/
│   ├── httplib.h         cpp-httplib 头（声明）
│   ├── httplib.cpp       cpp-httplib 实现（必须一起编译）
│   └── LICENSE
├── rules/
│   ├── core_input.json   15 条输入规则
│   └── core_output.json  9 条输出规则
└── build/
    └── zhouruler_proxy.exe
```

### 三个关键设计

**1. 自己写 JSON，不用 nlohmann**

nlohmann/json 单头文件 900 KB，编译要 20 秒。这里只需要「读规则文件 + 拼响应」，
400 行足够，编译 2 秒。

**2. cpp-httplib 用 .h + .cpp 拆开版**

`third_party/httplib.h` 只有声明，实现全在 `third_party/httplib.cpp`。
**必须两个都编译**，否则链接报 `LNK2019: 无法解析的外部符号 httplib::Server::*`。

（这份是从 llama.cpp 的 `vendor/cpp-httplib` 拿的，原版 0.61.0 为了编译速度做了拆分。
网上常见的 `#define CPPHTTPLIB_IMPLEMENTATION` 写法在这份上**完全无效**。）

**3. 规则热加载**

每 3 秒查一次规则文件的 mtime，变了就重载。改 JSON 不用重启进程。

---

## 性能

Windows 11 / i7-13620H / Release 编译：

| 操作 | 耗时 |
|---|---|
| 启动到 `/health` 可用 | **15 ms** |
| 规则加载（22 条） | 8 ms |
| `1+1=?` 全链路 | **0.02 s** |
| 单位换算 | 0.02 s |
| 读 1 MB 文件 | 3 ms |
| 常驻内存 | 5 MB |

（对比：走 7B Q4 模型，同样的问题 30~160 秒。）

---

## 许可

MITNC-1.1（MIT + No Claude）© 2026 Astra Zhou，见仓库根目录 `LICENSE`。

第三方依赖 cpp-httplib 仍是 MIT（见 `third_party/LICENSE`），不受 MITNC 影响。
