#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""ZhouRuler —— 产生式规则引擎（MYCIN 风格）。

为什么需要它
------------
盘古 R-7B-Diffusion 有几个治不好的毛病：

  1. 看到含糊的题目会辩论几百字（「但是，题目要求…所以，我们无法…」）
  2. 不确定该不该调工具，先在 prompt 里纠结
  3. 输出开头的客套、自我介绍、道歉腔甩不掉

这些**不是生成问题**，是**路由问题**——压根不该让模型处理的时候让它处理了。

这个引擎负责在模型之前/之后各卡一道：

    用户输入 → [输入侧规则] → 命中就自己干（读文件/搜索/反问/直答）
                            → 没命中才交给模型
    模型输出 → [输出侧规则] → 去客套/去思考链/去幻觉/保代码

规则全部写在 rules/*.json 里，改规则不用改代码。

CF（确定性因子）
----------------
沿用 MYCIN 的定义，取值 -1 ~ +1：
    -1  绝对不成立
     0  无关
    +1  绝对成立

两条规则支持同一结论时按 MYCIN 公式合并：
    都为正：  a + b * (1 - a)
    都为负：  a + b * (1 + a)
    一正一负：(a + b) / (1 - min(|a|, |b|))

CF 低于阈值（默认 0.6）的结论不执行，交回模型——宁可让模型多说两句，
也不要用一条半吊子规则瞎猜。

作者
----
周元勋 (Zhou Yuanxun)

许可
----
MIT
"""

from __future__ import annotations

__author__ = "Zhou Yuanxun (周元勋)"
__version__ = "0.1.0"
__license__ = "MIT"

import json
import os
import re
import sys
import threading
import time

# ---------------------------------------------------------------------------
# 确定性因子
# ---------------------------------------------------------------------------

CF_MIN = -1.0
CF_MAX = 1.0


def cf_clamp(x: float) -> float:
    return CF_MAX if x > CF_MAX else (CF_MIN if x < CF_MIN else x)


def cf_combine(a: float, b: float) -> float:
    """MYCIN 的 CF 合并公式。"""
    a = cf_clamp(a)
    b = cf_clamp(b)
    if a >= 0 and b >= 0:
        return cf_clamp(a + b * (1.0 - a))
    if a <= 0 and b <= 0:
        return cf_clamp(a + b * (1.0 + a))
    denom = 1.0 - min(abs(a), abs(b))
    if denom <= 1e-9:
        return 0.0
    return cf_clamp((a + b) / denom)


# ---------------------------------------------------------------------------
# 事实（工作内存）
# ---------------------------------------------------------------------------

_I18N_EN_RATIO = re.compile(r"[A-Za-z]")


class WorkingMemory(object):
    """一次推理用的事实槽。输入侧和输出侧共用同一个类。"""

    def __init__(self, text="", ocr_text="", has_image=False, n_tools=0,
                 model_output="", user_lang="zh"):
        self.text = text or ""                 # 用户原始文本
        self.ocr_text = ocr_text or ""         # OCR 提取的文字
        self.has_image = bool(has_image)
        self.n_tools = int(n_tools or 0)
        self.model_output = model_output or "" # 模型原始输出（输出侧用）
        self.user_lang = user_lang
        self.facts = {}                        # 推理过程中产生的结论 {name: cf}
        self.fired = []                        # 已触发的规则（按顺序）
        self.trace = []                        # 解释用：每步为什么触发
        self.slots = {}                        # 规则抽取出来的参数（路径、关键词…）

    # ---- 事实读写 -------------------------------------------------------
    def get(self, name, default=None):
        return self.facts.get(name, default)

    def assert_fact(self, name, cf):
        cur = self.facts.get(name, 0.0)
        self.facts[name] = cf_combine(cur, cf)
        return self.facts[name]

    def suggest(self, name, cf):
        """同 assert_fact，但不参与合并（用于「建议」型结论）。"""
        self.facts.setdefault(name, cf_clamp(cf))

    # ---- 供条件判断用的派生量 -------------------------------------------
    @property
    def text_len(self):
        return len(self.text.strip())

    @property
    def ocr_len(self):
        return len(self.ocr_text.strip())

    @property
    def en_ratio(self):
        """模型输出里英文字母占比，用来判断「该中文却输出了英文」。"""
        out = self.model_output
        if not out:
            return 0.0
        letters = len(_I18N_EN_RATIO.findall(out))
        return letters / max(1, len(out))

    def note(self, why):
        self.trace.append(why)


# ---------------------------------------------------------------------------
# 条件（DSL）
# ---------------------------------------------------------------------------
# 条件写成 JSON，支持这几种：
#   {"text_has_any":   ["a", "b"]}        文本里出现任意一个
#   {"text_has_all":   ["a", "b"]}        全都要出现
#   {"text_not_has_any": ["a"]}           一个都不能出现
#   {"text_has_regex": "..."}             正则
#   {"has_image": true}                   有图片
#   {"ocr_len_lt": 20}                    OCR 文字少于 N 字
#   {"text_len_lt": 5}                    用户文本少于 N 字
#   {"tool_count_gt": 0}                  客户端传了工具
#   {"en_ratio_gt": 0.5}                  输出英文占比
#   {"output_has_any": ["抱歉", "好的"]}   模型输出里出现
#   {"output_has_regex": "..."}
#   {"all": [cond, cond]}                 与
#   {"any": [cond, cond]}                 或
#   {"not": cond}                         非
#   {"any_fact": ["name1", "name2"]}      工作内存里已有某个结论


def _eval_cond(cond, wm):
    """返回 (是否成立, 说明)。"""
    if not isinstance(cond, dict):
        return False, "条件不是对象"

    if "all" in cond:
        for sub in cond["all"]:
            ok, why = _eval_cond(sub, wm)
            if not ok:
                return False, "all 中有一条不成立：" + why
        return True, "all 全部成立"
    if "any" in cond:
        for sub in cond["any"]:
            ok, why = _eval_cond(sub, wm)
            if ok:
                return True, "any 中有一条成立：" + why
        return False, "any 全都不成立"
    if "not" in cond:
        ok, why = _eval_cond(cond["not"], wm)
        return (not ok), ("否定成立（" + why + "）" if ok else "否定失败（" + why + "）")

    if "text_has_any" in cond:
        for kw in cond["text_has_any"]:
            if kw in wm.text:
                return True, "文本含「%s」" % kw
        return False, "文本不含任何一个关键词"
    if "text_has_all" in cond:
        for kw in cond["text_has_all"]:
            if kw not in wm.text:
                return False, "文本缺少「%s」" % kw
        return True, "文本关键词齐全"
    if "text_not_has_any" in cond:
        for kw in cond["text_not_has_any"]:
            if kw in wm.text:
                return False, "文本含了不该出现的「%s」" % kw
        return True, "文本干净"
    if "text_has_regex" in cond:
        m = re.search(cond["text_has_regex"], wm.text)
        if m:
            wm.slots.setdefault("regex_hit", m.group(0))
            return True, "正则命中「%s」" % m.group(0)[:40]
        return False, "正则未命中"
    if "has_image" in cond:
        want = bool(cond["has_image"])
        return (wm.has_image == want), ("有图片" if wm.has_image else "没有图片")
    if "ocr_len_lt" in cond:
        return (wm.ocr_len < cond["ocr_len_lt"]), "OCR 文字 %d 字" % wm.ocr_len
    if "ocr_len_gt" in cond:
        return (wm.ocr_len > cond["ocr_len_gt"]), "OCR 文字 %d 字" % wm.ocr_len
    if "text_len_lt" in cond:
        return (wm.text_len < cond["text_len_lt"]), "用户文本 %d 字" % wm.text_len
    if "text_len_gt" in cond:
        return (wm.text_len > cond["text_len_gt"]), "用户文本 %d 字" % wm.text_len
    if "tool_count_gt" in cond:
        return (wm.n_tools > cond["tool_count_gt"]), "客户端传了 %d 个工具" % wm.n_tools
    if "en_ratio_gt" in cond:
        r = wm.en_ratio
        return (r > cond["en_ratio_gt"]), "输出英文占比 %.2f" % r
    if "output_has_any" in cond:
        for kw in cond["output_has_any"]:
            if kw in wm.model_output:
                wm.slots.setdefault("output_hit", kw)
                return True, "输出含「%s」" % kw
        return False, "输出不含目标词"
    if "output_has_regex" in cond:
        m = re.search(cond["output_has_regex"], wm.model_output)
        if m:
            wm.slots.setdefault("output_regex_hit", m.group(0))
            return True, "输出正则命中"
        return False, "输出正则未命中"
    if "output_len_lt" in cond:
        return (len(wm.model_output) < cond["output_len_lt"]), "输出 %d 字" % len(wm.model_output)
    if "output_len_gt" in cond:
        return (len(wm.model_output) > cond["output_len_gt"]), "输出 %d 字" % len(wm.model_output)
    if "any_fact" in cond:
        for name in cond["any_fact"]:
            if name in wm.facts:
                return True, "已有结论「%s」" % name
        return False, "没有相关结论"

    return False, "未知条件：%s" % list(cond.keys())


# ---------------------------------------------------------------------------
# 动作（内置实现）
# ---------------------------------------------------------------------------

_READ_TARGET = re.compile(
    r"(?:读一下|读读看|读读|看看|看下|看一下|打开|读取|查看)\s*"
    r"([A-Za-z]:[\\/][^\s，。；、\n]+|[^\s，。；、\n]+\.(?:txt|md|json|csv|log|py|c|h|cpp|ini|yaml|yml|toml))",
    re.I)


def _act_read_file(wm, cfg):
    """读到内容就替换 prompt，读不到就如实说读不到。"""
    path = wm.slots.get("read_path")
    if not path:
        m = _READ_TARGET.search(wm.text)
        if not m:
            return None
        path = m.group(1).strip().strip("\"'")
        wm.slots["read_path"] = path
    try:
        with open(path, "rb") as f:
            data = f.read(2 * 1024 * 1024)
        txt = data.decode("utf-8", "replace")
        if len(data) >= 2 * 1024 * 1024:
            txt += "\n…（文件超过 2 MB，已截断）"
    except Exception as e:
        return ("prompt",
                "想读的文件 %s 读不到（%s）。请直接告诉用户读不到，不要猜内容。\n\n用户问题：%s"
                % (path, e, wm.text))
    return ("prompt",
            "文件 %s 的完整内容是：\n---\n%s\n---\n\n用户问题：%s\n"
            "（只回答用户问题，不要复述文件内容，不要解释你怎么读的。）"
            % (path, txt, wm.text))


_SEARCH_WORDS = ("搜索", "搜一下", "查一下", "查查", "百度一下", "网上查", "联网查")


def _act_web_search(wm, cfg):
    q = wm.slots.get("search_query")
    if not q:
        q = wm.text
        for k in _SEARCH_WORDS:
            q = q.replace(k, " ")
        q = q.strip(" ：:，。？?！!")
        wm.slots["search_query"] = q
    if not q:
        return None
    try:
        import urllib.parse
        import urllib.request
        url = "http://www.so.com/s?q=" + urllib.parse.quote(q)
        req = urllib.request.Request(url, headers={
            "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                           "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"),
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Accept-Encoding": "identity",
        })
        raw = urllib.request.urlopen(req, timeout=15).read().decode("utf-8", "replace")
        titles = re.findall(r"<h3[^>]*>(.*?)</h3>", raw, re.S)[:5]
        clean = []
        for t in titles:
            t = re.sub(r"<[^>]+>", "", t)
            t = re.sub(r"\s+", " ", t).strip()
            if len(t) > 4:
                clean.append(t)
        if not clean:
            return None
        body = "\n".join("%d. %s" % (i + 1, t) for i, t in enumerate(clean))
    except Exception as e:
        return ("prompt",
                "（想联网搜「%s」但没搜到：%s。请直接告诉用户没搜到，不要编造。）\n\n用户问题：%s"
                % (q, e, wm.text))
    return ("prompt",
            "「%s」的搜索结果：\n%s\n\n用户问题：%s\n"
            "（据此回答，不要编造搜索结果里没有的信息，不要说「根据搜索」。）"
            % (q, body, wm.text))


_SIMPLE_MATH = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*([+\-*/×÷])\s*(-?\d+(?:\.\d+)?)\s*[=＝]?\s*(?:多少|等于几|是几)?[?？。]?\s*$")


