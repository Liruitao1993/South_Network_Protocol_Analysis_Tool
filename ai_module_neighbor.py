# -*- coding: utf-8 -*-
"""AI模组通信协议 V1.1（26-12-15，力合微）邻居节点通信质量信息解析

协议文档：`协议文档/7.国网本地接口协议/AI模组通信协议 V1.1 261215.pdf`
同一份数据内容在两个协议中承载：
- 附录 1（国网 376.2 本地通信接口扩展）：AFN=F0H、F315 查询 CCO 邻居节点通信质量信息，
  上行数据单元即本模块解析的载荷；节点地址 6 字节 BCD **小端**。
- 附录 2（DL/T 698.45 扩展）：OAD=EB030313（GET-Request 0x05 / GET-Response 0x85），
  数据内容为 octet-string（09），内部字节布局与附录 1 相同，但节点地址 6 字节 BCD **大端**。

数据内容布局：
    节点数量 n（1B，≤100）
    n × [
        节点地址（6B，BCD）
        载波上下行通信成功率（1B，0~100）
        载波信噪比 SNR（1B，0~100）
        载波信号质量 RSSI（1B，0~100）
        无线上下行通信成功率（1B，0~100）
        无线信噪比 SNR（1B，0~100）
        无线信号质量 RSSI（1B，0~100）
    ]
语义：成功率为上/下行平均值；SNR/RSSI 按最小 dB=0、最大 dB=100 比例转换；无相关信息填 0。
"""

from typing import Any, Dict, List, Optional

NEIGHBOR_NODE_LEN = 12  # 6B 地址 + 6×1B 指标
NEIGHBOR_MAX_NODES = 100

#: (字段名, 说明) 顺序与载荷中 6 个指标字节一一对应
METRIC_FIELDS = (
    ("载波上下行通信成功率", "通信成功率(%)：0~100，取上行和下行的平均值；无载波相关信息填0"),
    ("载波信噪比SNR", "信噪比(%)：0~100，按最小dB=0、最大dB=100比例转换；无载波相关信息填0"),
    ("载波信号质量RSSI", "信号质量(%)：0~100，按最小dB=0、最大dB=100比例转换；无载波相关信息填0"),
    ("无线上下行通信成功率", "通信成功率(%)：0~100，取上行和下行的平均值；无无线相关信息填0"),
    ("无线信噪比SNR", "信噪比(%)：0~100，按最小dB=0、最大dB=100比例转换；无无线相关信息填0"),
    ("无线信号质量RSSI", "信号质量(%)：0~100，按最小dB=0、最大dB=100比例转换；无无线相关信息填0"),
)


def parse_neighbor_quality(data: bytes, *, address_big_endian: bool) -> Optional[Dict[str, Any]]:
    """解析邻居节点通信质量信息数据内容（不含 octet-string 头/外层帧）。

    Args:
        data: 从「节点数量」开始的载荷字节。
        address_big_endian: 地址 6 字节的字节序。698 附录 2 为大端（True），
            国网 376.2 AFN=F0H F315 为小端（False，显示时需逆序）。

    Returns:
        载荷为空时返回 None；否则返回：
        {
            "count": int,              # 声明的节点数量
            "over_limit": bool,        # 是否超过规范上限 100
            "nodes": [                 # 已完整解析的节点
                {
                    "index": int,      # 1-based 序号
                    "offset": int,     # 节点起始偏移（相对 data 开头）
                    "address": str,    # 按协议字节序还原后的 BCD 地址（12 位十六进制）
                    "address_raw": str,  # 线序原始 6 字节 hex
                    "metrics": [
                        {"name": str, "value": int, "raw": str, "desc": str},
                        ...  # 6 项，顺序同 METRIC_FIELDS
                    ],
                },
                ...
            ],
            "truncated": bool,         # 声明节点数多于剩余数据
            "next_offset": int,        # 最后完整节点之后的偏移（截断时即缺口起点）
            "remaining": int,          # 截断时剩余字节数，否则 0
            "trailing": bytes,         # 所有节点解析完后的多余字节
        }
    """
    if not data:
        return None

    count = data[0]
    data_len = len(data)
    offset = 1
    nodes: List[Dict[str, Any]] = []
    truncated = False
    remaining = 0

    for index in range(1, count + 1):
        if offset + NEIGHBOR_NODE_LEN > data_len:
            truncated = True
            remaining = data_len - offset
            break
        raw_addr = data[offset:offset + 6]
        addr_bytes = raw_addr if address_big_endian else raw_addr[::-1]
        values = data[offset + 6:offset + NEIGHBOR_NODE_LEN]
        metrics = []
        for (name, desc), value in zip(METRIC_FIELDS, values):
            metrics.append({
                "name": name,
                "value": value,
                "raw": f"{value:02X}",
                "desc": desc,
            })
        nodes.append({
            "index": index,
            "offset": offset,
            "address": addr_bytes.hex().upper(),
            "address_raw": raw_addr.hex().upper(),
            "metrics": metrics,
        })
        offset += NEIGHBOR_NODE_LEN

    trailing = b"" if truncated else data[offset:]
    return {
        "count": count,
        "over_limit": count > NEIGHBOR_MAX_NODES,
        "nodes": nodes,
        "truncated": truncated,
        "next_offset": offset,
        "remaining": remaining,
        "trailing": trailing,
    }
