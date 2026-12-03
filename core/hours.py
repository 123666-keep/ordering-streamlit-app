# -*- coding: utf-8 -*-
"""营业时段与当前时刻：统一口径。

早期版本写死 9–21 点，导致早班（7 点开门）记不进去，售罄时刻也只能填到 21。
这里集中一处，改这一个数字，补齐算法、缺货率、界面时间轴全部跟着走。

时间一律取北京时间（UTC+8，无夏令时），不用服务器所在时区。
"""
from datetime import datetime, timedelta, timezone

OPEN_H, CLOSE_H = 0, 24
HOURS = tuple(range(OPEN_H, CLOSE_H))

CST = timezone(timedelta(hours=8), "CST")


def hm(hour: int) -> str:
    """把小时数字写成 07:00 这样的时刻。"""
    return f"{int(hour):02d}:00"


def now() -> datetime:
    """现在（北京时间）。"""
    return datetime.now(CST)


def now_hour() -> int:
    """当前小时，钳在营业时段内：00–23。"""
    return max(OPEN_H, min(CLOSE_H - 1, now().hour))


def now_hm() -> str:
    return hm(now_hour())