def _act_direct_math(wm, cfg):
    """「1+1=?」这种别劳烦模型。"""
    m = _SIMPLE_MATH.match(wm.text)
    if not m:
        return None
    a, op, b = float(m.group(1)), m.group(2), float(m.group(3))
    if op in ("+",):
        r = a + b
    elif op in ("-",):
        r = a - b
    elif op in ("*", "×"):
        r = a * b
    else:
        if abs(b) < 1e-12:
            return ("reply", "0 不能做除数。")
        r = a / b
    if abs(r - round(r)) < 1e-9:
        r = int(round(r))
    else:
        r = round(r, 10)
    return ("reply", "%s" % r)


# ---- 常识类：小模型最容易答错、但答案完全确定的部分 ----------------------

_WEEK_CN = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]

_MONTH_CN = ["1 月", "2 月", "3 月", "4 月", "5 月", "6 月",
             "7 月", "8 月", "9 月", "10 月", "11 月", "12 月"]


def _act_direct_date(wm, cfg):
    """「今天几号 / 星期几」—— 本地时间就是权威，问模型纯属浪费。"""
    now = time.localtime()
    return ("reply", "%d 年 %d 月 %d 日，%s。" % (
        now.tm_year, now.tm_mon, now.tm_mday, _WEEK_CN[now.tm_wday]))


