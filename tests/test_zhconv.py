"""簡繁轉換與偵測：自製句子，只轉文字、不動控制碼。"""
from galtl.tools import zhconv


def test_convert_both_ways_keeps_codes():
    assert zhconv.convert("軟體\\n<r 漢字>{名前}%s網路", "zh-Hant", "zh-Hans") == "软件\\n<r 漢字>{名前}%s网络"
    assert zhconv.convert("软件和鼠标", "zh-Hans", "zh-Hant") == "軟體和滑鼠"
    assert zhconv.convert("软件", "zh-Hans", "zh-Hant", idiom=False) == "軟件"  # 只換字形
    assert zhconv.convert("軟體", "zh-Hant", "zh-Hant") == "軟體" and zhconv.convert("", "zh-Hant", "zh-Hans") == ""


def test_detect():
    assert zhconv.detect(["這個軟體", "網路連線"])[0] == "zh-Hant"
    assert zhconv.detect(["这个软件", "网络连线"])[0] == "zh-Hans"
    assert zhconv.detect(["你好", "abc"]) == (None, 0, 0)  # 兩邊通用的字分不出來
