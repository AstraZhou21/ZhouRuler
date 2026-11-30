#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ZhouRuler 自测。无 pytest 也能跑：

    python tests/test_engine.py
"""

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
sys.path.insert(0, os.path.join(_ROOT, "zhouruler"))

import engine as zr  # noqa: E402

PASS = 0
FAIL = 0


def check(name, got, want):
    global PASS, FAIL
    ok = got == want
    if ok:
        PASS += 1
        print("  ✅ %s" % name)
    else:
        FAIL += 1
        print("  ❌ %s\n     got : %r\n     want: %r" % (name, got, want))


def ask(e, text, ocr_text="", has_image=False, n_tools=0):
    wm = zr.WorkingMemory(text=text, ocr_text=ocr_text,
                          has_image=has_image, n_tools=n_tools)
    return e.infer(wm), wm


def main():
    print("=" * 66)
    print("CF 合并")
    print("=" * 66)
    check("0.6 + 0.5", round(zr.cf_combine(0.6, 0.5), 4), 0.8)
    check("-0.6 + -0.5", round(zr.cf_combine(-0.6, -0.5), 4), -0.8)
    check("0.8 + -0.3", round(zr.cf_combine(0.8, -0.3), 4), 0.7143)
    check("clamp 1.5", zr.cf_clamp(1.5), 1.0)
    check("clamp -1.5", zr.cf_clamp(-1.5), -1.0)

    print("\n" + "=" * 66)
    print("规则命中")
    print("=" * 66)
    e = zr.get_engine(rules_dir=os.path.join(_ROOT, "rules"), threshold=0.6)
    print("  规则数：输入 %d / 输出 %d\n" % (len(e.input_rules), len(e.output_rules)))

    cases = [
        ("1+1=?", ("reply", "2")),
        ("23*7=多少", ("reply", "161")),
        ("100/4", ("reply", "25")),
        ("hello 倒过来", ("reply", "olleh")),
        ("abc 转成大写", ("reply", "ABC")),
    ]
    for q, want in cases:
        res, wm = ask(e, q)
        check("%-14s → %s" % (q, wm.fired), res, want)

    # 日期类只检查类型和前缀
    res, wm = ask(e, "今天几号")
    ok = res and res[0] == "reply" and "年" in res[1] and "星期" in res[1]
    check("今天几号 → %s" % wm.fired, ok, True)

    res, wm = ask(e, "1公里等于多少米")
    check("1公里等于多少米 → %s" % wm.fired, res, ("reply", "1 公里 = 1000 米"))

    res, wm = ask(e, "0xFF 是多少")
    check("0xFF 是多少 → %s" % wm.fired, res, ("reply", "0xFF = 255"))

    # 不该干预的
    for q in ["帮我写一个快速排序", "解释一下 transformer", "这个项目怎么用"]:
        res, wm = ask(e, q)
        check("%-16s → 不干预" % q, res, None)

    print("\n" + "=" * 66)
    print("输出侧清洗")
    print("=" * 66)
    wm = zr.WorkingMemory(text="x", ocr_text="", has_image=False, n_tools=0)
    dirty = "好的，我来帮你分析。答案是 42。"
    cleaned = e.clean_output(wm, dirty)
    check("削「好的，我来帮你」", cleaned, "分析。答案是 42。")

    print("\n" + "=" * 66)
    print("结果：%d 通过 / %d 失败" % (PASS, FAIL))
    print("=" * 66)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