def _act_direct_time(wm, cfg):
    """「现在几点」。"""
    now = time.localtime()
    return ("reply", "%02d:%02d:%02d。" % (now.tm_hour, now.tm_min, now.tm_sec))


def _act_direct_datetime(wm, cfg):
    """日期和时间一起问。"""
    now = time.localtime()
    return ("reply", "%d 年 %d 月 %d 日 %s，%02d:%02d:%02d。" % (
        now.tm_year, now.tm_mon, now.tm_mday, _WEEK_CN[now.tm_wday],
        now.tm_hour, now.tm_min, now.tm_sec))


# 单位换算表：每个量纲选一个基准单位，表里存「1 个该单位 = 多少基准单位」
_UNIT_BASE = {
    "length": {"公里": 1000.0, "千米": 1000.0, "km": 1000.0, "米": 1.0, "m": 1.0,
               "分米": 0.1, "厘米": 0.01, "cm": 0.01, "毫米": 0.001, "mm": 0.001,
               "英寸": 0.0254, "英尺": 0.3048, "英里": 1609.344},
    "mass":   {"吨": 1000.0, "公斤": 1.0, "千克": 1.0, "kg": 1.0, "斤": 0.5,
               "克": 0.001, "g": 0.001, "毫克": 1e-6, "磅": 0.45359237},
    "time":   {"小时": 3600.0, "钟头": 3600.0, "分钟": 60.0, "分": 60.0, "秒": 1.0},
    "data":   {"GB": 1024.0, "MB": 1.0, "KB": 1.0 / 1024, "TB": 1024.0 * 1024,
               "G": 1024.0, "M": 1.0, "K": 1.0 / 1024},
}

