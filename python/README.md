# ZhouRuler

> 一个零依赖的规则引擎，挡在语言模型前面处理确定性任务。
> 算术、日期、单位、进制、读文件、列目录 —— 这些不需要神经网络，也不需要 100 秒。

```
1+1=?            →  0.02s    2                                    ✅ 不幻觉
今天几号          →  0.02s    2026 年 11 月 30 日，星期一。          ✅ 不幻觉
1公里等于多少米    →  0.02s    1 公里 = 1000 米                     ✅ 不幻觉
0xFF 是多少       →  0.02s    0xFF = 255                          ✅ 不幻觉
D:\proj 里有什么  →  0.02s    共 12 项（[F] README.md / [D] src…）  ✅ 真读了
```

作为对比，同一个小模型答「1+1=?」用了 **160 秒**，答「今天几号」**90 秒超时还没答对**。

---

## 它解决什么问题

小模型（7B 以下）有三个绕不过去的毛病：

| 毛病 | 表现 | ZhouRuler 怎么治 |
|---|---|---|
| **慢** | 问「今天几号」，先写 300 字思考链再说 | 读系统时钟，0.02 秒 |
| **编** | 让它读文件，它编一个不存在的路径和内容 | 真的 `open()` 读，读不到就说读不到 |
| **废话多** | 回答前必带「好的，我来帮你」「综上所述」 | 输出侧正则削掉 |

**关键认知**：这些不是模型「不够聪明」，是**用错了工具**。
算术题不需要 7B 参数，需要一次数组乘法。

---

## 快速开始

### 1. 作为库用（3 行）

```python
import sys
sys.path.insert(0, "./zhouruler")
import engine as zr

e = zr.get_engine(rules_dir="./rules")
wm = zr.WorkingMemory(text="1公里等于多少米", ocr_text="", has_image=False, n_tools=0)
print(e.infer(wm))     # ('reply', '1 公里 = 1000 米')
```

### 2. 作为中间件用（挂任何 OpenAI 兼容后端）

```bash
# 挂 Ollama
python zhouruler_proxy.py --port 8090 --backend http://127.0.0.1:11434/v1

# 挂 llama.cpp
python zhouruler_proxy.py --port 8090 --backend http://127.0.0.1:8080/v1

# 挂 OpenAI
python zhouruler_proxy.py --port 8090 --backend https://api.openai.com/v1 \
    --backend-key sk-xxx
```

然后把客户端的 baseURL 改成 `http://127.0.0.1:8090/v1`。

**命中的请求 0.02 秒返回，没命中的原样转发给模型**——对客户端完全透明。

```bash
curl http://127.0.0.1:8090/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model":"any","messages":[{"role":"user","content":"今天几号"}]}'
# → {"choices":[{"message":{"content":"2026 年 11 月 30 日，星期一。"}...}],
#    "zhouruler":{"fired":["direct_date"],...}}
```

### 3. 命令行用

```bash
python zhouruler_proxy.py --port 8090 --backend ... &
curl ...
```

---

## 内置的 12 个动作

| 动作 | 触发例 | 输出 |
|---|---|---|
| `direct_math` | `1+1=?` `23*7=多少` | `2` / `161` |
| `direct_date` | `今天几号` `今天星期几` | `2026 年 11 月 30 日，星期一。` |
| `direct_time` | `现在几点` | `23:34:43。` |
| `direct_datetime` | `现在几点` / `今天几号` 同时问 | 日期 + 星期 + 时间 |
| `unit_convert` | `1公里等于多少米` `100MB是多少GB` | `1 公里 = 1000 米` |
| `base_convert` | `0xFF 是多少` `255 的十六进制` `二进制 1010 是几` | `0xFF = 255` |
| `text_transform` | `hello 倒过来` `你好世界 有几个字` `abc 转成大写` | `olleh` / `共 4 个字符` / `ABC` |
| `read_file` | `读一下 D:\a.txt` | 文件真实内容 |
| `list_dir` | `D:\proj 里有什么` | `共 12 项（[D] src / [F] README.md…）` |
| `web_search` | `搜一下今天杭州天气` | 360 搜索结果前 5 条 |
| `reply` | 任意固定回答 | 配置里的文本 |
| `passthrough` | 只改写 prompt，不拦截 | 交回模型 |

**支持的单位**：长度（km/m/cm/mm/英里/英尺/英寸/里）、质量（kg/g/吨/斤/磅/盎司）、时间（秒/分/小时/天/周）、数据（B/KB/MB/GB/TB，1024 进制和 1000 进制都认）。

---

## 规则怎么写

规则是纯 JSON，放在 `rules/` 目录，改完 **3 秒内自动生效**（热重载，不用重启）。

```json
{
  "name": "direct_math",
  "priority": 92,
  "cf": 0.99,
  "phase": "input",
  "when": {
    "all": [
      { "text_has_regex": "^\\s*-?\\d+(?:\\.\\d+)?\\s*[+\\-*/]\\s*-?\\d+(?:\\.\\d+)?\\s*[=＝]?\\s*(?:多少|等于几)?[?？。]?\\s*$" },
      { "text_len_lt": 30 }
    ]
  },
  "then": { "action": "direct_math" },
  "note": "纯四则运算，直接算"
}
```

### 条件词汇（16 个）

