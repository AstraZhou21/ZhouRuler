# ZhouRuler

**零依赖规则引擎：挡在语言模型前面处理确定性任务，0.02 秒返回，不幻觉。**

```
1+1=?              →  0.02s    2                                    ✅ 不幻觉
今天几号            →  0.02s    2026 年 11 月 30 日，星期一。          ✅ 不幻觉
1公里等于多少米      →  0.02s    1 公里 = 1000 米                     ✅ 不幻觉
0xFF 是多少         →  0.02s    0xFF = 255                          ✅ 不幻觉
hello 倒过来        →  0.02s    olleh                              ✅ 不幻觉
D:\proj 里有什么    →  0.02s    共 12 项（[F] README.md / [D] src…）  ✅ 真读了
```

作为对比，同一个小模型答「1+1=?」用了 **160 秒**，答「今天几号」**90 秒超时还没答对**。

---

## 这是什么

一个产生式规则引擎（**MYCIN 风格**，带 certainty factor 确信度）：

- 请求进来 → 规则匹配 → 能自己答的直接答（**0.02 秒**）→ 答不了的才转给后端模型
- 用 **JSON 写规则**，改完 3 秒热生效，不用重启
- 纯标准库，**零依赖**

**核心判断**：小模型慢、编、废话多，很多情况下不是「不够聪明」，是**用错了工具**。
算术题不需要 7B 参数，需要一次数组乘法。

---

## 两个版本

| | Python | C++ |
|---|---|---|
| **目录** | [`python/`](python/) | [`cpp/`](cpp/) |
| **启动** | `python zhouruler_proxy.py --port 8090` | `zhouruler_proxy.exe --port 8090` |
| **依赖** | 无（Python 3.8+） | 无（静态链接，单个 exe） |
| **体积** | 26 KB 源码 | **0.9 MB exe** |
| **内存** | ~20 MB | ~5 MB |
| **启动时间** | ~100 ms | **~15 ms** |
| **规则格式** | 同一份 JSON | 同一份 JSON |
| **改规则** | 改 JSON，热加载 | 改 JSON，热加载 |
| **实现** | 370 行引擎 | 700 行引擎 + 400 行 JSON + 480 行 server |

**两个版本行为完全一致**（同一套规则、同一套 CF 公式、同样的动作），选哪个看你的场景。
需要嵌进别的程序、或者不想要 Python 运行时，用 C++；能跑 Python 就用 Python（好改）。

---

## 3 分钟跑起来

### Python 版

```bash
cd python
python zhouruler_proxy.py --port 8090 --backend http://127.0.0.1:11434/v1
```

### C++ 版

```bash
cd cpp
cmake -B build -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build build
./build/zhouruler_proxy.exe --port 8090 --backend http://127.0.0.1:11434/v1
```

**不配 `--backend` 也能跑**：只走规则，规则没命中的请求会返回一条提示。

### 验证

```bash
curl http://127.0.0.1:8090/health
# {"status":"ok","engine":"ZhouRuler","input_rules":14,"output_rules":8,"stats":{...}}

curl -X POST http://127.0.0.1:8090/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model":"any","messages":[{"role":"user","content":"1公里等于多少米"}],"stream":false}'
# 0.02 秒返回 "1 公里 = 1000 米"
```

---

## 内置 15 条输入规则 / 9 条输出规则

### 输入侧（接住确定性任务）

| 规则 | 优先级 | 例子 |
|---|---|---|
| `direct_datetime` | 97 | 「现在几点」→ 日期 + 星期 + 时间 |
| `direct_date` | 96 | 「今天几号」→ 2026 年 11 月 30 日，星期一。 |
| `direct_time` | 95 | 「现在几点」→ 23:34:43 |
| `base_convert` | 93 | 「0xFF 是多少」→ 255、「二进制 1010 是几」→ 10 |
| `direct_math` | 92 | 「1+1=?」→ 2、「23*7」→ 161 |
| `unit_convert` | 90 | 「1公里等于多少米」→ 1000 米、「100MB是多少GB」 |
| `text_transform` | 89 | 「hello 倒过来」→ olleh、「你好世界 有几个字」 |
| `read_file` | 88 | 「读一下 D:\a.txt」→ 真读，读不到如实说 |
| `list_dir` | 87 | 「D:\proj 里有什么」→ 真列 |
| `web_search` | 80 | 「搜一下 xxx」→ 真搜，结果塞进 prompt |
| `no_realtime_data` | 78 | 「今天天气怎么样」→ 直接说没实时数据，不编 |
| `ocr_unreadable` | 95 | 图片识别失败 → 提示重发 |
| `empty_message` | 100 | 空消息 → 不调模型 |
| `ambiguous_math_problem` | 74 | 缺条件的题 → 标注假设，**不打断你反问** |
| `paste_too_long` | 60 | 超长粘贴 → 只答最后一问 |

### 输出侧（削掉模型的坏习惯）