_UNIT_ALIAS = {}
for _dim, _tbl in _UNIT_BASE.items():
    for _u in _tbl:
        _UNIT_ALIAS.setdefault(_u.lower(), (_dim, _u))

_UNIT_EXPR = re.compile(
    r"^\s*(-?\d+(?:\.\d+)?)\s*([^\d\s=＝]+?)\s*(?:等于|是|=|换算成|换成)\s*"
    r"(?:多少|几)?\s*([^\d\s?？。]+?)\s*[?？。]?\s*$")


def _act_unit_convert(wm, cfg):
    """「1 公里等于多少米」这类单位换算，纯查表。"""
    m = _UNIT_EXPR.match(wm.text)
    if not m:
        return None
    val = float(m.group(1))
    src_raw, dst_raw = m.group(2).strip(), m.group(3).strip()
    src = _UNIT_ALIAS.get(src_raw.lower())
    dst = _UNIT_ALIAS.get(dst_raw.lower())
    if not src or not dst:
        return None
    if src[0] != dst[0]:
        return None            # 量纲不同，交回模型（比如「1 公里等于多少公斤」）
    base = val * _UNIT_BASE[src[0]][src[1]]
    out = base / _UNIT_BASE[dst[0]][dst[1]]
    if abs(out - round(out)) < 1e-9:
        out = int(round(out))
    else:
        out = round(out, 10)
    return ("reply", "%s %s = %s %s" % (m.group(1), src_raw, out, dst_raw))