| 条件 | 说明 |
|---|---|
| `text_has_any` / `text_has_all` / `text_not_has_any` | 子串匹配（列表） |
| `text_has_regex` | 正则匹配 |
| `has_image` | 请求带图片 |
| `ocr_len_lt` / `ocr_len_gt` | OCR 文本长度 |
| `text_len_lt` / `text_len_gt` | 用户输入长度 |
| `tool_count_gt` | 客户端传了几个工具 |
| `en_ratio_gt` | 英文字符占比（判断语种） |
| `output_has_any` / `output_has_regex` | **输出侧**：回答里有什么 |
| `output_len_lt` | **输出侧**：回答长度 |
| `any_fact` / `all_fact` | 工作记忆里的事实 |
| `all` / `any` / `not` | 组合子 |

### 输出规则（削废话）

```json
{
  "name": "strip_greeting",
  "priority": 100,
  "cf": 0.95,
  "phase": "output",
  "when": { "output_has_any": ["好的，", "当然可以", "没问题，", "我来帮你"] },
  "then": { "action": "strip_prefix", "items": ["好的，", "当然可以", "没问题，", "我来帮你"] }
}
```

---

## 确信度模型（MYCIN 风格）

每条规则带一个 `cf`（certainty factor，-1 ~ +1）：

- 命中一条规则 → 动作执行
- 多条规则命中同一事实 → CF 按 MYCIN 公式合并
- `CF < threshold`（默认 0.6）→ 不执行，交回模型

```python
cf_combine(0.6, 0.5)    # 0.8      两个独立的正面证据
cf_combine(0.8, -0.3)   # 0.7143   正负冲突时折中
cf_combine(-0.6, -0.5)  # -0.8     两个负面证据
```

**为什么用 CF 而不是布尔**：规则之间会重叠、会冲突。
「`1+1=?`」既像算术题又像闲聊，CF 让你能表达「八成是算术题」，而不是「是/不是」。

---

## 边界（重要）

**ZhouRuler 不能代替模型，它只能挡掉模型最不擅长的部分。**

| 能做 | 不能做 |
|---|---|
| 答案空间有限且确定的（算术、单位、日期、进制） | 答案空间无限的（写代码、写文章、推理、翻译） |
| 有本地事实源的（文件、目录、系统时钟） | 需要理解语义的 |
| 纯字符串变换（反转、大小写、计数） | 需要创造力的 |

**实测覆盖率**：日常对话里约 **20~30%** 是这类确定性任务。
剩下 70~80% 仍然要靠模型 —— 但至少那 20~30% 变得又快又不会错了。

---

## 实测数据

| 场景 | 走模型 | 走 ZhouRuler | 加速 |
|---|---|---|---|
| `1+1=?` | 160 s | **0.02 s** | 8000× |
| `今天几号` | 90 s 超时 | **0.02 s** | ∞ |
| `1公里等于多少米` | ~100 s（没测） | **0.02 s** | — |
| `读一下 D:\a.txt` | 编造内容 | **0.01 s，真内容** | — |
| 输出削客套 | 每句都带「好的，」 | 削掉 | — |

测试环境：8 GB 显存笔记本，llama.cpp Vulkan 后端，盘古 R-7B-Diffusion Q4_K_M。

---

## 和 PanguDual 的关系

ZhouRuler 是从 [**PanguDual-miOCRvision-llama**](https://github.com/AstraZhou21/PanguDual-miOCRvision-llama) 里长出来的。

那个项目把盘古 R-7B-Diffusion 接了 OCR 和工具循环，跑通之后发现：

> 模型答「1+1=?」要 160 秒，而且答「今天几号」会编日期。

这不是模型的问题，是「用 7B 参数做一位数加法」这件事本身荒谬。
所以就有了这个小东西。

**两个项目配合用**：

```
用户 → ZhouRuler（挡掉确定性问题，0.02s）
         ↓ 没命中
       PanguDual（扩散模型 + OCR + 工具，慢但能推理）
```

PanguDual 那边配一行就能接上，见 [docs/03-integration.md](docs/03-integration.md)。

---

## 目录结构

```
ZhouRuler/
├── zhouruler/
│   └── engine.py                引擎本体（单文件，零依赖，810 行）
├── rules/
│   ├── core_input.json          14 条输入规则
│   └── core_output.json         8 条输出规则
├── zhouruler_proxy.py           OpenAI 兼容中间件
├── examples/
│   ├── standalone.py            最小可用示例
│   ├── with_ollama.py           挂 Ollama
│   └── with_llama_cpp.py        挂 llama.cpp
├── docs/
│   ├── 01-design.md             为什么这么设计
│   ├── 02-rules-dsl.md          规则 DSL 完整参考
│   └── 03-integration.md        接入指南
└── tests/
    └── test_engine.py           自测（无 pytest 也能跑）
```

---

## 零依赖

engine.py 只 import `os` / `re` / `sys` / `json` / `threading`。
不需要 pip install，不需要 numpy，不需要 torch。

拷走 `zhouruler/` + `rules/` 两个目录就能用。

---

## 许可与作者

MIT License

**作者**：Astra Zhou

**给这个引擎提 PR 的方式**：加一条规则就行。

```json
{
  "name": "your_rule",
  "priority": 50,
  "cf": 0.8,
  "phase": "input",
  "when": { "text_has_any": ["关键词1", "关键词2"] },
  "then": { "action": "reply", "text": "你的回答" },
  "note": "这条规则干什么"
}
```

丢进 `rules/`，3 秒后生效。
