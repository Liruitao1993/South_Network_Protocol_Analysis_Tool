"""端到端校验（临时，入档后可删）：用户现场帧经真实解析链 → 批量摘要是否带上内层 DI/OAD。"""

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))) 

import nested_frame_detect as nfd  # noqa: E402
import protocol_registry as reg  # noqa: E402

CASES = [
    # 用户截图里的南网帧（AFN=05 上报信息，报文内容 = 645 读应答）
    (
        0,
        "68 3C 00 74 80 60 03 19 00 85 66 00 99 19 53 05 07 01 05 05 E8 01 00 21 "
        "68 74 80 60 03 19 00 68 91 15 33 36 43 39 64 4A 58 44 59 63 57 34 8A 87 34 89 9C "
        "34 8C A5 34 61 16 39 16",
    ),
]

for proto, text in CASES:
    frame = bytes.fromhex(text.replace(" ", ""))
    parser = reg.build_gui_parser(proto, None)
    table = parser.parse_to_table(frame)
    print("协议", proto, "表格行数", len(table))
    for row in table:
        if "报文内容" in str(row[0]) or "数据内容" in str(row[0]):
            print("  内层格:", row[0], "|", str(row[1])[:60], "| 解析值:", row[2])
            data = nfd.hex_cell_to_bytes(row[1])
            if data:
                det = nfd.detect_frame_protocol(data)
                print("   → bytes:", len(data), "| detect:", det)
                print("   → ids:", nfd.item_ids(data, det[0]))
            else:
                print("   → 不是完整 HEX（认不出/被截断）")
    suffix = nfd.summary_item_ids(table, proto)
    print("摘要后缀 =", repr(suffix))