def _act_reply(wm, cfg):
    return ("reply", cfg.get("text", ""))


# ---- 编码 / 文本 / 目录 --------------------------------------------------

_BASE_PATTERNS = [
    # 0xFF / 0b1010 / 0o17 → 十进制
    (re.compile(r"^\s*(0[xX][0-9a-fA-F]+|0[bB][01]+|0[oO][0-7]+)\s*(?:是|等于|=)?\s*"
                r"(?:多少|几)?\s*(?:十进制|10\s*进制)?\s*[?？。]?\s*$"), "auto"),
    # 「255 的十六进制」「十六进制的 255」
    (re.compile(r"^\s*(\d+)\s*(?:的|转成|换成)\s*(二进制|八进制|十进制|十六进制|16\s*进制|"
                r"2\s*进制|8\s*进制)\s*(?:是|等于|多少|几)?\s*[?？。]?\s*$"), "to"),
    (re.compile(r"^\s*(二进制|八进制|十进制|十六进制)\s*(?:的)?\s*(\d+)\s*"
                r"(?:(?:是|等于)?\s*(?:多少|几)?)?\s*[?？。]?\s*$"), "from"),
]

_BASE_MAP = {"二进制": 2, "2进制": 2, "八进制": 8, "8进制": 8,
             "十进制": 10, "10进制": 10, "十六进制": 16, "16进制": 16}


def _act_base_convert(wm, cfg):
    """进制转换：0xFF→255、255→十六进制、十六进制的 255。"""
    t = wm.text.strip()
    for pat, mode in _BASE_PATTERNS:
        m = pat.match(t)
        if not m:
            continue
        try:
            if mode == "auto":
                lit = m.group(1)
                v = int(lit, 0)
                return ("reply", "%s = %d" % (lit, v))
            if mode == "to":
                v = int(m.group(1))
                base = _BASE_MAP.get(m.group(2).replace(" ", ""), 10)
                return ("reply", "%d 的%s = %s" % (v, m.group(2), _fmt_base(v, base)))
            if mode == "from":
                base = _BASE_MAP.get(m.group(1).replace(" ", ""), 10)
                v = int(m.group(2), base) if base != 10 else int(m.group(2))
                return ("reply", "%s的 %s = %d" % (m.group(1), m.group(2), v))
        except Exception:
            return None
    return None


def _fmt_base(v, base):
    if base == 2:
        return bin(v)
    if base == 8:
        return oct(v)
    if base == 16:
        return hex(v)
    return str(v)


_TEXT_REV = re.compile(r"^\s*(?:把)?[「\"']?(.+?)[」\"']?\s*(?:倒过来|反转|反过来|倒序)\s*"
                       r"(?:写|输出|是什么)?\s*[?？。]?\s*$")
_TEXT_LEN = re.compile(r"^\s*[「\"']?(.+?)[」\"']?\s*(?:有)?\s*(?:几个字|多少字|字数|长度)\s*"
                       r"(?:是|等于|多少)?\s*[?？。]?\s*$")
_TEXT_UP = re.compile(r"^\s*(?:把)?[「\"']?(.+?)[」\"']?\s*(?:转成|变成|改成)\s*(大写|小写)\s*"
                      r"[?？。]?\s*$")


def _act_text_transform(wm, cfg):
    """字符串小把戏：反转 / 字数 / 大小写。模型做这个又慢又容易错。"""
    t = wm.text.strip()
    m = _TEXT_REV.match(t)
    if m:
        return ("reply", m.group(1)[::-1])
    m = _TEXT_LEN.match(t)
    if m:
        s = m.group(1)
        return ("reply", "「%s」共 %d 个字符（中文 %d、英文/数字 %d）"
                % (s, len(s),
                   sum(1 for c in s if "\u4e00" <= c <= "\u9fff"),
                   sum(1 for c in s if c.isascii() and c.isalnum())))
    m = _TEXT_UP.match(t)
    if m:
        s = m.group(1)
        return ("reply", s.upper() if m.group(2) == "大写" else s.lower())
    return None


