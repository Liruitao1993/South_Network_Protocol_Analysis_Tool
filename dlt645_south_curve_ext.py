# -*- coding: utf-8 -*-
"""DL/T645-2007 南网宽带载波负荷曲线扩展：功率因数 DI（061205xx）。

规范来源：
- ``1-1.md`` 表 62「变量数据标识码表」
- ``低压电力线宽带载波深化应用技术手册v1.1.md`` 表 62

06120500 总功率因数 / 06120501 A功率因数 / 06120502 B功率因数 /
06120503 C功率因数 / 061205FF 功率因数曲线数据块。
"""

from typing import Dict, Optional

SOUTH_CURVE_PF_DI_MAP: Dict[str, dict] = {
    "06120500": {
        "name": "总功率因数",
        "unit": "",
        "data_type": "X.XXX",
        "length": 2,
    },
    "06120501": {
        "name": "A功率因数",
        "unit": "",
        "data_type": "X.XXX",
        "length": 2,
    },
    "06120502": {
        "name": "B功率因数",
        "unit": "",
        "data_type": "X.XXX",
        "length": 2,
    },
    "06120503": {
        "name": "C功率因数",
        "unit": "",
        "data_type": "X.XXX",
        "length": 2,
    },
    "061205FF": {
        "name": "功率因数曲线数据块",
        "unit": "",
        "data_type": "",
        "length": 0,
    },
}


def merge_south_curve_di_map(base: Optional[dict]) -> dict:
    """把南网负荷曲线功率因数 DI 并入通用 DI 表（不覆盖既有条目）。"""
    merged = dict(base or {})
    for code, info in SOUTH_CURVE_PF_DI_MAP.items():
        merged.setdefault(code, dict(info))
    return merged
