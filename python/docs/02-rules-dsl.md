# 规则 DSL 完整参考

一条规则是一个 JSON 对象，放在 `rules/*.json` 里。
文件格式：

```json
{
  "author": "Astra Zhou",
  "version": 1,
  "rules": [
    { ...规则 1... },
    { ...规则 2... }
  ]
}
```

改完**3 秒内自动生效**（`RuleBase.maybe_reload()` 每 3 秒检查一次文件 mtime）。

---

## 规则结构

```json
{
  "name": "direct_math",
  "priority": 92,
  "cf": 0.99,
  "phase": "input",
  "enabled": true,
  "when": { ...条件... },
  "then": { "action": "direct_math", ...参数... },
  "note": "人类可读的说明"
}
```

| 字段 | 必填 | 说明 |
|---|---|---|
| `name` | ✅ | 唯一标识，出现在日志和 `fired` 里 |
| `priority` | ✅ | 整数，越大越先跑。相同优先级按 name 字典序 |
| `cf` | ✅ | 确信度 -1.0 ~ 1.0 |
| `phase` | ✅ | `"input"`（输入侧）或 `"output"`（输出侧） |
| `enabled` | ❌ | 默认 `true`，设 `false` 可临时禁用 |
| `when` | ✅ | 条件表达式 |
| `then` | ✅ | 动作对象，必须含 `action` 字段 |
| `note` | ❌ | 说明 |

---

## 条件语法

### 原子条件

```json
{"text_has_any": ["今天", "现在"]}
{"text_has_all": ["今天", "几号"]}
{"text_not_has_any": ["不要", "别"]}
{"text_has_regex": "^\\s*\\d+\\s*[+\\-*/]\\s*\\d+"}
{"text_len_lt": 30}
{"text_len_gt": 8000}
{"has_image": true}
{"ocr_len_lt": 20}
{"ocr_len_gt": 5000}
{"tool_count_gt": 10}
{"en_ratio_gt": 0.7}
{"any_fact": "user_asked_file"}
{"all_fact": ["has_path", "readable"]}
```

### 输出侧原子条件（只有 `phase: "output"` 能用）

```json
{"output_has_any": ["好的，", "当然可以"]}
{"output_has_regex": "^(嗯|哦)[，,]"}
{"output_len_lt": 30}
{"output_len_gt": 2000}
```

### 组合子

```json
{"all": [cond1, cond2, cond3]}      全部满足
{"any": [cond1, cond2]}             任一满足
{"not": cond}                       取反
```

组合子可以嵌套：

```json
{"all": [
  {"any": [{"text_has_any": ["今天"]}, {"text_has_any": ["明天"]}]},
  {"not": {"text_has_any": ["不要"]}}
]}
```

### 完整条件表

| 条件 | 参数类型 | 语义 |
|---|---|---|
| `text_has_any` | `[str]` | 用户输入包含任一个 |
| `text_has_all` | `[str]` | 用户输入包含全部 |
| `text_not_has_any` | `[str]` | 用户输入不含任何 |
| `text_has_regex` | `str` | 正则 `re.search` 匹配 |
| `text_len_lt` / `text_len_gt` | `int` | 输入字符数 |
| `has_image` | `bool` | 请求是否带图 |
| `ocr_len_lt` / `ocr_len_gt` | `int` | OCR 文本长度 |
| `tool_count_gt` | `int` | 客户端传的工具数 |
| `en_ratio_gt` | `float` | 英文字符占比（0~1） |
| `output_has_any` | `[str]` | 模型回答包含任一个 |
| `output_has_regex` | `str` | 模型回答正则匹配 |
| `output_len_lt` / `output_len_gt` | `int` | 模型回答字符数 |
| `any_fact` | `str` | 工作记忆里有这个事实 |
| `all_fact` | `[str]` | 工作记忆里有全部事实 |

---

## 动作语法

### 输入侧动作

#### `direct_math` —— 四则运算

```json
{"action": "direct_math"}
```

从 `text` 里提取两个数和运算符，直接算。
支持 `+ - * / × ÷`，最多 30 字符的输入。

#### `direct_date` / `direct_time` / `direct_datetime`

```json
{"action": "direct_date"}          → "2026 年 11 月 30 日，星期一。"
{"action": "direct_time"}          → "23:34:43。"
{"action": "direct_datetime"}      → "2026 年 11 月 30 日 星期一，23:34:43。"
```

#### `unit_convert` —— 单位换算

```json
{"action": "unit_convert"}
```

`1公里等于多少米` → `1 公里 = 1000 米`
`100MB是多少GB` → `100 MB = 0.09765625 GB`

**内置量纲**：

| 量纲 | 单位 |
|---|---|
| length | 米/千米/厘米/毫米/英里/英尺/英寸/里 |
| mass | 克/千克/吨/斤/磅/盎司 |
| time | 秒/分钟/小时/天/周 |
| data | B/KB/MB/GB/TB（1024 与 1000 都认） |

量纲不同（`1公里等于多少斤`）→ 返回 `None`，交回模型。

#### `base_convert` —— 进制转换

```json
{"action": "base_convert"}
```

`0xFF 是多少` → `0xFF = 255`
`255 的十六进制` → `255 的十六进制 = 0xff`
`二进制 1010 是几` → `二进制的 1010 = 10`

#### `text_transform` —— 文本变换

```json
{"action": "text_transform"}
```