def _act_list_dir(wm, cfg):
    """「看看 D:\\xxx 里有什么」—— 直接列，别让模型猜。"""
    m = re.search(r"([A-Za-z]:[\\/][^\s，。；;、]*)", wm.text)
    if not m:
        return None
    p = m.group(1).strip("\"'")
    try:
        if not os.path.isdir(p):
            return ("reply", "目录不存在：%s" % p)
        names = sorted(os.listdir(p))
    except Exception as e:
        return ("reply", "读不了这个目录：%s" % e)
    if not names:
        return ("reply", "%s 是空目录。" % p)
    lines = []
    for n in names[:60]:
        full = os.path.join(p, n)
        lines.append(("[D] " if os.path.isdir(full) else "[F] ") + n)
    more = "" if len(names) <= 60 else "\n…（还有 %d 项未列出）" % (len(names) - 60)
    return ("reply", "%s 共 %d 项：\n%s%s" % (p, len(names), "\n".join(lines), more))

def _act_passthrough(wm, cfg):
    return ("passthrough", cfg.get("text"))


# ---------------------------------------------------------------------------
# 输出侧清理动作（返回清洗后的字符串）
# ---------------------------------------------------------------------------

_DEFAULT_PREAMBLE = [
    "好的，", "好的！", "好的。", "当然可以", "当然，", "没问题，", "没问题！",
    "我很乐意", "我来帮你", "让我来", "以下是我的回答", "以下是",
    "明白，", "明白了，", "收到，",
]

_DEFAULT_SELF_INTRO = [
    "我是华为公司开发的盘古大模型", "我是华为盘古大模型", "我是华为公司自主研发的",
    "我是 DeepSeek", "我是通义千问", "我是 Qwen", "作为盘古大模型",
    "我是由华为", "我是华为公司",
]

_DEFAULT_APOLOGY = [
    "抱歉，", "对不起，", "不好意思，", "很抱歉", "实在抱歉",
]


def _strip_prefixes(text, items, limit=3):
    """反复削掉开头的客套，最多 limit 次。"""
    out = text
    hit = 0
    for _ in range(limit):
        changed = False
        head = out.lstrip()
        for p in items:
            if head.startswith(p):
                out = head[len(p):].lstrip()
                changed = True
                hit += 1
                break
        if not changed:
            break
    return out, hit


