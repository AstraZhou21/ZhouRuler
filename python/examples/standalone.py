#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""最小可用示例 —— 不启动服务，直接在进程内调用引擎。

运行：
    python examples/standalone.py
"""

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
sys.path.insert(0, os.path.join(_ROOT, "zhouruler"))

import engine as zr  # noqa: E402


def main():
    e = zr.get_engine(rules_dir=os.path.join(_ROOT, "rules"), threshold=0.6)

    questions = [
        "1+1=?",
        "23*7=多少",
        "今天几号",
        "现在几点",
        "1公里等于多少米",
        "100MB是多少GB",
        "0xFF 是多少",
        "255 的十六进制",
        "hello 倒过来",
        "你好世界 有几个字",
        "abc 转成大写",
        "D:\\localAI\\rules 里有什么",
        # 下面这些规则不该管，应该交回模型
        "帮我写一个快速排序",
        "解释一下什么是 transformer",
    ]

    print("=" * 72)
    for q in questions:
        wm = zr.WorkingMemory(text=q, ocr_text="", has_image=False, n_tools=0)
        res = e.infer(wm)
        if res:
            kind, val = res
            print("%-28s → [%s] %s" % (q, ",".join(wm.fired), str(val)[:50]))
        else:
            print("%-28s → （不干预，交回模型）" % q)

    print("=" * 72)
    print("\n输出侧清洗演示：")
    dirty = "好的，我来帮你分析。根据搜索结果，综上所述，答案是 42。希望对你有帮助。"
    wm = zr.WorkingMemory(text="1+1=?", ocr_text="", has_image=False, n_tools=0)
    print("  原文：%s" % dirty)
    print("  清洗：%s" % e.clean_output(wm, dirty))


if __name__ == "__main__":
    main()