| 触发 | 输出 |
|---|---|
| `hello 倒过来` / `反转` / `倒序` | `olleh` |
| `你好世界 有几个字` / `多少字` / `字数` | `「你好世界」共 4 个字符（中文 4、英文/数字 0）` |
| `abc 转成大写` | `ABC` |
| `ABC 转成小写` | `abc` |

#### `read_file` —— 读文件

```json
{"action": "read_file", "max_bytes": 2097152}
```

从 `text` 里提取路径（`[A-Za-z]:[\\/]` 或 `/` 开头 或 相对路径），读出来。
2 MB 上限，读不到返回「文件不存在」。

#### `list_dir` —— 列目录

```json
{"action": "list_dir", "limit": 60}
```

`D:\proj 里有什么` → `D:\proj 共 12 项：[D] src / [F] README.md / ...`

#### `web_search` —— 搜索

```json
{"action": "web_search", "limit": 5}
```

用 360 搜索（`http://www.so.com/s?q=`，不需要 SSL），扒标题前 5 条。

**为什么不用必应/百度**：这两个强制 HTTPS，需要 OpenSSL；
而且反爬更狠，返回的是「安全验证」页。

#### `reply` —— 固定回答

```json
{"action": "reply", "text": "我是 ZhouRuler，一个规则引擎。"}
```

#### `passthrough` —— 只改写 prompt

```json
{"action": "passthrough", "append": "注意：只回答用户问的那一个问题。"}
```

把 `append` 加到最后一个 user 消息末尾，然后照常转发给模型。

### 输出侧动作

输出侧动作都作用在模型回答的文本上，改完再返回给客户端。

#### `strip_prefix` —— 削开头

```json
{
  "action": "strip_prefix",
  "items": ["好的，", "当然可以", "没问题，", "我很乐意", "我来帮你", "明白，", "以下是"],
  "limit": 3
}
```

**循环削**：削掉一个后再检查还有没有，最多 `limit` 次。

#### `strip_sentences` —— 删句子

```json
{
  "action": "strip_sentences",
  "patterns": [
    "(?m)^(.{4,80})\\n\\1\\n\\1\\n",
    "(?m)^(.{4,80})\\n\\1\\n"
  ]
}
```

`patterns` 是正则列表，逐个 `re.sub(pattern, "", text)`。

#### `truncate` —— 截断

```json
{"action": "truncate", "max_chars": 4000}
```

#### `replace` —— 正则替换

```json
{"action": "replace", "pattern": "我是华为.{0,20}模型", "repl": ""}
```

---

## 内置动作的完整清单

| 动作 | 相位 | 说明 |
|---|---|---|
| `direct_math` | in | 四则运算 |
| `direct_date` | in | 今天几号 |
| `direct_time` | in | 现在几点 |
| `direct_datetime` | in | 日期 + 时间 |
| `unit_convert` | in | 单位换算 |
| `base_convert` | in | 进制转换 |
| `text_transform` | in | 反转 / 计数 / 大小写 |
| `read_file` | in | 读文件 |
| `list_dir` | in | 列目录 |
| `web_search` | in | 360 搜索 |
| `reply` | in | 固定回答 |
| `passthrough` | in | 只改 prompt |
| `strip_prefix` | out | 削开头 |
| `strip_sentences` | out | 删句子 |
| `truncate` | out | 截断 |
| `replace` | out | 正则替换 |

---

## 写一条新规则：完整流程

### 场景

用户想加「查天气」规则：输入含「天气」时，去搜一下。

### 步骤 1：写规则

`rules/10_weather.json`：

```json
{
  "author": "你的名字",
  "version": 1,
  "rules": [
    {
      "name": "weather_search",
      "priority": 78,
      "cf": 0.85,
      "phase": "input",
      "when": {
        "all": [
          {"text_has_any": ["天气", "气温", "下雨", "温度"]},
          {"text_has_regex": "(今天|明天|现在|这几天)"},
          {"has_image": false}
        ]
      },
      "then": {"action": "web_search", "limit": 5},
      "note": "问天气就去搜，不劳烦模型编"
    }
  ]
}
```

### 步骤 2：测试

```python
import engine as zr
e = zr.get_engine(rules_dir="./rules")
wm = zr.WorkingMemory(text="今天杭州天气怎么样", ocr_text="", has_image=False, n_tools=0)
print(e.infer(wm))
```

### 步骤 3：调 CF

- 规则很可靠 → `cf` 设 0.9+
- 规则容易误命中 → `cf` 设 0.6~0.75
- 低于阈值 0.6 → 永远不执行

**调试技巧**：`wm.fired` 会列出命中的规则链：

```python
res = e.infer(wm)
print(wm.fired)     # ['weather_search']
print(wm.trace)     # [{'rule': 'weather_search', 'cf': 0.85, 'decision': 'action'}]
```

---

## 常见坑

| 坑 | 说明 |
|---|---|
| 正则没转义 | JSON 里 `\\d` 才对，`\d` 会被 JSON 解析成 `d` |
| 优先级冲突 | 两条规则都匹配时，priority 大的先执行，执行完就 return |
| `text_has_regex` 是 `search` 不是 `fullmatch` | `^\d+$` 才能匹配「整串都是数字」，`\d+` 会匹配子串 |
| 输出规则 CF 别设太低 | 低于 0.6 不执行；但 Output 规则本来就保守，0.65~0.95 合适 |
| 规则文件必须是 `.json` | `_json_files()` 只扫 `*.json` |
| 改完 3 秒才生效 | `maybe_reload` 每 3 秒检查一次 mtime |