def _cut_repeats(txt, min_len=1, max_len=80, keep=2):
    """砍掉「同一段话反复出现」的尾巴，只留前 keep 次。

    这块扩散模型（盘古 R-7B-Diffusion）收尾阶段会退化成
    「同一字符 / 同一短句无限重复」——实测出现过一整屏 `，，，，，，，，，`，
    也有「研发研发研发」「领域领域领域」这种。

    做法：从短到长找「末尾正好重复 >=3 次的最短单元」，保留前 keep 次，
    末尾补一个省略号。min_len=1 能治单字符复读，min_len=4 不会误伤正常中文。
    """
    if not txt:
        return txt
    for unit_len in range(min_len, min(max_len, len(txt) // 3) + 1):
        unit = txt[-unit_len:]
        if not unit.strip():
            continue
        i = len(txt) - unit_len
        cnt = 1
        while i - unit_len >= 0 and txt[i - unit_len:i] == unit:
            cnt += 1
            i -= unit_len
        if cnt >= 3:
            return txt[:i + unit_len * keep].rstrip() + " …"
    return txt


# ---------------------------------------------------------------------------
# 规则 & 规则库
# ---------------------------------------------------------------------------

class Rule(object):
    __slots__ = ("name", "desc", "priority", "cf", "phase", "when", "then", "enabled")

    def __init__(self, raw):
        self.name = raw.get("name", "?")
        self.desc = raw.get("desc", "")
        self.priority = int(raw.get("priority", 50))
        self.cf = float(raw.get("cf", 0.8))
        self.phase = raw.get("phase", "input")
        self.when = raw.get("when", {})
        self.then = raw.get("then", {})
        self.enabled = bool(raw.get("enabled", True))

    def __repr__(self):
        return "<Rule %s p=%d cf=%.2f>" % (self.name, self.priority, self.cf)


class RuleBase(object):
    """规则库：从 JSON 目录加载，支持热重载。"""

    def __init__(self, path=None):
        self.path = path or os.path.join(os.path.dirname(os.path.abspath(__file__)), "rules")
        self.input_rules = []
        self.output_rules = []
        self._mtime = {}
        self.reload()

    def _json_files(self):
        if not os.path.isdir(self.path):
            return []
        return [os.path.join(self.path, f) for f in sorted(os.listdir(self.path))
                if f.endswith(".json")]

    def reload(self):
        rules = []
        for fp in self._json_files():
            try:
                with open(fp, "r", encoding="utf-8") as f:
                    data = json.load(f)
                self._mtime[fp] = os.path.getmtime(fp)
                for raw in (data.get("rules") or []):
                    rules.append(Rule(raw))
            except Exception as e:
                sys.stderr.write("[rules] 加载 %s 失败：%s\n" % (fp, e))
        self.input_rules = sorted([r for r in rules if r.phase == "input" and r.enabled],
                                  key=lambda x: -x.priority)
        self.output_rules = sorted([r for r in rules if r.phase == "output" and r.enabled],
                                   key=lambda x: -x.priority)
        return len(self.input_rules), len(self.output_rules)

    def maybe_reload(self, min_interval=3.0):
        """改 JSON 后不重启也生效。"""
        now = time.time()
        if now - getattr(self, "_last_check", 0) < min_interval:
            return False
        self._last_check = now
        changed = False
        for fp in self._json_files():
            try:
                mt = os.path.getmtime(fp)
            except OSError:
                continue
            if self._mtime.get(fp) != mt:
                changed = True
                break
        if changed:
            self.reload()
        return changed


# ---------------------------------------------------------------------------
# 推理机
# ---------------------------------------------------------------------------

ACTION_TABLE = {
    "read_file":       _act_read_file,
    "web_search":      _act_web_search,
    "direct_math":     _act_direct_math,
    "direct_date":     _act_direct_date,
    "direct_time":     _act_direct_time,
    "direct_datetime": _act_direct_datetime,
    "unit_convert":    _act_unit_convert,
    "base_convert":    _act_base_convert,
    "text_transform":  _act_text_transform,
    "list_dir":        _act_list_dir,
    "reply":           _act_reply,
    "passthrough":     _act_passthrough,
}


class Engine(object):
    def __init__(self, rule_base, threshold=0.6, log=None):
        self.rb = rule_base
        self.threshold = threshold
        self._log = log or (lambda m: None)
        self._lock = threading.Lock()

    @property
    def input_rules(self):
        return self.rb.input_rules

    @property
    def output_rules(self):
        return self.rb.output_rules

    # ---- 输入侧：前向链 ------------------------------------------------
    def infer(self, wm):
        """按优先级跑输入规则，第一条 CF 达标的就执行。

        返回 ("reply", 文本) / ("prompt", 改写后的 prompt) / None（不干预）
        """
        with self._lock:
            self.rb.maybe_reload()
            for rule in self.rb.input_rules:
                ok, why = _eval_cond(rule.when, wm)
                if not ok:
                    continue
                cf = wm.assert_fact(rule.name, rule.cf)
                wm.note("%s 成立（%s），CF=%.2f" % (rule.name, why, cf))
                if cf < self.threshold:
                    wm.note("  → CF 低于阈值 %.2f，跳过" % self.threshold)
                    continue
                action = rule.then.get("action", "passthrough")
                impl = ACTION_TABLE.get(action)
                if impl is None:
                    wm.note("  → 未知动作 %s，跳过" % action)
                    continue
                try:
                    res = impl(wm, rule.then)
                except Exception as e:
                    wm.note("  → 动作 %s 抛错：%s" % (action, e))
                    self._log("规则 %s 动作抛错：%s" % (rule.name, e))
                    continue
                if res is None:
                    wm.note("  → 动作 %s 返回空，继续下一条" % action)
                    continue
                wm.fired.append(rule.name)
                self._log("规则命中：%s → %s" % (rule.name, res[0]))
                return res
            return None

    # ---- 输出侧：后处理链 ----------------------------------------------
    def clean_output(self, wm, text):
        """按输出规则清洗模型输出。返回清洗后的文本。"""
        if not text:
            return text
        with self._lock:
            self.rb.maybe_reload()
            out = text
            for rule in self.rb.output_rules:
                wm.model_output = out
                ok, why = _eval_cond(rule.when, wm)
                if not ok:
                    continue
                action = rule.then.get("action", "")
                try:
                    if action == "strip_prefix":
                        items = rule.then.get("items") or []
                        out2, n = _strip_prefixes(out, items)
                        if n:
                            self._log("输出规则 %s：削掉 %d 处开头客套" % (rule.name, n))
                            out = out2
                    elif action == "strip_sentences":
                        pats = rule.then.get("patterns") or []
                        # repl 默认空串（删掉）；传 "\\1" 可以「保留一份」
                        repl = rule.then.get("repl", "")
                        for p in pats:
                            out = re.sub(p, repl, out)
                    elif action == "truncate":
                        n = int(rule.then.get("n", 0))
                        if n > 0 and len(out) > n:
                            out = out[:n]
                    elif action == "cut_repeats":
                        # 块扩散 / 贪心解码的复读治理：末尾同一段重复 >=3 次就砍掉
                        before = len(out)
                        out = _cut_repeats(
                            out,
                            min_len=int(rule.then.get("min_len", 1)),
                            max_len=int(rule.then.get("max_len", 80)),
                            keep=int(rule.then.get("keep", 2)),
                        )
                        if len(out) != before:
                            self._log("输出规则 %s：复读已截断 %d → %d 字" % (rule.name, before, len(out)))
                    elif action == "replace":
                        src = rule.then.get("from", "")
                        dst = rule.then.get("to", "")
                        if src:
                            out = out.replace(src, dst)
                    wm.fired.append(rule.name)
                    wm.note("输出规则 %s 生效（%s）" % (rule.name, why))
                except Exception as e:
                    self._log("输出规则 %s 出错：%s" % (rule.name, e))
            return out

    # ---- 解释器 --------------------------------------------------------
    def why(self, wm):
        return list(wm.trace)


# ---------------------------------------------------------------------------
# 单例（守护器直接用）
# ---------------------------------------------------------------------------

_RB = None
_ENGINE = None


def get_engine(log=None, threshold=0.6, rules_dir=None):
    global _RB, _ENGINE
    if _ENGINE is None:
        _RB = RuleBase(rules_dir)
        n_in, n_out = len(_RB.input_rules), len(_RB.output_rules)
        if log:
            log("规则引擎就绪：输入 %d 条 / 输出 %d 条" % (n_in, n_out))
        _ENGINE = Engine(_RB, threshold=threshold, log=log)
    return _ENGINE


# ---------------------------------------------------------------------------
# 自测
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import tempfile

    tmp = tempfile.mkdtemp(prefix="rules_")
    with open(os.path.join(tmp, "t.json"), "w", encoding="utf-8") as f:
        json.dump({"rules": [
            {"name": "t_read", "priority": 90, "cf": 0.95, "phase": "input",
             "when": {"text_has_regex": r"\.(txt|md)"},
             "then": {"action": "read_file"}},
            {"name": "t_math", "priority": 85, "cf": 0.99, "phase": "input",
             "when": {"text_has_regex": r"^\s*-?\d+\s*[+\-*/]\s*-?\d+"},
             "then": {"action": "direct_math"}},
            {"name": "t_strip", "priority": 90, "cf": 0.9, "phase": "output",
             "when": {"output_has_any": ["好的，"]},
             "then": {"action": "strip_prefix", "items": ["好的，"]}},
        ]}, f, ensure_ascii=False)

    eng = Engine(RuleBase(tmp), threshold=0.6, log=lambda m: print("  [log]", m))

    print("== CF 合并 ==")
    print("  0.6 + 0.5 =", round(cf_combine(0.6, 0.5), 4), "（应为 0.8）")
    print("  -0.6 + -0.5 =", round(cf_combine(-0.6, -0.5), 4), "（应为 -0.8）")
    print("   0.8 + -0.3 =", round(cf_combine(0.8, -0.3), 4))

    print("== 算术直答 ==")
    wm = WorkingMemory(text="1+1=?")
    print("  ", eng.infer(wm))

    print("== 输出清理 ==")
    wm2 = WorkingMemory()
    print("  ", eng.clean_output(wm2, "好的，答案是 42"))

    print("== 不命中 ==")
    wm3 = WorkingMemory(text="写个快排")
    print("  ", eng.infer(wm3))