`strip_greeting`（削「好的，我来帮你」/「好吧，」）/ `strip_think_lead`（削思考链开头）/ `strip_self_intro`（削「我是华为盘古…」）/ `strip_apology`（削道歉腔）/ `strip_report_style`（削「综上所述，希望对你有帮助」）/ `strip_hedging`（削「可能是…」）/ `strip_repeat_lead`（削块扩散开头复读）/ `strip_dup_sentences`（削整行重复，**保留一份**）/ `cut_terminal_repeat`（削尾巴上的「，，，，，，」，保留 2 个 + ` …`）

> 最后一条是为块扩散专门加的：盘古在收尾阶段会退化成同一字符无限重复（实测出现过 211 字符里 190 个逗号）。`keep` / `max_len` 都能在 JSON 里改，不用动代码。

---

## 和 llama.cpp / Ollama 什么关系

**不冲突，是叠加的**：

```
你的客户端（Cherry Studio / Chatbox / 任何 OpenAI 兼容工具）
        ↓
   ZhouRuler :8090     ← 确定性任务在这里被拦下，0.02 秒
        ↓（没命中才转发）
   llama.cpp :8080     或  Ollama :11434
        ↓
   你的小模型（盘古 / Qwen / Llama…）
```

实测收益（7B Q4 模型）：

| 指标 | 直接连模型 | 经过 ZhouRuler |
|---|---|---|
| 「1+1=?」耗时 | 160 秒 | **0.02 秒** |
| 「今天几号」 | 90 秒超时 | **0.02 秒** |
| 「今天几号」准确率 | 编一个日期 | **100%**（读系统时钟） |
| 「读一下 xx.txt」 | 编文件内容 | **100%**（真 open） |

---

## 生态

- **[PanguDual-miOCRvision-llama](https://github.com/AstraZhou21/PanguDual-miOCRvision-llama)** ——
  盘古 7B 双解码（自回归 + 块扩散）+ 图像 OCR + llama.cpp 编译指南。
  **本项目就是为它做的**：盘古没有 nothink 开关、思考链关不掉，
  规则层把能确定的先接住，剩下的才交给模型。
  那边有完整的 llama.cpp Windows 编译流程（Vulkan 后端、精简 CUDA、jsDelivr 拉源码）。

---

## 边界（必读）

**规则能提速、能防幻觉，但不能让小模型变聪明。**

| 类型 | 能不能规则化 | 例子 |
|---|---|---|
| 答案唯一确定 | ✅ **100%** | 算术、单位、进制、日期、字数、读文件、列目录 |
| 答案是字符串变换 | ✅ **100%** | 反转、大小写、去客套、去复读 |
| 答案空间无限 | ❌ **0%** | 写代码、写文章、推理、翻译、总结 |

所以正确的期待是：

- 日常对话里 **20~30%** 是确定性任务 → 这部分从 100 秒变 0.02 秒，且不会编
- 剩下的 **70~80%** 仍然靠模型，规则只能让它的输出干净一点

**不要说「ZhouRuler 让小模型变聪明」**，那是错的。它做的是**分流**。

---

## 自己写规则

规则是纯 JSON，改完 3 秒生效：

```json
{
  "name": "capital_of_france",
  "priority": 70,
  "cf": 0.95,
  "enabled": true,
  "when": {
    "all": [
      { "text_has_any": ["法国首都", "巴黎是哪国的"] },
      { "text_len_lt": 30 }
    ]
  },
  "action": "reply",
  "args": { "text": "法国的首都是巴黎。" }
}
```

完整 DSL 参考见 [`python/docs/02-rules-dsl.md`](python/docs/02-rules-dsl.md)（16 种条件 + 16 种动作 + 写规则流程 + 常见坑）。

---

## 文档

| 文档 | 内容 |
|---|---|
| [python/docs/01-design.md](python/docs/01-design.md) | 为什么这么设计（MYCIN / CF / 前向链 / JSON 规则 / 边界） |
| [python/docs/02-rules-dsl.md](python/docs/02-rules-dsl.md) | 规则 DSL 完整参考 |
| [python/docs/03-integration.md](python/docs/03-integration.md) | 接入指南（中间件 / 库 / 子进程 + Cherry Studio） |
| [cpp/README.md](cpp/README.md) | C++ 版编译与使用 |

---

## 许可

MITNC-1.1（MIT + No Claude）© 2026 Astra Zhou，见根目录 `LICENSE`。第三方依赖保留它们自己的许可证。

---

**关键词**：规则引擎 / rule engine / MYCIN / certainty factor / 确信度 / 防幻觉 /
anti-hallucination / 小模型加速 / small language model / llama.cpp / GGUF / Ollama /
OpenAI 兼容 / OpenAI-compatible / 本地大模型 / local LLM / 离线推理 / offline inference /
块扩散 / block diffusion / dLLM / 盘古 / Pangu / Cherry Studio / 零依赖 / zero dependency
