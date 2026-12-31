import struct
from typing import Dict, Any, Optional, Tuple
from protocol_tool import ControlField
from dlt645_data_codec import decode_value
import custom_di_store
import ctypes

# 内层 645 解析器缓存（协议0「添加任务 / 上报任务数据 / 上报电能表数据」的报文内容）
_INNER_645_PARSER = None


def _inner_645_parser():
    global _INNER_645_PARSER
    if _INNER_645_PARSER is None:
        from dlt645_parser import DLT645Parser
        _INNER_645_PARSER = DLT645Parser()
    return _INNER_645_PARSER


class ProtocolFrameParser:
    """南网协议帧解析器"""

    # AFN 定义（集中器 + 采集器 + 无线维护）
    AFN_MAP = {
        0x00: "确认/否认",
        0x01: "初始化模块",
        0x02: "管理任务",
        0x03: "读参数",
        0x04: "写参数",
        0x05: "上报信息",
        0x06: "请求信息",
        0x07: "传输文件",
        0x10: "维护命令（无线维护）",
        0x21: "管理电表（采集器）",
        0x22: "转发数据（采集器）",
        0x23: "读参数（采集器）",
        0x24: "传输文件（采集器）",
        0x25: "请求信息（采集器）",
        0x31: "管理映射表表计（采集器）",
        0xF0: "维护模块（厂家自定义）",
    }

    # DI3 映射
    DI3_MAP = {
        0xE8: "集中器与本地模块通信",
        0xEA: "采集器与本地模块通信"
    }

    # DI2 映射
    DI2_MAP = {
        0x00: "上下行均用，下行无数据内容",
        0x01: "上下行均用，数据内容格式一致",
        0x02: "仅下行用，上行为确认/否认报文",
        0x03: "仅下行用，带数据内容",
        0x04: "仅上行用，带数据内容",
        0x05: "仅上行用，下行为确认/否认报文",
        0x06: "上下行均用，上行无数据内容"
    }

    def parse_to_table(self, frame_bytes: bytes) -> list:
        """解析为表格数据格式（最多 2 级：父字段和子字段）

        返回：[(字段名，原始值，解析值，说明, byte_start, byte_end), ...]
        """
        table_data = []

        # 解析帧
        result = self.parse(frame_bytes)
        frame_len = len(frame_bytes)

        # 检查解析是否失败，如果失败则返回错误信息
        if result.get("解析状态") == "失败":
            error_msg = result.get("错误信息", "未知错误")
            self._add_field(table_data, "❌ 解析失败", "-", "-", error_msg, None, None)
            # 同时显示原始数据
            self._add_field(table_data, "原始数据", result.get("原始数据", "-"), "-", f"共{frame_len}字节", None, None)
            return table_data

        # 安全计算帧结构偏移量
        if frame_len < 3:
            self._add_field(table_data, "❌ 帧数据过短", "-", "-", f"仅{frame_len}字节，无法解析长度域", None, None)
            return table_data

        length_val = int.from_bytes(frame_bytes[1:3], 'little')
        user_data_len = length_val - 6
        cs_pos = 4 + user_data_len  # 校验和位置

        # 获取地址域标识
        add_flag = 0
        if "控制域" in result:
            ctrl = result["控制域"]
            if "D5 地址域标识(ADD)" in ctrl:
                add_flag = ctrl["D5 地址域标识(ADD)"]["值"]

        # 第 1 级：帧的各个组成部分
        for key, value in result.items():
            # 跳过辅助字段
            if key in ["原始数据", "解析状态", "错误信息"]:
                continue

            if isinstance(value, dict):
                if key == "帧头":
                    self._add_field(table_data, "起始字符", value.get("起始字符"), "", "帧起始标志", 0, 0)

                elif key == "长度域":
                    raw = value.get("原始字节", f"0x{value.get('长度值', 0):04X}" if value.get("长度值", 0) > 255 else f"0x{value.get('长度值', 0):02X}")
                    parsed = str(value.get("长度值", "-"))
                    comment = f"{value.get('说明', '')}, {value.get('字节序', '')}，{value.get('字节长度', '')}字节"
                    self._add_field(table_data, "长度域", raw, parsed, comment, 1, 2)

                elif key == "控制域":
                    raw = value.get("原始字节", "-")
                    self._add_field(table_data, "控制域", raw, "", "", 3, 3)
                    for subkey, subvalue in value.items():
                        if subkey == "原始字节":
                            continue
                        if isinstance(subvalue, dict):
                            bit_val = subvalue.get("位", "-")
                            val = subvalue.get("值", "-")
                            desc = subvalue.get("说明", "")
                            # 子字段原始值显示对应二进制位值
                            self._add_field(table_data, f"  {subkey}", str(bit_val), str(val), desc, 3, 3, is_child=True)

                elif key == "用户数据区":
                    self._parse_user_data_to_table(value, table_data, add_flag, cs_pos, frame_len)

                elif key == "校验和":
                    raw = value.get("校验值", "-")
                    parsed = value.get("计算值", "-")
                    result_val = value.get("校验结果", "-")
                    self._add_field(table_data, "校验和", raw, parsed, result_val, cs_pos, cs_pos)

                elif key == "结束符":
                    raw = value.get("结束字符", "-")
                    result_val = value.get("校验结果", "-")
                    self._add_field(table_data, "结束符", raw, "-", result_val, frame_len - 1, frame_len - 1)

        return table_data
    
    def _add_field(self, table_data: list, field_name: str, raw_value: str, parsed_value: str, comment: str, byte_start: Optional[int] = None, byte_end: Optional[int] = None, is_child: bool = False):
        """添加字段到表格

        byte_start/byte_end: 该字段在原始帧中的字节范围（包含两端），None 表示无对应字节
        """
        prefix = "  " if is_child else ""
        full_name = f"{prefix}{field_name}"
        table_data.append((full_name, raw_value, parsed_value, comment, byte_start, byte_end))
    
    @staticmethod
    def _estimate_byte_size(value: dict) -> int:
        """从解析字典的原始值推算字节长度，用于精准高亮"""
        raw = value.get("原始值", value.get("原始字节", ""))
        if not isinstance(raw, str):
            return 0
        clean = raw.replace("0x", "").replace("0X", "").replace(" ", "").replace("-", "")
        if clean and all(c in '0123456789abcdefABCDEF' for c in clean):
            return len(clean) // 2
        return 0

    def _parse_user_data_to_table(self, user_data: dict, table_data: list,
                                  add_flag: int, cs_pos: int, frame_len: int):
        """解析用户数据区到表格（最多 2 级），含字节偏移"""
        offset = 4  # 用户数据区在帧中的起始位置

        # 地址域
        if "地址域" in user_data:
            addr = user_data["地址域"]
            self._add_field(table_data, "地址域", "", "", "", offset, offset + 11)
            src_addr = addr.get("源地址", {})
            dst_addr = addr.get("目的地址", {})
            self._add_field(table_data, "  源地址", src_addr.get("原始值", "-"), src_addr.get("解析值", ""), "", offset, offset + 5, is_child=True)
            self._add_field(table_data, "  目的地址", dst_addr.get("原始值", "-"), dst_addr.get("解析值", ""), "", offset + 6, offset + 11, is_child=True)
            offset += 12

        # 应用功能码 AFN
        afn_keys = [k for k in user_data.keys() if "AFN" in k]
        if afn_keys:
            afn_key = afn_keys[0]
            afn = user_data[afn_key]
            raw = str(afn.get("原始值", "-"))
            # parsed_value 使用十进制值，comment 使用名称
            val = str(afn.get("十进制", "-"))
            desc = str(afn.get("名称", ""))
            self._add_field(table_data, "应用功能码 (AFN)", raw, val, desc, offset, offset)
            offset += 1

        # 帧序列号 SEQ
        seq_keys = [k for k in user_data.keys() if "SEQ" in k]
        if seq_keys:
            seq_key = seq_keys[0]
            seq = user_data[seq_key]
            raw = str(seq.get("原始值", "-"))
            val = str(seq.get("十进制", "-"))
            self._add_field(table_data, "帧序列号 (SEQ)", raw, val, "", offset, offset)
            offset += 1

        # 数据标识 DI
        di_keys = [k for k in user_data.keys() if "(DI)" in k]
        if di_keys:
            di_key = di_keys[0]
            di = user_data[di_key]
            raw = str(di.get("原始值", "-"))
            val = str(di.get("整数值", "-"))
            desc = str(di.get("业务说明", ""))
            self._add_field(table_data, "数据标识 (DI)", raw, val, desc, offset, offset + 3)
            offset += 4

        # 数据标识内容 — 字节范围: offset 到 cs_pos-1
        data_end = cs_pos - 1
        has_bytes = offset <= data_end

        if "数据标识内容" in user_data:
            content = user_data["数据标识内容"]
            if isinstance(content, dict):
                rng = (offset, data_end) if has_bytes else (None, None)
                self._add_field(table_data, "数据标识内容", "", "", "", rng[0], rng[1])

                sub_offset = offset  # 子字段偏移跟踪
                _skip_keys = {"原始值", "十进制", "说明", "描述", "值", "整数值", "业务说明", "单位", "原始字节", "原始数据", "校验结果", "解析状态", "错误信息", "解析值", "条目名称"}

                for key, value in content.items():
                    if isinstance(value, dict):
                        raw = str(value.get("原始值", value.get("原始字节", "-")))
                        val = str(value.get("十进制", value.get("解析值", value.get("说明", "-"))))
                        desc = str(value.get("说明", "")) if isinstance(value.get("说明", ""), str) else ""

                        # 尝试从原始值推算字节长度，实现精准高亮
                        byte_size = self._estimate_byte_size(value)
                        if byte_size > 0 and sub_offset + byte_size - 1 <= data_end:
                            f_start, f_end = sub_offset, sub_offset + byte_size - 1
                            sub_offset += byte_size
                        else:
                            f_start, f_end = rng

                        self._add_field(table_data, f"  {key}", raw, val, desc, f_start, f_end, is_child=True)

                        # 显示dict中的子字段（如任务模式字的响应标识、优先级等）
                        for sub_key, sub_value in value.items():
                            if sub_key in _skip_keys:
                                continue
                            if isinstance(sub_value, str):
                                self._add_field(table_data, f"    {sub_key}", "-", sub_value, "", f_start, f_end, is_child=True)
                            elif isinstance(sub_value, dict):
                                # 检查sub_value是否是结构化字段（包含原始值、解析值、说明）
                                if '原始值' in sub_value or '解析值' in sub_value:
                                    # 这是标准的结构化字段，直接显示
                                    sv_raw = str(sub_value.get("原始值", "-"))
                                    sv_val = str(sub_value.get("解析值", sub_value.get("十进制", sub_value.get("说明", "-"))))
                                    sv_desc = str(sub_value.get("说明", ""))
                                    self._add_field(table_data, f"    {sub_key}", sv_raw, sv_val, sv_desc, f_start, f_end, is_child=True)
                                else:
                                    # 这是容器dict，显示其子字段
                                    sv = sub_value.get("说明", sub_value.get("值", str(sub_value)))
                                    sd = sub_value.get("说明", "")
                                    self._add_field(table_data, f"    {sub_key}", "-", str(sv), str(sd) if sd != sv else "", f_start, f_end, is_child=True)
                            elif isinstance(sub_value, list):
                                # 嵌套列表（如负荷曲线的数据项列表）
                                self._add_field(table_data, f"    {sub_key}", f"共{len(sub_value)}项", "", "", f_start, f_end, is_child=True)
                                for item in sub_value:
                                    if isinstance(item, dict):
                                        # 判断列表项是否为结构化数据
                                        is_struct = self._is_structured(item)
                                        if is_struct:
                                            iraw = str(item.get("原始值", item.get("原始字节", "-")))
                                            ival = str(item.get("十进制", item.get("解析值", item.get("说明", "-"))))
                                            idesc = str(item.get("说明", "")) if isinstance(item.get("说明", ""), str) else ""
                                            extra_parts = []
                                            for ik, iv in item.items():
                                                if ik not in _skip_keys and not isinstance(iv, dict):
                                                    extra_parts.append(f"{ik}: {iv}")
                                            if extra_parts:
                                                idesc = (idesc + "；" + "，".join(extra_parts)).strip("；")
                                            item_name = item.get("条目名称", "项")
                                            self._add_field(table_data, f"      {item_name}", iraw, ival, idesc, f_start, f_end, is_child=True)
                                            for ik, iv in item.items():
                                                if ik in _skip_keys:
                                                    continue
                                                if isinstance(iv, dict) and self._is_structured(iv):
                                                    siraw = str(iv.get("原始值", iv.get("原始字节", "-")))
                                                    sival = str(iv.get("十进制", iv.get("解析值", iv.get("说明", "-"))))
                                                    sidesc = str(iv.get("说明", "")) if isinstance(iv.get("说明", ""), str) else ""
                                                    self._add_field(table_data, f"        {ik}", siraw, sival, sidesc, f_start, f_end, is_child=True)
                                        else:
                                            # 非结构化列表项：逐个字段渲染
                                            for ik, iv in item.items():
                                                if ik in _skip_keys:
                                                    continue
                                                if isinstance(iv, dict):
                                                    iraw = str(iv.get("原始值", iv.get("原始字节", "-")))
                                                    ival = str(iv.get("十进制", iv.get("解析值", iv.get("说明", "-"))))
                                                    idesc = str(iv.get("说明", "")) if isinstance(iv.get("说明", ""), str) else ""
                                                    self._add_field(table_data, f"      {ik}", iraw, ival, idesc, f_start, f_end, is_child=True)
                                                else:
                                                    self._add_field(table_data, f"      {ik}", str(iv), "", "", f_start, f_end, is_child=True)

                    elif isinstance(value, list):
                        # 列表字段（如从节点列表），使用父范围
                        self._add_field(table_data, f"  {key}", f"共{len(value)}项", "", "", rng[0], rng[1], is_child=True)
                        for item in value:
                            if isinstance(item, dict):
                                # 判断列表项是否为结构化数据（有原始值/说明等键）
                                is_struct = self._is_structured(item)
                                if is_struct:
                                    # 结构化列表项：作为单行渲染
                                    iraw = str(item.get("原始值", item.get("原始字节", "-")))
                                    ival = str(item.get("十进制", item.get("解析值", item.get("说明", "-"))))
                                    idesc = str(item.get("说明", "")) if isinstance(item.get("说明", ""), str) else ""
                                    # 提取非结构化键作为额外说明
                                    extra_parts = []
                                    for ik, iv in item.items():
                                        if ik not in _skip_keys and not isinstance(iv, dict):
                                            extra_parts.append(f"{ik}: {iv}")
                                    if extra_parts:
                                        idesc = (idesc + "；" + "，".join(extra_parts)).strip("；")
                                    # 使用条目名称作为字段名，如果没有则显示“项”
                                    item_name = item.get("条目名称", "项")
                                    self._add_field(table_data, f"    {item_name}", iraw, ival, idesc, rng[0], rng[1], is_child=True)
                                    # 显示dict值的子字段（如地址）
                                    for ik, iv in item.items():
                                        if ik in _skip_keys:
                                            continue
                                        if isinstance(iv, dict) and self._is_structured(iv):
                                            siraw = str(iv.get("原始值", iv.get("原始字节", "-")))
                                            sival = str(iv.get("十进制", iv.get("解析值", iv.get("说明", "-"))))
                                            sidesc = str(iv.get("说明", "")) if isinstance(iv.get("说明", ""), str) else ""
                                            self._add_field(table_data, f"      {ik}", siraw, sival, sidesc, rng[0], rng[1], is_child=True)
                                else:
                                    # 非结构化列表项：逐个字段渲染
                                    for ik, iv in item.items():
                                        if ik in _skip_keys:
                                            continue
                                        if isinstance(iv, dict):
                                            iraw = str(iv.get("原始值", iv.get("原始字节", "-")))
                                            ival = str(iv.get("十进制", iv.get("解析值", iv.get("说明", "-"))))
                                            idesc = str(iv.get("说明", "")) if isinstance(iv.get("说明", ""), str) else ""
                                            self._add_field(table_data, f"    {ik}", iraw, ival, idesc, rng[0], rng[1], is_child=True)
                                            # 显示dict子字段的子字段
                                            for sik, siv in iv.items():
                                                if sik in _skip_keys:
                                                    continue
                                                if isinstance(siv, str):
                                                    self._add_field(table_data, f"      {sik}", "-", siv, "", rng[0], rng[1], is_child=True)
                                                elif isinstance(siv, dict):
                                                    if '原始值' in siv or '解析值' in siv:
                                                        sv_raw = str(siv.get("原始值", "-"))
                                                        sv_val = str(siv.get("解析值", siv.get("十进制", siv.get("说明", "-"))))
                                                        sv_desc = str(siv.get("说明", ""))
                                                        self._add_field(table_data, f"      {sik}", sv_raw, sv_val, sv_desc, rng[0], rng[1], is_child=True)
                                                    else:
                                                        ssv = siv.get("说明", siv.get("值", str(siv)))
                                                        self._add_field(table_data, f"      {sik}", "-", str(ssv), "", rng[0], rng[1], is_child=True)
                                        else:
                                            self._add_field(table_data, f"    {ik}", str(iv), "", "", rng[0], rng[1], is_child=True)
                    else:
                        # 纯字符串/数值：尝试从hex字符串推算字节长度
                        str_val = str(value)
                        byte_size = 0
                        clean = str_val.replace(" ", "").replace("0x", "").replace("0X", "").replace("-", "")
                        if clean and all(c in '0123456789abcdefABCDEF' for c in clean):
                            byte_size = len(clean) // 2

                        if byte_size > 0 and sub_offset + byte_size - 1 <= data_end:
                            f_start, f_end = sub_offset, sub_offset + byte_size - 1
                            sub_offset += byte_size
                        else:
                            f_start, f_end = None, None

                        self._add_field(table_data, f"  {key}", str_val, "", "", f_start, f_end, is_child=True)
    
    def _get_di_key(self, user_data: dict) -> tuple:
        """获取 DI 的键"""
        if "数据标识 (DI)" not in user_data:
            return None
        
        di = user_data["数据标识 (DI)"]
        if "整数值" in di:
            di_int = int(di["整数值"], 16) if isinstance(di["整数值"], str) else di["整数值"]
            # 从 DI 组合映射中找到对应的键
            di3 = (di_int >> 24) & 0xFF
            di2 = (di_int >> 16) & 0xFF
            di1 = (di_int >> 8) & 0xFF
            di0 = di_int & 0xFF
            return (di3, di2, di1, di0)
        return None
    
    def _parse_data_content_to_table(self, di_key: tuple, content: dict, table_data: list):
        """解析数据标识内容到表格（第 2 级）"""
        self._add_field(table_data, "数据标识内容", "", "", "")
        
        # 遍历内容字段
        for key, value in content.items():
            if isinstance(value, dict):
                raw = value.get("原始值", "-")
                val = value.get("十进制", value.get("解析值", value.get("说明", "-")))
                desc = value.get("说明", "") if isinstance(value.get("说明", ""), str) else ""
                self._add_field(table_data, f"  {key}", raw, str(val), desc, is_child=True)
            else:
                # 简单值（如报文内容）
                self._add_field(table_data, f"  {key}", str(value), "", "", is_child=True)
    
    def _flatten_to_table(self, data: dict, table_data: list, indent: int = 0):
        """递归扁平化解析结果为表格数据"""
        prefix = "  " * indent
        
        for key, value in data.items():
            # 跳过辅助字段
            if key in ["原始值", "解析值", "说明", "描述", "值", "十进制", "名称", "原始字节", "校验结果", "整数值", "业务说明"]:
                continue
            
            if isinstance(value, dict):
                # 检查是否是结构化数据
                if self._is_structured(value):
                    # 提取值
                    raw = self._get_raw_value(value)
                    parsed = self._get_parsed_value(value)
                    comment = self._get_comment(value)
                    table_data.append((f"{prefix}{key}", raw, parsed, comment))
                else:
                    # 父节点 - 但对于某些特定字段，需要提取汇总信息
                    field_name = f"{prefix}{key}"
                    
                    # 特殊处理：长度域、控制域、校验和、结束符等
                    if key in ["长度域", "校验和", "结束符"]:
                        # 提取子字段的汇总信息
                        raw_val, parsed_val, comment_val = self._get_summary_for_parent(value)
                        table_data.append((field_name, raw_val, parsed_val, comment_val))
                        # 不再递归显示子字段（避免重复）
                    else:
                        # 普通父节点，只显示字段名
                        table_data.append((field_name, "", "", ""))
                        self._flatten_to_table(value, table_data, indent + 1)
            elif isinstance(value, list):
                table_data.append((f"{prefix}{key}", f"共{len(value)}项", "", ""))
                for item in value:
                    if isinstance(item, dict):
                        self._flatten_to_table(item, table_data, indent + 1)
                    else:
                        table_data.append((f"{prefix}  项", str(item), "", ""))
            else:
                # 简单值
                table_data.append((f"{prefix}{key}", str(value) if value is not None else "-", "", ""))
    
    def _get_summary_for_parent(self, data: dict) -> tuple:
        """为特定父节点提取汇总信息"""
        raw_value = "-"
        parsed_value = "-"
        comment = ""
        
        # 长度域的特殊处理
        if "原始数据" in data or "原始字节" in data:
            # 有原始数据/字节，提取
            raw_value = data.get("原始数据", data.get("原始字节", "-"))
        elif "长度值" in data:
            # 长度域：提取十六进制值
            length_val = data.get("长度值", "-")
            if isinstance(length_val, int):
                # 尝试找到原始字节
                if "原始字节" in data:
                    raw_value = data["原始字节"]
                else:
                    # 转换为十六进制
                    raw_value = f"0x{length_val:04X}" if length_val > 255 else f"0x{length_val:02X}"
            parsed_value = str(length_val)
        
        # 提取解析值
        if "解析值" in data:
            parsed_value = str(data["解析值"])
        elif "十进制" in data:
            parsed_value = str(data["十进制"])
        elif "长度值" in data and parsed_value == "-":
            parsed_value = str(data["长度值"])
        
        # 提取说明 - 组合多个子字段的说明
        comments = []
        if "说明" in data:
            comments.append(data["说明"])
        if "业务说明" in data:
            comments.append(data["业务说明"])
        if "校验结果" in data:
            comments.append(data["校验结果"])
        if "字节序" in data:
            comments.append(f"{data['字节序']}，{data.get('字节长度', '')}字节" if data.get('字节长度') else data['字节序'])
        
        comment = ", ".join(comments) if comments else ""
        
        return raw_value, parsed_value, comment
    
    def _is_structured(self, value: dict) -> bool:
        """判断是否是结构化数据"""
        structured_keys = ["原始值", "值", "原始字节", "十进制", "名称", "解析值", "整数值", "业务说明"]
        return any(k in value for k in structured_keys)
    
    def _get_raw_value(self, data: dict) -> str:
        """提取原始值"""
        if "原始值" in data:
            return str(data["原始值"])
        elif "原始字节" in data:
            return str(data["原始字节"])
        elif "值" in data:
            return str(data["值"])
        elif "整数值" in data:
            return str(data["整数值"])
        return "-"
    
    def _get_parsed_value(self, data: dict) -> str:
        """提取解析值"""
        if "解析值" in data:
            return str(data["解析值"])
        elif "十进制" in data:
            return str(data["十进制"])
        elif "名称" in data:
            return str(data["名称"])
        elif "整数值" in data:
            return str(data["整数值"])
        return "-"
    
    def _get_comment(self, data: dict) -> str:
        """提取说明"""
        if "说明" in data:
            return data["说明"]
        elif "描述" in data:
            return data["描述"]
        elif "业务说明" in data:
            return data["业务说明"]
        elif "校验结果" in data:
            return data["校验结果"]
        return ""

    # DI组合详细映射 (DI3:DI2:DI1:DI0 -> 业务说明)
    DI_COMBINATION_MAP = {
        # AFN=00H 确认/否认
        (0xE8, 0x01, 0x00, 0x01): "确认",
        (0xE8, 0x01, 0x00, 0x02): "否认",

        # AFN=01H 初始化模块
        (0xE8, 0x02, 0x01, 0x01): "复位硬件",
        (0xE8, 0x02, 0x01, 0x02): "初始化档案",
        (0xE8, 0x02, 0x01, 0x03): "初始化任务",

        # AFN=02H 管理任务
        (0xE8, 0x02, 0x02, 0x01): "添加任务",
        (0xE8, 0x02, 0x02, 0x02): "删除任务",
        (0xE8, 0x00, 0x02, 0x03): "查询未完成任务数",
        (0xE8, 0x03, 0x02, 0x04): "查询未完成任务列表",
        (0xE8, 0x04, 0x02, 0x04): "返回查询未完成任务列表",
        (0xE8, 0x03, 0x02, 0x05): "查询未完成任务详细信息",
        (0xE8, 0x04, 0x02, 0x05): "返回查询未完成任务详细信息",
        (0xE8, 0x00, 0x02, 0x06): "查询剩余可分配任务数",
        (0xE8, 0x02, 0x02, 0x07): "添加多播任务",
        (0xE8, 0x02, 0x02, 0x08): "启动任务",
        (0xE8, 0x02, 0x02, 0x09): "暂停任务",

        # AFN=03H 读参数
        (0xE8, 0x00, 0x03, 0x01): "查询厂商代码和版本信息",
        (0xE8, 0x00, 0x03, 0x02): "查询本地通信模块运行模式信息",
        (0xE8, 0x00, 0x03, 0x03): "查询主节点地址",
        (0xE8, 0x03, 0x03, 0x04): "查询通信延时时长",
        (0xE8, 0x04, 0x03, 0x04): "返回查询通信延时时长",
        (0xE8, 0x00, 0x03, 0x05): "查询从节点数量",
        (0xE8, 0x03, 0x03, 0x06): "查询从节点信息",
        (0xE8, 0x04, 0x03, 0x06): "返回查询从节点信息",
        (0xE8, 0x00, 0x03, 0x07): "查询从节点主动注册进度",
        (0xE8, 0x03, 0x03, 0x08): "查询从节点的父节点",
        (0xE8, 0x04, 0x03, 0x08): "返回查询从节点的父节点",
        (0xE8, 0x00, 0x03, 0x09): "查询映射表从节点数量",
        (0xE8, 0x03, 0x03, 0x0A): "查询从节点通信地址映射表",
        (0xE8, 0x04, 0x03, 0x0A): "返回查询从节点通信地址映射表",
        (0xE8, 0x00, 0x03, 0x0B): "查询任务建议超时时间",
        (0xE8, 0x03, 0x03, 0x0C): "查询从节点相位信息",
        (0xE8, 0x03, 0x03, 0x0D): "批量查询从节点相位信息",
        (0xE8, 0x03, 0x03, 0x0E): "查询表档案的台区识别结果",
        (0xE8, 0x03, 0x03, 0x0F): "查询多余节点的台区识别结果",
        (0xE8, 0x04, 0x03, 0x0E): "返回查询表档案的台区识别结果",
        (0xE8, 0x04, 0x03, 0x0F): "返回查询多余节点的台区识别结果",
        (0xE8, 0x03, 0x03, 0x15): "批量查询模块特征信息",
        (0xE8, 0x04, 0x03, 0x15): "批量返回查询模块特征信息",
        (0xE8, 0x03, 0x03, 0x16): "查询指定模块特征信息",
        (0xE8, 0x04, 0x03, 0x16): "返回查询指定模块特征信息",
        (0xE8, 0x03, 0x03, 0xA0): "查询即插即用功能开关",
        (0xE8, 0x04, 0x03, 0xA0): "返回查询即插即用功能开关",
        (0xE8, 0x03, 0x03, 0xA1): "查询黑名单节点信息",
        (0xE8, 0x04, 0x03, 0xA1): "返回查询黑名单节点信息",

        # AFN=04H 写参数
        (0xE8, 0x02, 0x04, 0x01): "设置主节点地址",
        (0xE8, 0x02, 0x04, 0x02): "添加从节点",
        (0xE8, 0x02, 0x04, 0x03): "删除从节点",
        (0xE8, 0x02, 0x04, 0x04): "允许/禁止从节点上报",
        (0xE8, 0x02, 0x04, 0x05): "激活从节点主动注册",
        (0xE8, 0x02, 0x04, 0x06): "终止从节点主动注册",
        (0xE8, 0x02, 0x04, 0x07): "添加从节点通信地址映射表",
        (0xE8, 0x02, 0x04, 0xA0): "设置即插即用功能开关",
        (0xE8, 0x02, 0x04, 0xA1): "添加黑名单节点",
        (0xE8, 0x02, 0x04, 0xA2): "删除黑名单节点",
        (0xE8, 0x02, 0x04, 0xA3): "设置CCO时钟",

        # AFN=05H 上报信息
        (0xE8, 0x05, 0x05, 0x01): "上报任务数据",
        (0xE8, 0x05, 0x05, 0x02): "上报从节点事件",
        (0xE8, 0x05, 0x05, 0x03): "上报从节点信息",
        (0xE8, 0x05, 0x05, 0x04): "上报从节点主动注册结束",
        (0xE8, 0x05, 0x05, 0x05): "上报任务状态",
        (0xE8, 0x05, 0x05, 0x06): "上报电能表数据",
        (0xE8, 0x05, 0x05, 0x11): "上报组合多帧任务数据",
        (0xE8, 0x05, 0x05, 0x12): "上报从节点事件扩展",
        (0xE8, 0x05, 0x05, 0xA0): "上报未识别节点信息",

        # AFN=06H 请求信息
        (0xE8, 0x06, 0x06, 0x01): "请求集中器时间",

        # AFN=07H 传输文件
        (0xE8, 0x02, 0x07, 0x01): "启动文件传输",
        (0xE8, 0x02, 0x07, 0x02): "传输文件内容",
        (0xE8, 0x00, 0x07, 0x03): "查询文件信息",
        (0xE8, 0x00, 0x07, 0x04): "查询文件处理进度",
        (0xE8, 0x03, 0x07, 0x05): "查询文件传输失败节点",
        (0xE8, 0x04, 0x07, 0x05): "返回查询文件传输失败节点",

        # 厂商扩展 - 节点运行时长
        (0xE8, 0x03, 0x03, 0x66): "查询节点运行时长",
        (0xE8, 0x04, 0x03, 0x66): "返回查询节点运行时长",

        # 厂商扩展 - 多网络信息
        (0xE8, 0x00, 0x03, 0x91): "查询多网络信息",

        # 厂商扩展 - 白名单
        (0xE8, 0x00, 0x03, 0x93): "查询白名单生效信息",

        # 深化应用 - 模块资产信息（1-1.md）
        (0xE8, 0x03, 0x03, 0x13): "查询模块资产信息",
        (0xE8, 0x04, 0x03, 0x13): "返回查询模块资产信息",
        (0xE8, 0x03, 0x03, 0x14): "批量查询模块资产信息",
        (0xE8, 0x04, 0x03, 0x14): "批量返回查询模块资产信息",

        # 厂商扩展 - 宽带应用省份
        (0xE8, 0x00, 0xF0, 0x32): "厂商详细版本信息",
        (0xE8, 0x00, 0xF0, 0xDF): "查询宽带应用省份",

        # 深化应用 - 台区识别（1-1.md）
        (0xE8, 0x03, 0x03, 0x10): "查询台区识别状态",
        (0xE8, 0x04, 0x03, 0x10): "返回查询台区识别状态",
        (0xE8, 0x04, 0x03, 0x0C): "返回查询从节点相位信息",
        (0xE8, 0x04, 0x03, 0x0D): "返回批量查询从节点相位信息",

        # 深化应用 - 台区识别写参数（1-1.md）
        (0xE8, 0x02, 0x04, 0x80): "启动台区识别",
        (0xE8, 0x02, 0x04, 0x81): "停止台区识别",

        # 深化应用 - 上报非本台区从节点信息（1-1.md）
        (0xE8, 0x05, 0x05, 0x80): "上报非本台区从节点信息",

        # 深化应用 - 交采数据（1-1.md）
        (0xE8, 0x03, 0x06, 0x02): "请求交采数据",
        (0xE8, 0x04, 0x06, 0x02): "返回请求交采数据",

        # 深化应用 - 批量查询厂商代码和版本信息（1-1.md）
        (0xE8, 0x03, 0x03, 0x12): "批量查询厂商代码和版本信息",
        (0xE8, 0x04, 0x03, 0x12): "批量返回查询厂商代码和版本信息",

        # ==================== 无线维护接口（AFN=10H）====================
        (0xE8, 0x03, 0x10, 0x10): "查询从节点邻居表",
        (0xE8, 0x04, 0x10, 0x10): "返回查询从节点邻居表",
        (0xE8, 0x03, 0x10, 0x11): "查询主节点状态",
        (0xE8, 0x04, 0x10, 0x11): "返回查询主节点状态",
        (0xE8, 0x03, 0x10, 0x12): "读取入网节点信息",
        (0xE8, 0x04, 0x10, 0x12): "返回入网节点信息",
        (0xE8, 0x03, 0x10, 0x13): "读取未入网节点信息",
        (0xE8, 0x04, 0x10, 0x13): "返回未入网节点信息",
        (0xE8, 0x02, 0x10, 0x14): "触发指定节点网络维护",
        (0xE8, 0x03, 0x10, 0x15): "请求切换通信速率和信道",
        (0xE8, 0x04, 0x10, 0x15): "响应切换通信速率和信道",
        (0xE8, 0x02, 0x10, 0x16): "恢复通信速率和信道",

        # ==================== 采集器接口（EA前缀）====================
        # 确认/否认（AFN=00H）
        (0xEA, 0x01, 0x00, 0x01): "确认（采集器）",
        (0xEA, 0x01, 0x00, 0x02): "否认（采集器）",

        # 管理电表（AFN=21H）
        (0xEA, 0x06, 0x21, 0x01): "请求表地址个数",
        (0xEA, 0x04, 0x21, 0x02): "请求表地址",
        (0xEA, 0x03, 0x21, 0x02): "返回表地址",
        (0xEA, 0x06, 0x21, 0x03): "请求采集器地址",
        (0xEA, 0x05, 0x21, 0x04): "电表探测列表",
        (0xEA, 0x06, 0x21, 0x05): "电表探测状态",
        (0xEA, 0x06, 0x21, 0x06): "请求采集器绑定地址（红外）",

        # 转发数据（AFN=22H）
        (0xEA, 0x04, 0x22, 0x01): "透传上行数据到采集器",
        (0xEA, 0x03, 0x22, 0x01): "透传上行数据到采集器应答",

        # 读参数（AFN=23H）
        (0xEA, 0x00, 0x23, 0x01): "查询厂商代码和版本信息（采集器）",

        # 传输文件（AFN=24H）
        (0xEA, 0x05, 0x24, 0x01): "启动文件传输（采集器）",
        (0xEA, 0x05, 0x24, 0x02): "传输文件内容（采集器）",
        (0xEA, 0x06, 0x24, 0x03): "请求文件信息（采集器）",
        (0xEA, 0x06, 0x24, 0x04): "请求文件处理进度（采集器）",

        # 管理映射表表计（AFN=31H）
        (0xEA, 0x06, 0x31, 0x01): "请求映射表通信地址个数",
        (0xEA, 0x04, 0x31, 0x02): "请求映射表通信地址",
        (0xEA, 0x03, 0x31, 0x02): "返回映射表通信地址",
        (0xEA, 0x05, 0x31, 0x04): "映射表探测列表",
        (0xEA, 0x06, 0x31, 0x05): "映射表探测状态",

        # 请求信息（AFN=25H）
        (0xEA, 0x06, 0x25, 0x01): "查询设备类型",

        # ==================== PLUZ扩展 - 读参数（AFN=03H）新增 ====================
        (0xE8, 0x03, 0x03, 0x61): "查询从节点实时信息",
        (0xE8, 0x04, 0x03, 0x61): "返回查询从节点实时信息",
        (0xE8, 0x03, 0x03, 0x64): "查询设备在线状态",
        (0xE8, 0x04, 0x03, 0x64): "返回查询设备在线状态",
        (0xE8, 0x03, 0x03, 0x65): "查询网络拓扑信息",
        (0xE8, 0x04, 0x03, 0x65): "返回查询网络拓扑信息",
        (0xE8, 0x00, 0x03, 0x6A): "查询最大网络规模",
        (0xE8, 0x00, 0x03, 0x6B): "查询最大网络级数",
        (0xE8, 0x00, 0x03, 0x6C): "查询允许/禁止拒绝从节点信息上报",
        (0xE8, 0x00, 0x03, 0x6D): "查询无线参数",
        (0xE8, 0x03, 0x03, 0x6E): "查询指定从节点信息",
        (0xE8, 0x04, 0x03, 0x6E): "返回查询指定从节点信息",
        (0xE8, 0x00, 0x03, 0x6F): "查询主节点运行信息",
        (0xE8, 0x03, 0x03, 0x70): "查询节点自检结果",
        (0xE8, 0x04, 0x03, 0x70): "返回查询节点自检结果",
        (0xE8, 0x00, 0x03, 0x72): "查询踢出后不允许入网时间",
        (0xE8, 0x03, 0x03, 0x74): "查询运行参数信息",
        (0xE8, 0x04, 0x03, 0x74): "返回查询运行参数信息",
        (0xE8, 0x00, 0x03, 0x90): "查询宽带载波频段",
        (0xE8, 0x00, 0x03, 0x91): "查询多网络信息",
        (0xE8, 0x00, 0x03, 0x93): "查询白名单生效信息",
        (0xE8, 0x03, 0x03, 0x96): "查询设备类型",
        (0xE8, 0x04, 0x03, 0x96): "返回查询设备类型",
        (0xE8, 0x00, 0x03, 0x97): "查询台区组网成功率",
        (0xE8, 0x03, 0x03, 0x98): "查询节点信道信息",
        (0xE8, 0x04, 0x03, 0x98): "返回查询节点信道信息",
        (0xE8, 0x00, 0x03, 0x95): "查询并发数",

        # ==================== PLUZ扩展 - 写参数（AFN=04H）新增 ====================
        (0xE8, 0x02, 0x04, 0x6A): "设置最大网络规模",
        (0xE8, 0x02, 0x04, 0x6B): "设置最大网络级数",
        (0xE8, 0x02, 0x04, 0x6C): "允许/禁止拒绝从节点信息上报",
        (0xE8, 0x02, 0x04, 0x6D): "设置无线参数",
        (0xE8, 0x02, 0x04, 0x72): "配置踢出后不允许入网时间",
        (0xE8, 0x02, 0x04, 0x74): "配置运行参数",
        (0xE8, 0x02, 0x04, 0x90): "设置宽带载波频段",
        (0xE8, 0x02, 0x04, 0x93): "允许/禁止白名单功能",
        (0xE8, 0x02, 0x04, 0xF0): "重启节点",

        # 厂家自定义 - 维护模块 (AFN=F0)
        (0xE8, 0x04, 0xF0, 0x01): "设置主节点频段",
    }

    # 错误状态字定义
    ERROR_STATUS = {
        0x00: "通信超时",
        0x01: "无效数据标识内容",
        0x02: "长度错误",
        0x03: "校验错误",
        0x04: "数据标识编码不存在",
        0x05: "格式错误",
        0x06: "表号重复",
        0x07: "表号不存在",
        0x08: "电表应用层无应答",
        0x09: "主节点忙",
        0x0A: "主节点不支持此命令",
        0x0B: "从节点不应答",
        0x0C: "从节点不在网内",
        0x0D: "添加任务时剩余可分配任务数不足",
        0x0E: "上报任务数据时任务不存在",
        0x0F: "任务ID重复",
        0x10: "查询任务时模块没有此任务",
        0x11: "任务ID不存在",
        0xFF: "其他错误"
    }

    # 模块资产信息元素 ID（表 70）
    ASSET_INFO_ELEMENT = {
        0x00: {"名称": "厂商代码", "字节数": 2, "格式": "ASCII"},
        0x01: {"名称": "软件版本号（模块）", "字节数": 2, "格式": "BCD"},
        0x02: {"名称": "Bootloader 版本号", "字节数": 1, "格式": "BIN"},
        0x05: {"名称": "芯片厂商代码", "字节数": 2, "格式": "ASCII"},
        0x06: {"名称": "软件发布日期（模块）", "字节数": 3, "格式": "YYMMDD"},
        0x08: {"名称": "模块出厂通信地址", "字节数": 6, "格式": "BIN"},
        0x09: {"名称": "硬件版本号（模块）", "字节数": 2, "格式": "BCD"},
        0x0A: {"名称": "硬件发布日期（模块）", "字节数": 3, "格式": "YYMMDD"},
        0x0B: {"名称": "软件版本号（芯片）", "字节数": 2, "格式": "BCD"},
        0x0C: {"名称": "软件发布日期（芯片）", "字节数": 3, "格式": "YYMMDD"},
        0x0D: {"名称": "硬件版本号（芯片）", "字节数": 2, "格式": "BCD"},
        0x0E: {"名称": "硬件发布日期（芯片）", "字节数": 3, "格式": "YYMMDD"},
        0x0F: {"名称": "应用程序版本号", "字节数": 2, "格式": "BCD"},
        0x10: {"名称": "通信模块资产编码", "字节数": 24, "格式": "ASCII"},
    }

    # 自定义DI配置文件路径（真正的读写统一在 custom_di_store，此处仅作兼容别名）
    CUSTOM_DI_FILE = custom_di_store.CUSTOM_DI_FILE

    def __init__(self):
        self._load_custom_di()

    def _load_custom_di(self):
        """从 custom_di.json 加载用户自定义DI条目，合并到 DI_COMBINATION_MAP"""
        for entry in custom_di_store.load_custom_di():
            key = custom_di_store.key_of(entry)
            if key is not None and key not in self.DI_COMBINATION_MAP:
                self.DI_COMBINATION_MAP[key] = entry.get("desc", "")

    @staticmethod
    def save_custom_di(entries: list):
        """保存自定义DI条目到 custom_di.json（委托 custom_di_store 单源读写）"""
        custom_di_store.save_custom_di(entries)

    @staticmethod
    def load_custom_di_list() -> list:
        """读取 custom_di.json 返回列表（委托 custom_di_store 单源读写）"""
        return custom_di_store.load_custom_di()

    def parse(self, frame_bytes: bytes) -> Dict[str, Any]:
        """解析协议帧

        Args:
            frame_bytes: 原始帧数据

        Returns:
            JSON格式的解析结果
        """
        result = {
            "原始数据": frame_bytes.hex().upper(),
            "解析状态": "成功",
            "错误信息": None
        }

        try:
            # 基本长度检查
            if len(frame_bytes) < 8:
                raise ValueError("帧长度太短，最小长度为8字节")

            # 解析帧头
            pos = 0
            start_char = frame_bytes[pos]
            result["帧头"] = {
                "起始字符": f"0x{start_char:02X}",
                "说明": "帧起始标志"
            }

            if start_char != 0x68:
                result["帧头"]["警告"] = "起始字符不是0x68"

            pos += 1

            # 解析长度
            length = int.from_bytes(frame_bytes[pos:pos+2], 'little')
            result["长度域"] = {
                "长度值": length,
                "字节长度": 2,
                "字节序": "小端序",
                "说明": "用户数据区长度+6字节固定长度"
            }
            pos += 2

            # 解析控制域
            control_byte = frame_bytes[pos]
            control = self._parse_control_field(control_byte)
            result["控制域"] = control
            pos += 1

            # 计算用户数据区实际长度
            user_data_len = length - 6  # 减去6字节固定长度

            if len(frame_bytes) < pos + user_data_len + 2:  # +2 for CS and end
                raise ValueError(f"帧数据长度不足，期望至少{pos + user_data_len + 2}字节")

            # 解析用户数据区
            user_data = frame_bytes[pos:pos+user_data_len]
            result["用户数据区"] = self._parse_user_data(user_data, control)
            pos += user_data_len

            # 解析校验和
            cs = frame_bytes[pos]
            calculated_cs = self._calculate_checksum(frame_bytes[3:pos])
            cs_ok = cs == calculated_cs
            result["校验和"] = {
                "校验值": f"0x{cs:02X}",
                "计算值": f"0x{calculated_cs:02X}",
                "校验结果": "通过" if cs_ok else "失败"
            }
            if not cs_ok:
                result["解析状态"] = "失败"
                result["错误信息"] = f"校验和错误，期望 0x{calculated_cs:02X}，实际 0x{cs:02X}"
            pos += 1

            # 解析结束符
            end_char = frame_bytes[pos]
            end_ok = end_char == 0x16
            result["结束符"] = {
                "结束字符": f"0x{end_char:02X}",
                "校验结果": "正确" if end_ok else "错误"
            }
            if not end_ok and result.get("解析状态") != "失败":
                result["解析状态"] = "失败"
                result["错误信息"] = f"结束符错误，期望 0x16，实际 0x{end_char:02X}"

        except Exception as e:
            result["解析状态"] = "失败"
            result["错误信息"] = str(e)

        return result

    def _parse_control_field(self, control_byte: int) -> Dict[str, Any]:
        """解析控制域
        位布局: D7=DIR, D6=PRM, D5=ADD, D4~D3=VER, D2~D0=保留
        """
        dir_flag = (control_byte >> 7) & 0x01
        prm = (control_byte >> 6) & 0x01
        add = (control_byte >> 5) & 0x01
        ver = (control_byte >> 3) & 0x03  # D4~D3, 2 bits
        reserved = control_byte & 0x07    # D2~D0, 3 bits

        # 二进制字符串
        full_bits = f"{control_byte:08b}"

        return {
            "原始字节": f"0x{control_byte:02X}",
            "D7 传输方向(DIR)": {
                "值": dir_flag,
                "位": full_bits[0],
                "说明": "下行帧(集中器->模块)" if dir_flag == 0 else "上行帧(模块->集中器)"
            },
            "D6 启动标志(PRM)": {
                "值": prm,
                "位": full_bits[1],
                "说明": "从动站" if prm == 0 else "启动站"
            },
            "D5 地址域标识(ADD)": {
                "值": add,
                "位": full_bits[2],
                "说明": "不带地址域" if add == 0 else "带地址域"
            },
            "D4~D3 协议版本(VER)": {
                "值": ver,
                "位": f"{full_bits[3:5]}({ver})",
                "说明": f"版本{ver}"
            },
            "D2~D0 保留位": {
                "值": reserved,
                "位": f"{full_bits[5:8]}({reserved})",
                "说明": f"保留(reserved={reserved})"
            }
        }

    def _parse_user_data(self, user_data: bytes, control: Dict[str, Any]) -> Dict[str, Any]:
        """解析用户数据区"""
        result = {
            "原始数据": user_data.hex().upper(),
            "长度": len(user_data)
        }

        if len(user_data) == 0:
            result["说明"] = "用户数据区为空"
            return result

        pos = 0

        # 解析地址域
        add = control["D5 地址域标识(ADD)"]["值"]
        if add == 1 and len(user_data) >= 12:
            src_raw = user_data[pos:pos+6].hex().upper()
            src_parsed = user_data[pos:pos+6][::-1].hex().upper()
            dst_raw = user_data[pos+6:pos+12].hex().upper()
            dst_parsed = user_data[pos+6:pos+12][::-1].hex().upper()
            result["地址域"] = {
                "源地址": {"原始值": src_raw, "解析值": src_parsed},
                "目的地址": {"原始值": dst_raw, "解析值": dst_parsed}
            }
            pos += 12

        # 解析AFN
        if len(user_data) > pos:
            afn = user_data[pos]
            afn_name = self.AFN_MAP.get(afn, f"未知AFN({afn:02X})")
            result["应用功能码(AFN)"] = {
                "原始值": f"0x{afn:02X}",
                "十进制": afn,
                "名称": afn_name
            }
            pos += 1

        # 解析序列号
        if len(user_data) > pos:
            seq = user_data[pos]
            result["帧序列号(SEQ)"] = {
                "原始值": f"0x{seq:02X}",
                "十进制": seq
            }
            pos += 1

        # 解析DI
        di_combination = None
        if len(user_data) >= pos + 4:
            di_bytes = user_data[pos:pos+4]
            di_value = int.from_bytes(di_bytes, 'little')
            # DI字段按小端序存储：di_bytes[0]是最低字节(DI0)，di_bytes[3]是最高字节(DI3)
            di3, di2, di1, di0 = di_bytes[3], di_bytes[2], di_bytes[1], di_bytes[0]

            # 查找DI组合说明
            di_combination = (di3, di2, di1, di0)
            di_description = self.DI_COMBINATION_MAP.get(di_combination, None)

            result["数据标识(DI)"] = {
                "原始值": di_bytes.hex().upper(),
                "整数值": f"0x{di_value:08X}",
                "业务说明": di_description if di_description else f"未知DI组合({di3:02X}:{di2:02X}:{di1:02X}:{di0:02X})",
                "DI3": {
                    "值": f"0x{di3:02X}",
                    "说明": self.DI3_MAP.get(di3, f"未知({di3:02X})")
                },
                "DI2": {
                    "值": f"0x{di2:02X}",
                    "说明": self.DI2_MAP.get(di2, f"未知({di2:02X})")
                },
                "DI1(AFN)": f"0x{di1:02X}",
                "DI0(子类型)": f"0x{di0:02X}"
            }
            pos += 4

        # 剩余数据作为数据标识内容
        if len(user_data) > pos and di_combination is not None:
            data_content = user_data[pos:]
            # 根据DI组合解析数据内容
            parsed_content = self._parse_di_data_content(di_combination, data_content)
            result["数据标识内容"] = parsed_content

        return result

    # ==================== 数据内容解析方法 ====================

    def _parse_di_data_content(self, di_combination: Tuple[int, int, int, int], data_content: bytes) -> Dict[str, Any]:
        """根据DI组合解析数据内容"""
        parser = self._get_data_content_parser(di_combination)
        if parser:
            try:
                return parser(data_content)
            except Exception as e:
                return {
                    "解析状态": "失败",
                    "错误信息": str(e),
                    "原始数据": data_content.hex().upper()
                }
        return {
            "原始数据": data_content.hex().upper(),
            "长度": len(data_content),
            "说明": "暂无此DI类型的详细解析"
        }

    def _get_data_content_parser(self, di_combination: Tuple[int, int, int, int]):
        """获取DI组合对应的数据内容解析方法"""
        parsers = {
            # AFN=00H 确认/否认
            (0xE8, 0x01, 0x00, 0x01): self._parse_confirm_data,          # 确认
            (0xE8, 0x01, 0x00, 0x02): self._parse_deny_data,             # 否认

            # AFN=01H 初始化模块
            (0xE8, 0x02, 0x01, 0x01): self._parse_reset_hardware_data,   # 复位硬件
            (0xE8, 0x02, 0x01, 0x02): self._parse_init_archive_data,     # 初始化档案
            (0xE8, 0x02, 0x01, 0x03): self._parse_init_task_data,        # 初始化任务

            # AFN=02H 管理任务
            (0xE8, 0x02, 0x02, 0x01): self._parse_add_task_data,         # 添加任务
            (0xE8, 0x02, 0x02, 0x02): self._parse_delete_task_data,      # 删除任务
            (0xE8, 0x00, 0x02, 0x03): self._parse_query_incomplete_task_count_data,  # 查询未完成任务数
            (0xE8, 0x03, 0x02, 0x04): self._parse_query_incomplete_task_list_data,   # 查询未完成任务列表
            (0xE8, 0x04, 0x02, 0x04): self._parse_return_incomplete_task_list_data,  # 返回查询未完成任务列表
            (0xE8, 0x03, 0x02, 0x05): self._parse_query_task_detail_data,           # 查询未完成任务详细信息
            (0xE8, 0x04, 0x02, 0x05): self._parse_return_task_detail_data,          # 返回查询未完成任务详细信息
            (0xE8, 0x00, 0x02, 0x06): self._parse_query_remain_task_count_data,     # 查询剩余可分配任务数
            (0xE8, 0x02, 0x02, 0x07): self._parse_add_multicast_task_data,          # 添加多播任务
            (0xE8, 0x02, 0x02, 0x08): self._parse_start_task_data,       # 启动任务
            (0xE8, 0x02, 0x02, 0x09): self._parse_pause_task_data,       # 暂停任务

            # AFN=03H 读参数
            (0xE8, 0x00, 0x03, 0x01): self._parse_query_vendor_info_data,           # 查询厂商代码和版本信息
            (0xE8, 0x00, 0x03, 0x02): self._parse_query_run_mode_data,              # 查询本地通信模块运行模式信息
            (0xE8, 0x00, 0x03, 0x03): self._parse_query_master_node_addr_data,      # 查询主节点地址
            (0xE8, 0x03, 0x03, 0x04): self._parse_query_comm_delay_data,            # 查询通信延时时长
            (0xE8, 0x04, 0x03, 0x04): self._parse_return_comm_delay_data,           # 返回查询通信延时时长
            (0xE8, 0x00, 0x03, 0x05): self._parse_query_slave_node_count_data,      # 查询从节点数量
            (0xE8, 0x03, 0x03, 0x06): self._parse_query_slave_node_info_data,       # 查询从节点信息
            (0xE8, 0x04, 0x03, 0x06): self._parse_return_slave_node_info_data,      # 返回查询从节点信息
            (0xE8, 0x00, 0x03, 0x07): self._parse_query_reg_progress_data,          # 查询从节点主动注册进度
            (0xE8, 0x03, 0x03, 0x08): self._parse_query_slave_parent_data,          # 查询从节点的父节点
            (0xE8, 0x04, 0x03, 0x08): self._parse_return_slave_parent_data,         # 返回查询从节点的父节点
            (0xE8, 0x00, 0x03, 0x09): self._parse_query_mapping_node_count_data,    # 查询映射表从节点数量
            (0xE8, 0x03, 0x03, 0x0A): self._parse_query_mapping_table_data,         # 查询从节点通信地址映射表
            (0xE8, 0x04, 0x03, 0x0A): self._parse_return_mapping_table_data,        # 返回查询从节点通信地址映射表
            (0xE8, 0x00, 0x03, 0x0B): self._parse_query_task_timeout_data,          # 查询任务建议超时时间
            (0xE8, 0x03, 0x03, 0x0C): self._parse_query_slave_phase_data,           # 查询从节点相位信息
            (0xE8, 0x03, 0x03, 0x0D): self._parse_batch_query_phase_data,           # 批量查询从节点相位信息
            (0xE8, 0x03, 0x03, 0x0E): self._parse_query_region_identify_data,       # 查询表档案的台区识别结果
            (0xE8, 0x03, 0x03, 0x0F): self._parse_query_extra_node_region_data,     # 查询多余节点的台区识别结果
            (0xE8, 0x03, 0x03, 0x15): self._parse_batch_query_module_feature_data,   # 批量查询模块特征信息（LCMI）
            (0xE8, 0x04, 0x03, 0x15): self._parse_batch_return_module_feature_data,  # 批量返回查询模块特征信息（LCMI）
            (0xE8, 0x03, 0x03, 0x16): self._parse_query_module_feature_data,         # 查询指定模块特征信息（LCMI）
            (0xE8, 0x04, 0x03, 0x16): self._parse_return_module_feature_data,        # 返回查询指定模块特征信息（LCMI）
            (0xE8, 0x03, 0x03, 0xA0): self._parse_query_pnp_switch_data,             # 查询即插即用功能开关（LCMI）
            (0xE8, 0x04, 0x03, 0xA0): self._parse_return_pnp_switch_data,            # 返回查询即插即用功能开关（LCMI）
            (0xE8, 0x03, 0x03, 0xA1): self._parse_query_blacklist_data,              # 查询黑名单节点信息（LCMI）
            (0xE8, 0x04, 0x03, 0xA1): self._parse_return_blacklist_data,             # 返回查询黑名单节点信息（LCMI）

            # AFN=04H 写参数
            (0xE8, 0x02, 0x04, 0x01): self._parse_set_master_node_addr_data,       # 设置主节点地址
            (0xE8, 0x02, 0x04, 0x02): self._parse_add_slave_node_data,              # 添加从节点
            (0xE8, 0x02, 0x04, 0x03): self._parse_delete_slave_node_data,           # 删除从节点
            (0xE8, 0x02, 0x04, 0x04): self._parse_set_event_report_data,            # 允许/禁止从节点上报
            (0xE8, 0x02, 0x04, 0x05): self._parse_activate_slave_reg_data,          # 激活从节点主动注册
            (0xE8, 0x02, 0x04, 0x06): self._parse_terminate_slave_reg_data,         # 终止从节点主动注册
            (0xE8, 0x02, 0x04, 0x07): self._parse_add_mapping_table_data,           # 添加从节点通信地址映射表
            (0xE8, 0x02, 0x04, 0xA0): self._parse_set_pnp_switch_data,              # 设置即插即用功能开关（LCMI）
            (0xE8, 0x02, 0x04, 0xA1): self._parse_add_blacklist_node_data,          # 添加黑名单节点（LCMI）
            (0xE8, 0x02, 0x04, 0xA2): self._parse_delete_blacklist_node_data,       # 删除黑名单节点（LCMI）
            (0xE8, 0x02, 0x04, 0xA3): self._parse_set_cco_time_data,                # 设置CCO时钟（LCMI）

            # AFN=05H 上报信息
            (0xE8, 0x05, 0x05, 0x01): self._parse_report_task_data,                 # 上报任务数据
            (0xE8, 0x05, 0x05, 0x02): self._parse_report_event_data,                # 上报从节点事件
            (0xE8, 0x05, 0x05, 0x03): self._parse_report_slave_node_info_data,      # 上报从节点信息
            (0xE8, 0x05, 0x05, 0x04): self._parse_report_reg_end_data,              # 上报从节点主动注册结束
            (0xE8, 0x05, 0x05, 0x05): self._parse_report_task_status_data,          # 上报任务状态
            (0xE8, 0x05, 0x05, 0x06): self._parse_report_meter_data,                 # 上报电能表数据
            (0xE8, 0x05, 0x05, 0x11): self._parse_report_combined_frame_task_data,   # 上报组合多帧任务数据（LCMI）
            (0xE8, 0x05, 0x05, 0x12): self._parse_report_slave_event_ext_data,       # 上报从节点事件扩展（LCMI）
            (0xE8, 0x05, 0x05, 0xA0): self._parse_report_unknown_node_data,          # 上报未识别节点信息（LCMI）

            # AFN=06H 请求信息
            (0xE8, 0x06, 0x06, 0x01): self._parse_request_time_data,                # 请求集中器时间

            # AFN=07H 传输文件
            (0xE8, 0x02, 0x07, 0x01): self._parse_start_file_transfer_data,         # 启动文件传输
            (0xE8, 0x02, 0x07, 0x02): self._parse_file_content_data,                # 传输文件内容
            (0xE8, 0x00, 0x07, 0x03): self._parse_query_file_info_data,             # 查询文件信息
            (0xE8, 0x00, 0x07, 0x04): self._parse_query_file_progress_data,         # 查询文件处理进度
            (0xE8, 0x03, 0x07, 0x05): self._parse_query_file_failed_nodes_data,     # 查询文件传输失败节点
            (0xE8, 0x04, 0x07, 0x05): self._parse_return_file_failed_nodes_data,    # 返回查询文件传输失败节点

            # 厂商扩展 - 节点运行时长
            (0xE8, 0x03, 0x03, 0x66): self._parse_query_node_runtime_data,          # 查询节点运行时长
            (0xE8, 0x04, 0x03, 0x66): self._parse_return_node_runtime_data,         # 返回查询节点运行时长

            # 厂商扩展 - 多网络信息
            (0xE8, 0x00, 0x03, 0x91): self._parse_query_multi_network_data,         # 查询多网络信息

            # 厂商扩展 - 白名单
            (0xE8, 0x00, 0x03, 0x93): self._parse_query_whitelist_data,             # 查询白名单生效信息

            # 深化应用 - 模块资产信息（1-1.md）
            (0xE8, 0x03, 0x03, 0x13): self._parse_query_asset_info_data,            # 查询模块资产信息
            (0xE8, 0x04, 0x03, 0x13): self._parse_return_asset_info_data,           # 返回查询模块资产信息
            (0xE8, 0x03, 0x03, 0x14): self._parse_batch_query_asset_info_data,      # 批量查询模块资产信息
            (0xE8, 0x04, 0x03, 0x14): self._parse_batch_return_asset_info_data,     # 批量返回查询模块资产信息

            # 厂商扩展 - 宽带应用省份
            (0xE8, 0x00, 0xF0, 0x32): self._parse_afn_f0_32_data,                   # 厂商详细版本信息(E8 00 F0 32)
            (0xE8, 0x00, 0xF0, 0xDF): self._parse_query_broadband_province_data,   # 查询宽带应用省份

            # 深化应用 - 台区识别（1-1.md）
            (0xE8, 0x03, 0x03, 0x10): self._parse_query_region_status_data,       # 查询台区识别状态
            (0xE8, 0x04, 0x03, 0x0E): self._parse_return_region_identify_data,     # 返回查询表档案的台区识别结果
            (0xE8, 0x04, 0x03, 0x0F): self._parse_return_extra_node_region_data,    # 返回查询多余节点的台区识别结果
            (0xE8, 0x04, 0x03, 0x10): self._parse_return_region_status_data,       # 返回查询台区识别状态
            (0xE8, 0x04, 0x03, 0x0C): self._parse_return_slave_phase_data,         # 返回查询从节点相位信息
            (0xE8, 0x04, 0x03, 0x0D): self._parse_return_batch_phase_data,         # 返回批量查询从节点相位信息

            # 深化应用 - 台区识别写参数（1-1.md）
            (0xE8, 0x02, 0x04, 0x80): self._parse_start_region_identify_data,     # 启动台区识别
            (0xE8, 0x02, 0x04, 0x81): self._parse_stop_region_identify_data,      # 停止台区识别

            # 深化应用 - 上报非本台区从节点信息（1-1.md）
            (0xE8, 0x05, 0x05, 0x80): self._parse_report_other_region_node_data,  # 上报非本台区从节点信息

            # 深化应用 - 交采数据（1-1.md）
            (0xE8, 0x03, 0x06, 0x02): self._parse_request_acquisition_data,       # 请求交采数据
            (0xE8, 0x04, 0x06, 0x02): self._parse_return_acquisition_data,        # 返回请求交采数据

            # 深化应用 - 批量查询厂商代码和版本信息（1-1.md）
            (0xE8, 0x03, 0x03, 0x12): self._parse_batch_query_vendor_info_data,   # 批量查询厂商代码和版本信息
            (0xE8, 0x04, 0x03, 0x12): self._parse_batch_return_vendor_info_data,  # 批量返回查询厂商代码和版本信息

            # ==================== PLUZ扩展 - 读参数（AFN=03H）新增 ====================
            (0xE8, 0x04, 0x03, 0x61): self._parse_return_slave_realtime_info_data,    # 返回查询从节点实时信息
            (0xE8, 0x03, 0x03, 0x61): self._parse_query_slave_realtime_info_data,     # 查询从节点实时信息（下行）
            (0xE8, 0x04, 0x03, 0x64): self._parse_return_device_online_status_data,   # 返回查询设备在线状态
            (0xE8, 0x03, 0x03, 0x64): self._parse_query_device_online_status_data,    # 查询设备在线状态（下行）
            (0xE8, 0x04, 0x03, 0x65): self._parse_return_network_topology_data,       # 返回查询网络拓扑信息
            (0xE8, 0x03, 0x03, 0x65): self._parse_query_network_topology_data,        # 查询网络拓扑信息（下行）
            (0xE8, 0x00, 0x03, 0x6A): self._parse_simple_bin2_data,                   # 查询最大网络规模
            (0xE8, 0x00, 0x03, 0x6B): self._parse_simple_bin1_data,                   # 查询最大网络级数
            (0xE8, 0x00, 0x03, 0x6C): self._parse_refuse_report_enable_data,          # 查询允许/禁止拒绝从节点信息上报
            (0xE8, 0x00, 0x03, 0x6D): self._parse_query_rf_params_data,               # 查询无线参数
            (0xE8, 0x04, 0x03, 0x6E): self._parse_return_slave_detail_info_data,       # 返回查询指定从节点信息
            (0xE8, 0x03, 0x03, 0x6E): self._parse_query_slave_detail_info_data,        # 查询指定从节点信息（下行）
            (0xE8, 0x00, 0x03, 0x6F): self._parse_return_master_node_runtime_info_data, # 返回查询主节点运行信息
            (0xE8, 0x04, 0x03, 0x70): self._parse_return_node_selfcheck_data,          # 返回查询节点自检结果
            (0xE8, 0x03, 0x03, 0x70): self._parse_query_node_selfcheck_data,            # 查询节点自检结果（下行）
            (0xE8, 0x00, 0x03, 0x72): self._parse_simple_bin2_data,                   # 查询踢出后不允许入网时间
            (0xE8, 0x04, 0x03, 0x74): self._parse_return_run_params_data,             # 返回查询运行参数信息
            (0xE8, 0x03, 0x03, 0x74): self._parse_query_run_params_data,               # 查询运行参数信息（下行）
            (0xE8, 0x00, 0x03, 0x90): self._parse_simple_bin1_data,                   # 查询宽带载波频段
            (0xE8, 0x04, 0x03, 0x96): self._parse_return_device_type_data,             # 返回查询设备类型
            (0xE8, 0x03, 0x03, 0x96): self._parse_query_device_type_data,              # 查询设备类型（下行）
            (0xE8, 0x00, 0x03, 0x97): self._parse_network_success_rate_data,         # 查询台区组网成功率
            (0xE8, 0x04, 0x03, 0x98): self._parse_return_node_channel_info_data,       # 返回查询节点信道信息
            (0xE8, 0x03, 0x03, 0x98): self._parse_query_node_channel_info_data,        # 查询节点信道信息（下行）
            (0xE8, 0x00, 0x03, 0x95): self._parse_simple_bin1_data,                   # 查询并发数

            # ==================== 无线维护接口（AFN=10H）====================
            (0xE8, 0x03, 0x10, 0x10): self._parse_query_neighbor_table_data,           # 查询从节点邻居表（下行）
            (0xE8, 0x04, 0x10, 0x10): self._parse_return_neighbor_table_data,           # 返回查询从节点邻居表（上行）
            (0xE8, 0x03, 0x10, 0x15): self._parse_request_switch_channel_data,        # 请求切换通信速率和信道
            (0xE8, 0x04, 0x10, 0x15): self._parse_response_switch_channel_data,        # 响应切换通信速率和信道

            # ==================== PLUZ扩展 - 写参数（AFN=04H）新增 ====================
            (0xE8, 0x02, 0x04, 0x6A): self._parse_simple_bin2_data,                   # 设置最大网络规模
            (0xE8, 0x02, 0x04, 0x6B): self._parse_simple_bin2_data,                   # 设置最大网络级数
            (0xE8, 0x02, 0x04, 0x6C): self._parse_refuse_report_enable_data,          # 允许/禁止拒绝从节点信息上报
            (0xE8, 0x02, 0x04, 0x6D): self._parse_set_rf_params_data,                  # 设置无线参数
            (0xE8, 0x02, 0x04, 0x72): self._parse_simple_bin2_data,                   # 配置踢出后不允许入网时间
            (0xE8, 0x02, 0x04, 0x74): self._parse_set_run_params_data,                 # 配置运行参数
            (0xE8, 0x02, 0x04, 0x90): self._parse_simple_bin1_data,                   # 设置宽带载波频段
            (0xE8, 0x02, 0x04, 0x93): self._parse_set_whitelist_data,                 # 允许/禁止白名单功能
            (0xE8, 0x02, 0x04, 0xF0): self._parse_reboot_node_data,                   # 重启节点

            # 厂家自定义 - 维护模块 (AFN=F0)
            (0xE8, 0x04, 0xF0, 0x01): self._parse_set_master_node_band_data,           # 设置主节点频段
        }
        return parsers.get(di_combination)

    # ==================== AFN=00H 确认/否认 ====================

    def _parse_confirm_data(self, data: bytes) -> Dict[str, Any]:
        """解析确认帧数据内容"""
        if len(data) < 2:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        wait_time = int.from_bytes(data[0:2], 'little')
        return {
            "等待时间": {
                "值": wait_time,
                "十进制": wait_time,
                "单位": "秒",
                "原始字节": data[0:2].hex().upper(),
                "说明": f"{wait_time} 秒"
            }
        }

    def _parse_deny_data(self, data: bytes) -> Dict[str, Any]:
        """解析否认帧数据内容"""
        if len(data) < 1:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        error_code = data[0]
        return {
            "错误状态字": {
                "原始值": f"0x{error_code:02X}",
                "说明": self.ERROR_STATUS.get(error_code, "未知错误")
            }
        }

    # ==================== AFN=01H 初始化模块 ====================

    def _parse_reset_hardware_data(self, data: bytes) -> Dict[str, Any]:
        """解析复位硬件数据内容"""
        return {"说明": "复位硬件命令，无数据内容"}

    def _parse_init_archive_data(self, data: bytes) -> Dict[str, Any]:
        """解析初始化档案数据内容"""
        return {"说明": "初始化档案命令，无数据内容"}

    def _parse_init_task_data(self, data: bytes) -> Dict[str, Any]:
        """解析初始化任务数据内容"""
        return {"说明": "初始化任务命令，无数据内容"}

    # ==================== AFN=02H 管理任务 ====================

    @staticmethod
    def _inner_645_rows(content: bytes) -> Optional[list]:
        """报文内容为一条完整 DL/T645-2007 帧时，返回可渲染的逐字段行列表。

        兼容转发标识=1 时的前 1 字节业务代码 00H（透传）与帧首 FE 前导；
        不是 645 帧（如 698.45 / 负荷曲线 / 截断帧）返回 None，不臆造解析。
        """
        if not content:
            return None
        candidates = [bytes(content)]
        if content[0] == 0x00 and len(content) > 1:
            candidates.append(bytes(content[1:]))
        frame = None
        for cand in candidates:
            pos = 0
            while pos < len(cand) and cand[pos] == 0xFE:
                pos += 1
            body = cand[pos:]
            if (len(body) >= 12 and body[0] == 0x68 and body[7] == 0x68):
                total = body[9] + 12
                if len(body) >= total and body[total - 1] == 0x16:
                    frame = body[:total]
                    break
        if frame is None:
            return None
        try:
            parsed = _inner_645_parser().parse(frame)
        except Exception:
            return None
        raw_fields = parsed.get('fields') or []
        if not raw_fields:
            return None
        di = str(parsed.get('di_code') or '')
        desc = str(parsed.get('di_desc') or '')
        ctrl = int(parsed.get('control') or 0)
        summary = ' '.join(p for p in (di, desc) if p) or f"{len(frame)}字节"
        rows = [{
            "条目名称": "内层645报文",
            "原始值": f"{len(frame)}字节",
            "解析值": summary,
            "说明": (f"DL/T645-2007 控制码 {ctrl:02X}H"
                     f"：{parsed.get('control_desc') or ''}；"
                     f"校验{'通过' if parsed.get('checksum_valid') else '不符'}"),
        }]
        for item in raw_fields:
            if not item:
                continue
            name = str(item[0])
            raw = str(item[1]) if len(item) > 1 else ""
            if len(item) >= 4:
                val, note = str(item[2]), str(item[3])
            elif len(item) == 3:
                val, note = "", str(item[2])
            else:
                val, note = "", ""
            rows.append({
                "条目名称": name.strip(),
                "原始值": raw,
                "解析值": val,
                "说明": note,
            })
        return rows

    def _parse_add_task_data(self, data: bytes) -> Dict[str, Any]:
        """解析添加任务数据内容（E8 02 02 01）

        南网格式：任务ID(2B) + 任务模式字(1B) + 超时时间(2B) + 报文长度(1B) + 报文内容(LB)
        PLUZ格式：任务ID(2B) + 任务模式字(1B) + 超时时间(2B) + 报文长度(2B) + 报文内容(LB)
        任务模式字: D7=任务响应标识, D6=转发标识(PLUZ扩展), D4=组合多帧标志(新文档), D2~D0=任务优先级
        （新文档定义任务优先级为D3~D0共4位，此处维持低3位提取以兼容存量帧）
        转发标识=1时，报文内容第一位为业务代码：00H=透传, 01H=精准对时, 02H=DLMS报文
        """
        if len(data) < 6:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}

        task_id = int.from_bytes(data[0:2], 'little')
        mode = data[2]
        timeout = int.from_bytes(data[3:5], 'little')

        resp_flag = (mode >> 7) & 0x01
        fwd_flag = (mode >> 6) & 0x01
        multi_frame_flag = (mode >> 4) & 0x01
        priority = mode & 0x07

        # 自动检测报文长度字段：南网1字节 vs PLUZ 2字节
        # 优先尝试PLUZ 2字节格式（如果数据足够且长度吻合）
        use_2byte_len = False
        if len(data) >= 7:
            msg_len_2b = int.from_bytes(data[5:7], 'little')
            if msg_len_2b + 7 == len(data):
                # PLUZ 2字节长度格式吻合
                use_2byte_len = True
            elif data[5] + 6 != len(data):
                # 1字节格式也不吻合，回退到2字节格式尝试
                use_2byte_len = True

        if use_2byte_len:
            msg_len = int.from_bytes(data[5:7], 'little')
            content_start = 7
        else:
            msg_len = data[5]
            content_start = 6

        mode_desc = {
            "原始值": f"0x{mode:02X}",
            "任务响应标识": "需要数据返回" if resp_flag == 1 else "不需要数据返回",
            "组合多帧标志": "组合多帧任务数据" if multi_frame_flag == 1 else "普通任务数据",
            "任务优先级": f"{priority}（{'最高' if priority == 0 else '最低' if priority == 3 else str(priority)}）",
            "说明": "优先级按现有低3位(D2~D0)显示，新文档定义为D3~D0共4位"
        }
        if fwd_flag:
            mode_desc["转发标识"] = "需要转发给通信模块（PLUZ扩展）"

        result = {
            "任务ID": {"原始值": data[0:2].hex().upper(), "十进制": task_id},
            "任务模式字": mode_desc,
            "超时时间": {"原始值": data[3:5].hex().upper(), "十进制": timeout, "单位": "秒"},
            "报文长度": {"原始值": data[5:content_start].hex().upper(), "十进制": msg_len}
        }

        content_data = data[content_start:]
        if len(data) >= content_start + msg_len:
            content_data = data[content_start:content_start + msg_len]
        elif len(data) > content_start:
            content_data = data[content_start:]

        if fwd_flag and len(content_data) > 0:
            biz_code = content_data[0]
            if biz_code == 0x02:
                biz_desc = "负荷曲线采集与存储"
            else:
                biz_desc = {0x00: "透传报文", 0x01: "精准对时"}.get(biz_code, "保留")
            result["业务代码"] = {
                "原始值": f"0x{biz_code:02X}",
                "说明": biz_desc
            }
            result["报文内容"] = content_data.hex().upper()
            if len(content_data) > 1:
                result["报文有效内容"] = content_data[1:].hex().upper()
            # 业务代码=0x02 时深度解析负荷曲线数据
            if biz_code == 0x02:
                curve_result = self._parse_load_curve_data(content_data)
                result["报文内容解析"] = curve_result
        else:
            result["报文内容"] = content_data.hex().upper()

        inner_rows = self._inner_645_rows(content_data)
        if inner_rows:
            result["内层645解析"] = inner_rows
        return result

    def _parse_delete_task_data(self, data: bytes) -> Dict[str, Any]:
        """解析删除任务数据内容"""
        if len(data) < 2:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        task_id = int.from_bytes(data[0:2], 'little')  # 任务 ID: 2 字节 (小端序)
        return {
            "任务ID": {
                "原始值": data[0:2].hex().upper(),
                "十进制": task_id
            }
        }

    def _parse_query_incomplete_task_count_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询/返回未完成任务数（E8 00 02 03）
        下行查询：无数据；上行应答：2字节 BIN 小端
        """
        if len(data) < 2:
            return {"说明": "查询命令，无数据内容"}
        count = int.from_bytes(data[0:2], 'little')
        return {
            "未完成任务数": {"原始值": data[0:2].hex().upper(), "十进制": count}
        }

    def _parse_query_incomplete_task_list_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询未完成任务列表数据内容"""
        if len(data) < 3:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        return {
            "起始序号": {"原始值": data[0:2].hex().upper(), "十进制": int.from_bytes(data[0:2], 'little')},
            "查询数量": {"原始值": f"0x{data[2]:02X}", "十进制": data[2]}
        }

    def _parse_return_incomplete_task_list_data(self, data: bytes) -> Dict[str, Any]:
        """解析返回查询未完成任务列表数据内容（E8 04 02 04）

        新文档格式：本次上报的任务数量n(2B BIN 小端) + 任务ID(2B×n)
        PLUZ格式：总任务数(2B) + 返回任务数(1B) + 任务ID(2B×n)
        双格式自动检测：前2B小端值n满足 2+2*n==len(data) 时按新文档格式，否则回退PLUZ格式
        """
        if len(data) >= 2:
            new_count = int.from_bytes(data[0:2], 'little')
            if 2 + 2 * new_count == len(data):
                result = {
                    "本次上报的任务数量": {"原始值": data[0:2].hex().upper(), "十进制": new_count},
                    "任务列表": []
                }
                pos = 2
                for i in range(new_count):
                    task_id = int.from_bytes(data[pos:pos+2], 'little')
                    result["任务列表"].append({
                        "序号": i + 1,
                        "任务ID": {"原始值": data[pos:pos+2].hex().upper(), "十进制": task_id}
                    })
                    pos += 2
                return result

        if len(data) < 4:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        total_count = int.from_bytes(data[0:2], 'little')
        return_count = data[2]
        result = {
            "总任务数": {"原始值": data[0:2].hex().upper(), "十进制": total_count},
            "返回任务数": {"原始值": f"0x{data[2]:02X}", "十进制": return_count},
            "任务列表": []
        }
        pos = 3
        for i in range(return_count):
            if pos + 2 > len(data):
                break
            task_id = int.from_bytes(data[pos:pos+2], 'little')
            result["任务列表"].append({
                "序号": i + 1,
                "任务ID": {"原始值": data[pos:pos+2].hex().upper(), "十进制": task_id}
            })
            pos += 2
        return result

    def _parse_query_task_detail_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询未完成任务详细信息数据内容"""
        if len(data) < 2:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        task_id = int.from_bytes(data[0:2], 'little')  # 任务 ID: 2 字节 (小端序)
        return {
            "任务ID": {"原始值": data[0:2].hex().upper(), "十进制": task_id}
        }

    def _parse_return_task_detail_data(self, data: bytes) -> Dict[str, Any]:
        """解析返回查询未完成任务详细信息（E8 04 02 05）

        格式：任务ID(2B) + 任务模式字(1B) + 任务目的地址个数(2B)
              + 任务目的地址(6B×n) + 报文长度(1B) + 报文内容(LB)
        """
        if len(data) < 5:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}

        task_id = int.from_bytes(data[0:2], 'little')
        mode = data[2]
        addr_count = int.from_bytes(data[3:5], 'little')

        resp_flag = (mode >> 7) & 0x01
        priority = mode & 0x07

        result = {
            "任务ID": {"原始值": data[0:2].hex().upper(), "十进制": task_id},
            "任务模式字": {
                "原始值": f"0x{mode:02X}",
                "任务响应标识": "需要数据返回" if resp_flag == 1 else "不需要数据返回",
                "任务优先级": str(priority)
            },
            "任务目的地址个数": {"原始值": data[3:5].hex().upper(), "十进制": addr_count}
        }

        pos = 5
        addrs = []
        for i in range(addr_count):
            if pos + 6 > len(data):
                break
            addrs.append({"序号": i + 1, "任务目的地址": {"原始值": data[pos:pos+6].hex().upper(), "解析值": data[pos:pos+6][::-1].hex().upper()}})
            pos += 6
        result["任务目的地址列表"] = addrs

        if pos < len(data):
            msg_len = data[pos]
            result["报文长度"] = {"原始值": f"0x{msg_len:02X}", "十进制": msg_len}
            pos += 1
            if pos < len(data):
                end = min(pos + msg_len, len(data))
                result["报文内容"] = data[pos:end].hex().upper()

        return result

    def _parse_query_remain_task_count_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询/返回剩余可分配任务数（E8 00 02 06）
        下行查询：无数据；上行应答：2字节 BIN 小端
        """
        if len(data) < 2:
            return {"说明": "查询命令，无数据内容"}
        count = int.from_bytes(data[0:2], 'little')
        return {
            "剩余可分配任务数": {"原始值": data[0:2].hex().upper(), "十进制": count}
        }

    def _parse_add_multicast_task_data(self, data: bytes) -> Dict[str, Any]:
        """解析添加多播任务数据内容（E8 02 02 07）

        格式：任务ID(2B) + 任务模式字(1B) + 从节点数量(2B)
              + 从节点地址(6B×n) + 超时时间(2B) + 报文长度 + 报文内容(LB)
        任务模式字：D7=任务响应标识, D4=组合多帧标志, D2~D0=任务优先级
        报文长度：组合多帧标志=0时为1字节，=1时为2字节（新文档定义）
        注：从节点数量=0xFFFF表示向所有从模块传输，此时无从节点地址域
        """
        if len(data) < 5:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}

        task_id = int.from_bytes(data[0:2], 'little')
        mode = data[2]
        node_count = int.from_bytes(data[3:5], 'little')

        resp_flag = (mode >> 7) & 0x01
        multi_frame_flag = (mode >> 4) & 0x01
        priority = mode & 0x07

        result = {
            "任务ID": {"原始值": data[0:2].hex().upper(), "十进制": task_id},
            "任务模式字": {
                "原始值": f"0x{mode:02X}",
                "任务响应标识": "需要数据返回" if resp_flag == 1 else "不需要数据返回",
                "组合多帧标志": "组合多帧任务数据" if multi_frame_flag == 1 else "普通任务数据",
                "任务优先级": str(priority)
            },
            "从节点数量": {
                "原始值": data[3:5].hex().upper(),
                "十进制": node_count,
                "说明": "向所有从模块传输" if node_count == 0xFFFF else ""
            }
        }

        pos = 5
        if node_count != 0xFFFF:
            nodes = []
            for i in range(node_count):
                if pos + 6 > len(data):
                    break
                nodes.append({"序号": i + 1, "从节点地址": {"原始值": data[pos:pos+6].hex().upper(), "解析值": data[pos:pos+6][::-1].hex().upper()}})
                pos += 6
            result["从节点列表"] = nodes

        # 超时时间
        if pos + 2 <= len(data):
            timeout = int.from_bytes(data[pos:pos+2], 'little')
            result["超时时间"] = {"原始值": data[pos:pos+2].hex().upper(), "十进制": timeout, "单位": "秒"}
            pos += 2

        # 报文长度 + 报文内容（组合多帧标志D4=1时报文长度为2字节，否则1字节）
        if pos < len(data):
            if multi_frame_flag and pos + 2 <= len(data):
                msg_len = int.from_bytes(data[pos:pos+2], 'little')
                result["报文长度"] = {"原始值": data[pos:pos+2].hex().upper(), "十进制": msg_len}
                pos += 2
            else:
                msg_len = data[pos]
                result["报文长度"] = {"原始值": f"0x{msg_len:02X}", "十进制": msg_len}
                pos += 1
            if pos < len(data):
                end = min(pos + msg_len, len(data))
                content = data[pos:end]
                result["报文内容"] = content.hex().upper()
                inner_rows = self._inner_645_rows(content)
                if inner_rows:
                    result["内层645解析"] = inner_rows

        return result

    def _parse_start_task_data(self, data: bytes) -> Dict[str, Any]:
        """解析启动任务数据内容（E8 02 02 08）

        新文档定义无数据标识内容；PLUZ扩展帧携带任务ID(2B 小端)，兼容解析
        """
        if len(data) == 0:
            return {"说明": "启动任务命令，无数据内容"}
        if len(data) < 2:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足，无法解析任务ID"}
        task_id = int.from_bytes(data[0:2], 'little')  # 任务 ID: 2 字节 (小端序)
        return {
            "任务ID": {"原始值": data[0:2].hex().upper(), "十进制": task_id}
        }

    def _parse_pause_task_data(self, data: bytes) -> Dict[str, Any]:
        """解析暂停任务数据内容（E8 02 02 09）

        新文档定义无数据标识内容；PLUZ扩展帧携带任务ID(2B 小端)，兼容解析
        """
        if len(data) == 0:
            return {"说明": "暂停任务命令，无数据内容"}
        if len(data) < 2:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足，无法解析任务ID"}
        task_id = int.from_bytes(data[0:2], 'little')  # 任务 ID: 2 字节 (小端序)
        return {
            "任务ID": {"原始值": data[0:2].hex().upper(), "十进制": task_id}
        }

    def _get_task_type_desc(self, task_type: int) -> str:
        """获取任务类型说明"""
        task_types = {
            0x01: "抄读电表数据",
            0x02: "抄读集中器数据",
            0x03: "控制命令",
            0x04: "参数设置",
            0x05: "其他任务"
        }
        return task_types.get(task_type, f"未知类型({task_type:02X})")

    def _get_task_cycle_desc(self, cycle: int) -> str:
        """获取任务周期说明"""
        cycles = {
            0x00: "单次执行",
            0x01: "每分钟执行",
            0x02: "每小时执行",
            0x03: "每天执行",
            0x04: "每周执行",
            0x05: "每月执行"
        }
        return cycles.get(cycle, f"未知周期({cycle:02X})")

    # ==================== AFN=03H 读参数 ====================

    def _parse_query_vendor_info_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询/返回厂商代码和版本信息（E8 00 03 01）
        下行查询：无数据；上行应答：厂商代码(2B ASCII) + 芯片代码(2B ASCII) + 版本时间(3B YYMMDD) + 版本(2B BCD)
        """
        if len(data) < 9:
            return {"说明": "查询命令，无数据内容"}
        result = {"原始值": data.hex().upper()}
        try:
            # 多字节字段按小端序解析：低字节在前，解析时反转
            result["厂商代码"] = {
                "原始值": data[0:2].hex().upper(),
                "解析值": data[0:2][::-1].decode('ascii')
            }
            result["芯片代码"] = {
                "原始值": data[2:4].hex().upper(),
                "解析值": data[2:4][::-1].decode('ascii')
            }
            # 版本时间 3B BCD, 小端序(低字节在前), 格式为 YYMMDD
            vdate = data[4:7][::-1]
            result["版本时间"] = {
                "原始值": data[4:7].hex().upper(),
                "解析值": f"20{self._bcd_to_str(vdate[0])}-{self._bcd_to_str(vdate[1])}-{self._bcd_to_str(vdate[2])}"
            }
            # 版本号 2B BCD, 小端序
            ver = data[7:9][::-1]
            result["版本号"] = {
                "原始值": data[7:9].hex().upper(),
                "解析值": self._bcd_to_str(ver[0]) + self._bcd_to_str(ver[1])
            }
        except Exception:
            pass
        return result

    def _parse_query_run_mode_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询本地通信模块运行模式信息数据内容 (上行响应)
        
        根据 MD 文档，上行数据内容格式：
        - 本地通信模式字: 1字节 (BS)
        - 最大支持的协议报文长度: 2字节 (BIN, 小端序)
        - 文件传输支持的最大单包长度: 2字节 (BIN, 小端序)
        - 升级操作等待时间: 1字节 (BIN)
        - 主节点地址: 6字节 (BIN)
        - 支持的最大从节点数量: 2字节 (BIN, 小端序)
        - 当前从节点数量: 2字节 (BIN, 小端序)
        - 支持单次读写从节点信息的最大数量: 2字节 (BIN, 小端序)
        - 通信模块接口协议发布日期: 3字节 (YYMMDD)
        - 厂商代码和版本信息: 9字节
        """
        if len(data) == 0:
            return {"说明": "查询命令，无数据内容"}
            
        if len(data) < 30:
            return {"原始数据": data.hex().upper(), "说明": f"数据长度不足，期望30字节，实际{len(data)}字节"}
        
        pos = 0
        
        # 本地通信模式字
        mode_byte = data[pos]
        comm_way = (mode_byte >> 1) & 0x07
        ways = {1: "窄带电力线载波", 2: "宽带电力线载波", 3: "微功率无线", 
                4: "窄带+微功率无线", 5: "宽带+微功率无线"}
        result = {
            "本地通信模式字": {
                "原始值": f"0x{mode_byte:02X}",
                "通信方式": ways.get(comm_way, f"未知({comm_way})")
            }
        }
        pos += 1
        
        # 最大支持的协议报文长度
        max_len = int.from_bytes(data[pos:pos+2], 'little')
        result["最大支持的协议报文长度"] = {
            "原始值": data[pos:pos+2].hex().upper(),
            "十进制": max_len,
            "单位": "字节"
        }
        pos += 2
        
        # 文件传输支持的最大单包长度
        file_max_len = int.from_bytes(data[pos:pos+2], 'little')
        result["文件传输支持的最大单包长度"] = {
            "原始值": data[pos:pos+2].hex().upper(),
            "十进制": file_max_len,
            "单位": "字节"
        }
        pos += 2
        
        # 升级操作等待时间
        wait_time = data[pos]
        result["升级操作等待时间"] = {
            "原始值": f"0x{wait_time:02X}",
            "十进制": wait_time,
            "单位": "秒"
        }
        pos += 1
        
        # 主节点地址
        master_addr = data[pos:pos+6]
        result["主节点地址"] = {
            "原始值": master_addr.hex().upper(),
            "解析值": master_addr[::-1].hex().upper()
        }
        pos += 6
        
        # 支持的最大从节点数量
        max_nodes = int.from_bytes(data[pos:pos+2], 'little')
        result["支持的最大从节点数量"] = {
            "原始值": data[pos:pos+2].hex().upper(),
            "十进制": max_nodes
        }
        pos += 2
        
        # 当前从节点数量
        curr_nodes = int.from_bytes(data[pos:pos+2], 'little')
        result["当前从节点数量"] = {
            "原始值": data[pos:pos+2].hex().upper(),
            "十进制": curr_nodes
        }
        pos += 2
        
        # 支持单次读写从节点信息的最大数量
        max_read_nodes = int.from_bytes(data[pos:pos+2], 'little')
        result["支持单次读写从节点信息的最大数量"] = {
            "原始值": data[pos:pos+2].hex().upper(),
            "十进制": max_read_nodes
        }
        pos += 2
        
        # 通信模块接口协议发布日期 (3B BCD, 小端序, YYMMDD)
        date_bytes = data[pos:pos+3][::-1]
        result["通信模块接口协议发布日期"] = {
            "原始值": data[pos:pos+3].hex().upper(),
            "解析值": f"20{self._bcd_to_str(date_bytes[0])}-{self._bcd_to_str(date_bytes[1])}-{self._bcd_to_str(date_bytes[2])}"
        }
        pos += 3
        
        # 厂商代码和版本信息 (9字节)
        vendor_info = data[pos:pos+9]
        vendor_result = {"原始值": vendor_info.hex().upper()}
        if len(vendor_info) >= 9:
            try:
                # ASCII字段按小端序解析：低字节在前，解析时反转；BCD日期字段按自然序YYMMDD解析
                vendor_code = vendor_info[0:2][::-1].decode('ascii')
                chip_code = vendor_info[2:4][::-1].decode('ascii')
                vendor_result["厂商代码"] = {
                    "原始值": vendor_info[0:2].hex().upper(),
                    "解析值": vendor_code
                }
                vendor_result["芯片代码"] = {
                    "原始值": vendor_info[2:4].hex().upper(),
                    "解析值": chip_code
                }
                vdate = vendor_info[4:7][::-1]
                vendor_result["版本日期"] = {
                    "原始值": vendor_info[4:7].hex().upper(),
                    "解析值": f"20{self._bcd_to_str(vdate[0])}-{self._bcd_to_str(vdate[1])}-{self._bcd_to_str(vdate[2])}"
                }
                ver = vendor_info[7:9][::-1]
                vendor_result["版本号"] = {
                    "原始值": vendor_info[7:9].hex().upper(),
                    "解析值": self._bcd_to_str(ver[0]) + self._bcd_to_str(ver[1])
                }
            except:
                pass
        result["厂商代码和版本信息"] = vendor_result
        
        return result

    def _parse_query_master_node_addr_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询/返回主节点地址（E8 00 03 03）
        下行查询：无数据；上行应答：6字节 BIN
        """
        if len(data) < 6:
            return {"说明": "查询命令，无数据内容"}
        addr = data[0:6]
        return {
            "主节点地址": {"原始值": addr.hex().upper(), "解析值": addr[::-1].hex().upper()}
        }

    def _parse_query_comm_delay_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询通信延时时长下层数据内容（E8 03 03 04）

        南网格式：目的地址(6B)
        PLUZ格式：目的地址(6B) + 报文长度(2B BIN 小端)
        """
        if len(data) < 6:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        result = {
            "目的地址": {"原始值": data[0:6].hex().upper(), "解析值": data[0:6][::-1].hex().upper()}
        }
        # PLUZ扩展：包含报文长度字段（2字节）
        if len(data) >= 8:
            msg_len = int.from_bytes(data[6:8], 'little')
            result["报文长度"] = {"原始值": data[6:8].hex().upper(), "十进制": msg_len}
        return result

    def _parse_return_comm_delay_data(self, data: bytes) -> Dict[str, Any]:
        """解析返回查询通信延时时长数据内容（E8 04 03 04）

        南网格式：目的地址(6B) + 延时时长(2B)
        PLUZ格式：目的地址(6B) + 延时时长(2B) + 报文长度(2B)
        """
        if len(data) < 8:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        result = {
            "目的地址": {"原始值": data[0:6].hex().upper(), "解析值": data[0:6][::-1].hex().upper()},
            "通信延时时长": {
                "原始值": data[6:8].hex().upper(),
                "十进制": int.from_bytes(data[6:8], 'little'),
                "单位": "毫秒"
            }
        }
        # PLUZ扩展：包含报文长度字段
        if len(data) >= 10:
            msg_len = int.from_bytes(data[8:10], 'little')
            result["报文长度"] = {"原始值": data[8:10].hex().upper(), "十进制": msg_len}
        return result

    def _parse_query_slave_node_count_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询/返回从节点数量数据内容（E8 00 03 05）

        下行（查询）：无数据内容
        上行（应答）：2字节 BIN 小端，从节点总数量
        """
        if len(data) < 2:
            return {"说明": "查询命令，无数据内容"}
        count = int.from_bytes(data[0:2], 'little')
        return {
            "从节点总数量": {"原始值": data[0:2].hex().upper(), "十进制": count}
        }

    def _parse_query_slave_node_info_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询从节点信息数据内容（E8 03 03 06）- 下行
        格式：从节点起始序号(2B BIN 小端) + 从节点数量(1B BIN)
        """
        if len(data) < 3:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        return {
            "从节点起始序号": {"原始值": data[0:2].hex().upper(), "十进制": int.from_bytes(data[0:2], 'little')},
            "从节点数量": {"原始值": f"0x{data[2]:02X}", "十进制": data[2]}
        }

    def _parse_return_slave_node_info_data(self, data: bytes) -> Dict[str, Any]:
        """解析返回查询从节点信息数据内容（E8 04 03 06）
        格式：从节点总数量(2B BIN) + 本次应答数量n(1B BIN) + [从节点地址(6B)]×n
        """
        if len(data) < 3:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        total = int.from_bytes(data[0:2], 'little')
        count = data[2]
        result = {
            "从节点总数量": {"原始值": data[0:2].hex().upper(), "十进制": total},
            "本次应答的从节点数量": {"原始值": f"0x{count:02X}", "十进制": count},
            "从节点列表": []
        }
        pos = 3
        for i in range(count):
            if pos + 6 > len(data):
                result["从节点列表"].append({"序号": i + 1, "说明": "数据长度不足"})
                break
            addr_raw = data[pos:pos+6].hex().upper()
            addr_parsed = data[pos:pos+6][::-1].hex().upper()
            result["从节点列表"].append({
                "序号": i + 1,
                "从节点地址": {"原始值": addr_raw, "解析值": addr_parsed}
            })
            pos += 6
        return result

    def _parse_query_reg_progress_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询/返回从节点主动注册进度（E8 00 03 07）
        下行查询：无数据；上行应答：1字节 注册工作标示
        """
        if len(data) < 1:
            return {"说明": "查询命令，无数据内容"}
        flag = data[0]
        desc = "正在主动注册" if flag == 1 else "停止主动注册"
        return {
            "从节点主动注册工作标示": {"原始值": f"0x{flag:02X}", "十进制": flag, "说明": desc}
        }

    def _parse_query_slave_parent_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询从节点的父节点数据内容（E8 03 03 08）- 下行
        格式：从节点地址(6B BIN)
        """
        if len(data) < 6:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        return {
            "从节点地址": {"原始值": data[0:6].hex().upper(), "解析值": data[0:6][::-1].hex().upper()}
        }

    def _parse_return_slave_parent_data(self, data: bytes) -> Dict[str, Any]:
        """解析返回查询从节点的父节点数据内容（E8 04 03 08）- 上行
        格式：从节点地址(6B) + 父节点地址(6B) + 链路质量(1B)
        """
        if len(data) < 13:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        result = {
            "从节点地址": {"原始值": data[0:6].hex().upper(), "解析值": data[0:6][::-1].hex().upper()},
            "父节点地址": {"原始值": data[6:12].hex().upper(), "解析值": data[6:12][::-1].hex().upper()},
            "链路质量": {"原始值": f"0x{data[12]:02X}", "十进制": data[12], "说明": "范围0~31，31最佳，0最差"}
        }
        return result

    def _parse_query_mapping_node_count_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询/返回映射表从节点数量（E8 00 03 09）
        下行查询：无数据；上行应答：2字节 BIN 小端
        """
        if len(data) < 2:
            return {"说明": "查询命令，无数据内容"}
        count = int.from_bytes(data[0:2], 'little')
        return {
            "映射表从节点数量": {"原始值": data[0:2].hex().upper(), "十进制": count}
        }

    def _parse_query_mapping_table_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询从节点通信地址映射表数据内容"""
        if len(data) < 3:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        return {
            "起始序号": {"原始值": data[0:2].hex().upper(), "十进制": int.from_bytes(data[0:2], 'little')},
            "查询数量": {"原始值": f"0x{data[2]:02X}", "十进制": data[2]}
        }

    def _parse_return_mapping_table_data(self, data: bytes) -> Dict[str, Any]:
        """解析返回查询从节点通信地址映射表数据内容"""
        if len(data) < 4:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        total_count = int.from_bytes(data[0:2], 'little')
        return_count = data[2]
        result = {
            "总记录数": {"原始值": data[0:2].hex().upper(), "十进制": total_count},
            "返回记录数": {"原始值": f"0x{data[2]:02X}", "十进制": return_count},
            "映射表": []
        }
        pos = 3
        for i in range(return_count):
            if pos + 12 > len(data):
                break
            result["映射表"].append({
                "序号": i + 1,
                "从节点地址": {"原始值": data[pos:pos+6].hex().upper(), "解析值": data[pos:pos+6][::-1].hex().upper()},
                "通信地址": {"原始值": data[pos+6:pos+12].hex().upper(), "解析值": data[pos+6:pos+12][::-1].hex().upper()}
            })
            pos += 12
        return result

    def _parse_query_task_timeout_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询/返回任务建议超时时间（E8 00 03 0B）
        下行查询：无数据；上行应答：4×2字节 BIN 小端（优先级0~3的超时时间）
        """
        if len(data) < 8:
            return {"说明": "查询命令，无数据内容"}
        result = {}
        for i in range(4):
            offset = i * 2
            timeout = int.from_bytes(data[offset:offset+2], 'little')
            result[f"优先级{i}的任务建议超时时间"] = {
                "原始值": data[offset:offset+2].hex().upper(),
                "十进制": timeout,
                "单位": "秒"
            }
        return result

    def _parse_query_slave_phase_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询从节点相位信息数据内容（E8 03 03 0C）

        格式：本次查询从节点数量n(1B) + 从节点地址1(6B) + ... + 从节点地址n(6B)
        """
        if len(data) < 1:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        node_count = data[0]
        result = {
            "本次查询从节点数量": {"原始值": f"0x{node_count:02X}", "十进制": node_count}
        }
        pos = 1
        nodes = []
        for i in range(node_count):
            if pos + 6 > len(data):
                break
            nodes.append({
                "序号": i + 1,
                "从节点地址": {"原始值": data[pos:pos+6].hex().upper(), "解析值": data[pos:pos+6][::-1].hex().upper()}
            })
            pos += 6
        result["从节点列表"] = nodes
        return result

    def _parse_batch_query_phase_data(self, data: bytes) -> Dict[str, Any]:
        """解析批量查询从节点相位信息数据内容"""
        if len(data) < 3:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        return {
            "起始序号": {"原始值": data[0:2].hex().upper(), "十进制": int.from_bytes(data[0:2], 'little')},
            "查询数量": {"原始值": f"0x{data[2]:02X}", "十进制": data[2]}
        }

    def _parse_query_region_identify_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询表档案的台区识别结果数据内容"""
        if len(data) < 3:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        return {
            "起始序号": {"原始值": data[0:2].hex().upper(), "十进制": int.from_bytes(data[0:2], 'little')},
            "查询数量": {"原始值": f"0x{data[2]:02X}", "十进制": data[2]}
        }

    def _parse_query_extra_node_region_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询多余节点的台区识别结果数据内容"""
        if len(data) < 3:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        return {
            "起始序号": {"原始值": data[0:2].hex().upper(), "十进制": int.from_bytes(data[0:2], 'little')},
            "查询数量": {"原始值": f"0x{data[2]:02X}", "十进制": data[2]}
        }

    def _parse_return_region_identify_data(self, data: bytes) -> Dict[str, Any]:
        """解析返回查询表档案的台区识别结果数据内容（E8 04 03 0E）"""
        if len(data) < 3:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        total_count = int.from_bytes(data[0:2], 'little')
        resp_count = data[2]
        result = {
            "台区识别结果从节点总数量": {"原始值": data[0:2].hex().upper(), "十进制": total_count},
            "本次应答的节点总数量": {"原始值": f"0x{resp_count:02X}", "十进制": resp_count}
        }
        pos = 3
        identify_map = {0: "该节点属于本台区", 1: "该节点不属于本台区", 2: "该节点无法通信", 3: "未知", 4: "不支持台区识别功能"}
        nodes = []
        for i in range(resp_count):
            if pos + 7 > len(data):
                break
            addr = data[pos:pos+6][::-1].hex().upper()
            identify = data[pos+6]
            nodes.append({
                "序号": i + 1,
                "从节点地址": {"原始值": data[pos:pos+6].hex().upper(), "解析值": addr},
                "台区识别结果": {"原始值": f"0x{identify:02X}", "解析值": identify, "说明": identify_map.get(identify, f"保留({identify})")}
            })
            pos += 7
        result["从节点列表"] = nodes
        return result

    def _parse_return_extra_node_region_data(self, data: bytes) -> Dict[str, Any]:
        """解析返回查询多余节点的台区识别结果数据内容（E8 04 03 0F）"""
        if len(data) < 3:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        total_count = int.from_bytes(data[0:2], 'little')
        resp_count = data[2]
        result = {
            "台区识别结果从节点总数量": {"原始值": data[0:2].hex().upper(), "十进制": total_count},
            "本次应答的节点总数量": {"原始值": f"0x{resp_count:02X}", "十进制": resp_count}
        }
        pos = 3
        nodes = []
        for i in range(resp_count):
            if pos + 14 > len(data):
                break
            addr = data[pos:pos+6][::-1].hex().upper()
            prev_master = data[pos+6:pos+12][::-1].hex().upper()
            nodes.append({
                "序号": i + 1,
                "从节点地址": {"原始值": data[pos:pos+6].hex().upper(), "解析值": addr},
                "节点属性": {
                    "原始值": data[pos+6:pos+14].hex().upper(),
                    "上一所属台区主节点地址": prev_master,
                    "保留": data[pos+12:pos+14].hex().upper()
                }
            })
            pos += 14
        result["从节点列表"] = nodes
        return result

    def _get_slave_node_type_desc(self, node_type: int) -> str:
        """获取从节点类型说明"""
        types = {
            0x01: "电能表",
            0x02: "采集器",
            0x03: "集中器",
            0x04: "中继器",
            0xFF: "未知类型"
        }
        return types.get(node_type, f"未知类型({node_type:02X})")

    def _get_slave_node_status_desc(self, status: int) -> str:
        """获取从节点状态说明"""
        statuses = {
            0x00: "离线",
            0x01: "在线",
            0x02: "通信异常",
            0x03: "未注册"
        }
        return statuses.get(status, f"未知状态({status:02X})")

    # ==================== AFN=04H 写参数 ====================

    def _parse_set_master_node_addr_data(self, data: bytes) -> Dict[str, Any]:
        """解析设置主节点地址数据内容（E8 02 04 01）"""
        if len(data) < 6:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        addr = data[0:6]
        return {
            "主节点地址": {"原始值": addr.hex().upper(), "解析值": addr[::-1].hex().upper()}
        }

    def _parse_add_slave_node_data(self, data: bytes) -> Dict[str, Any]:
        """解析添加从节点数据内容（E8 02 04 02）"""
        if len(data) < 1:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        node_count = data[0]
        result = {
            "从节点数量": {"原始值": f"0x{node_count:02X}", "十进制": node_count}
        }
        pos = 1
        nodes = []
        for i in range(node_count):
            if pos + 6 > len(data):
                break
            nodes.append({
                "序号": i + 1,
                "从节点地址": {"原始值": data[pos:pos+6].hex().upper(), "解析值": data[pos:pos+6][::-1].hex().upper()}
            })
            pos += 6
        result["从节点列表"] = nodes
        return result

    def _parse_delete_slave_node_data(self, data: bytes) -> Dict[str, Any]:
        """解析删除从节点数据内容（E8 02 04 03）"""
        if len(data) < 1:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        node_count = data[0]
        result = {
            "从节点数量": {"原始值": f"0x{node_count:02X}", "十进制": node_count}
        }
        pos = 1
        nodes = []
        for i in range(node_count):
            if pos + 6 > len(data):
                break
            nodes.append({
                "序号": i + 1,
                "从节点地址": {"原始值": data[pos:pos+6].hex().upper(), "解析值": data[pos:pos+6][::-1].hex().upper()}
            })
            pos += 6
        result["从节点列表"] = nodes
        return result

    def _parse_set_event_report_data(self, data: bytes) -> Dict[str, Any]:
        """解析允许/禁止从节点上报数据内容（E8 02 04 04）"""
        if len(data) < 1:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        return {
            "事件上报状态标志": {"原始值": f"0x{data[0]:02X}", "说明": "允许上报" if data[0] == 0x01 else "禁止上报"}
        }

    def _parse_activate_slave_reg_data(self, data: bytes) -> Dict[str, Any]:
        """解析激活从节点主动注册数据内容（E8 02 04 05）"""
        return {"说明": "激活从节点主动注册命令，无数据内容"}

    def _parse_terminate_slave_reg_data(self, data: bytes) -> Dict[str, Any]:
        """解析终止从节点主动注册数据内容（E8 02 04 06）"""
        return {"说明": "终止从节点主动注册命令，无数据内容"}

    def _parse_add_mapping_table_data(self, data: bytes) -> Dict[str, Any]:
        """解析添加从节点通信地址映射表数据内容（E8 02 04 07）"""
        if len(data) < 1:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        node_count = data[0]
        result = {
            "本次添加从节点数量": {"原始值": f"0x{node_count:02X}", "十进制": node_count}
        }
        pos = 1
        records = []
        for i in range(node_count):
            if pos + 18 > len(data):
                break
            records.append({
                "序号": i + 1,
                "从节点通信地址": {"原始值": data[pos:pos+6].hex().upper(), "解析值": data[pos:pos+6][::-1].hex().upper()},
                "从节点表计地址": {"原始值": data[pos+6:pos+18].hex().upper(), "解析值": data[pos+6:pos+18][::-1].hex().upper()}
            })
            pos += 18
        result["映射表"] = records
        return result

    # ==================== AFN=05H 上报信息 ====================

    def _parse_report_task_data(self, data: bytes) -> Dict[str, Any]:
        """解析上报任务数据内容（E8 05 05 01）

        南网格式：任务ID(2B) + 报文长度(1B) + 报文内容
        PLUZ格式：任务ID(2B) + 报文长度(2B) + 报文内容
        自动检测报文长度字段字节数。
        """
        if len(data) < 3:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}

        task_id = int.from_bytes(data[0:2], 'little')

        # 自动检测报文长度字段：南网1字节 vs PLUZ 2字节
        use_2byte_len = False
        if len(data) >= 4:
            msg_len_2b = int.from_bytes(data[2:4], 'little')
            if msg_len_2b + 4 == len(data):
                use_2byte_len = True
            elif data[2] + 3 != len(data):
                # 1字节格式也不吻合，尝试2字节
                use_2byte_len = True

        if use_2byte_len:
            msg_len = int.from_bytes(data[2:4], 'little')
            content_start = 4
        else:
            msg_len = data[2]
            content_start = 3

        result = {
            "任务 ID": {"原始值": data[0:2].hex().upper(), "十进制": task_id},
            "报文长度": {"原始值": data[2:content_start].hex().upper(), "十进制": msg_len}
        }

        if len(data) >= content_start + msg_len:
            content = data[content_start:content_start + msg_len]
        else:
            content = data[content_start:]
        result["报文内容"] = content.hex().upper()

        # 深度解析：业务代码=0x02 负荷曲线采集与存储
        if len(content) > 0 and content[0] == 0x02:
            curve_result = self._parse_load_curve_data(content)
            result["报文内容解析"] = curve_result
        # 内层 DL/T645-2007 帧（含拓扑识别扩展 DI 09080018/090805xx/090807xx）
        inner_rows = self._inner_645_rows(content)
        if inner_rows:
            result["内层645解析"] = inner_rows

        return result

    def _parse_load_curve_data(self, content: bytes) -> Dict[str, Any]:
        """解析负荷曲线采集与存储报文内容（1-1.md 表63）"""
        if len(content) < 11:
            return {"说明": "数据长度不足，无法解析负荷曲线数据"}

        biz_code = content[0]
        func_code = content[1]
        table_type = content[2]

        # 起始点时间：5B BCD，小端反转
        time_bytes = content[3:8][::-1]
        start_time = f"{time_bytes[0]:02X}-{time_bytes[1]:02X}-{time_bytes[2]:02X} {time_bytes[3]:02X}:{time_bytes[4]:02X}"

        n = content[8]
        interval = content[9]
        m = content[10]

        # 表62 DI 映射：(DI1, DI0) -> (DI名称, 字段表)
        # 字段表 = ((字段名, 数据格式, 单位, 字节数), ...)；
        # 单值数据项只有 1 个字段，FF 数据块为块内各子项。
        def _one(name: str, data_type: str, unit: str, length: int):
            return name, ((name, data_type, unit, length),)

        voltage_block = (
            ("A相电压", "XXX.X", "V", 2),
            ("B相电压", "XXX.X", "V", 2),
            ("C相电压", "XXX.X", "V", 2),
        )
        current_block = (
            ("A相电流", "XXX.XXX", "A", 3),
            ("B相电流", "XXX.XXX", "A", 3),
            ("C相电流", "XXX.XXX", "A", 3),
        )
        active_power_block = (
            ("总有功功率", "XX.XXXX", "kW", 3),
            ("A相有功功率", "XX.XXXX", "kW", 3),
            ("B相有功功率", "XX.XXXX", "kW", 3),
            ("C相有功功率", "XX.XXXX", "kW", 3),
        )
        reactive_power_block = (
            ("总无功功率", "XX.XXXX", "kvar", 3),
            ("A相无功功率", "XX.XXXX", "kvar", 3),
            ("B相无功功率", "XX.XXXX", "kvar", 3),
            ("C相无功功率", "XX.XXXX", "kvar", 3),
        )
        power_factor_block = (
            ("总功率因数", "X.XXX", "", 2),
            ("A相功率因数", "X.XXX", "", 2),
            ("B相功率因数", "X.XXX", "", 2),
            ("C相功率因数", "X.XXX", "", 2),
        )
        energy_block = (
            ("正向有功总电能", "XXXXXX.XX", "kWh", 4),
            ("反向有功总电能", "XXXXXX.XX", "kWh", 4),
            ("组合无功1总电能", "XXXXXX.XX", "kvarh", 4),
            ("组合无功2总电能", "XXXXXX.XX", "kvarh", 4),
        )
        quadrant_energy_block = (
            ("第一象限无功总电能", "XXXXXX.XX", "kvarh", 4),
            ("第二象限无功总电能", "XXXXXX.XX", "kvarh", 4),
            ("第三象限无功总电能", "XXXXXX.XX", "kvarh", 4),
            ("第四象限无功总电能", "XXXXXX.XX", "kvarh", 4),
        )
        demand_block = (
            ("当前有功需量", "XX.XXXX", "kW", 3),
            ("当前无功需量", "XX.XXXX", "kvar", 3),
        )

        curve_di_map = {
            (0x01, 0x01): _one("A相电压", "XXX.X", "V", 2),
            (0x01, 0x02): _one("B相电压", "XXX.X", "V", 2),
            (0x01, 0x03): _one("C相电压", "XXX.X", "V", 2),
            (0x01, 0xFF): ("电压曲线数据块", voltage_block),
            (0x02, 0x01): _one("A相电流", "XXX.XXX", "A", 3),
            (0x02, 0x02): _one("B相电流", "XXX.XXX", "A", 3),
            (0x02, 0x03): _one("C相电流", "XXX.XXX", "A", 3),
            (0x02, 0xFF): ("电流曲线数据块", current_block),
            (0x03, 0x00): _one("总有功功率", "XX.XXXX", "kW", 3),
            (0x03, 0x01): _one("A相有功功率", "XX.XXXX", "kW", 3),
            (0x03, 0x02): _one("B相有功功率", "XX.XXXX", "kW", 3),
            (0x03, 0x03): _one("C相有功功率", "XX.XXXX", "kW", 3),
            (0x03, 0xFF): ("有功功率曲线数据块", active_power_block),
            (0x04, 0x00): _one("总无功功率", "XX.XXXX", "kvar", 3),
            (0x04, 0x01): _one("A相无功功率", "XX.XXXX", "kvar", 3),
            (0x04, 0x02): _one("B相无功功率", "XX.XXXX", "kvar", 3),
            (0x04, 0x03): _one("C相无功功率", "XX.XXXX", "kvar", 3),
            (0x04, 0xFF): ("无功功率曲线数据块", reactive_power_block),
            (0x05, 0x00): _one("总功率因数", "X.XXX", "", 2),
            (0x05, 0x01): _one("A相功率因数", "X.XXX", "", 2),
            (0x05, 0x02): _one("B相功率因数", "X.XXX", "", 2),
            (0x05, 0x03): _one("C相功率因数", "X.XXX", "", 2),
            (0x05, 0xFF): ("功率因数曲线数据块", power_factor_block),
            (0x06, 0x01): _one("正向有功总电能", "XXXXXX.XX", "kWh", 4),
            (0x06, 0x02): _one("反向有功总电能", "XXXXXX.XX", "kWh", 4),
            (0x06, 0x03): _one("组合无功1总电能", "XXXXXX.XX", "kvarh", 4),
            (0x06, 0x04): _one("组合无功2总电能", "XXXXXX.XX", "kvarh", 4),
            (0x06, 0x00): ("有功、无功曲线总电能总数据块", energy_block),
            (0x06, 0xFF): ("有功、无功曲线总电能总数据块", energy_block),
            (0x07, 0x05): _one("第一象限无功总电能", "XXXXXX.XX", "kvarh", 4),
            (0x07, 0x06): _one("第二象限无功总电能", "XXXXXX.XX", "kvarh", 4),
            (0x07, 0x07): _one("第三象限无功总电能", "XXXXXX.XX", "kvarh", 4),
            (0x07, 0x08): _one("第四象限无功总电能", "XXXXXX.XX", "kvarh", 4),
            (0x07, 0x00): ("四象限无功曲线数据块", quadrant_energy_block),
            (0x07, 0xFF): ("四象限无功曲线数据块", quadrant_energy_block),
            (0x08, 0x01): _one("当前有功需量", "XX.XXXX", "kW", 3),
            (0x08, 0x02): _one("当前无功需量", "XX.XXXX", "kvar", 3),
            (0x08, 0xFF): ("当前需量曲线数据块", demand_block),
        }

        result = {
            "业务代码": {"原始值": f"0x{biz_code:02X}", "说明": "负荷曲线采集与存储"},
            "功能码": {"原始值": f"0x{func_code:02X}", "说明": "抄读数据项" if func_code == 0x02 else "配置采集间隔" if func_code == 0x01 else "保留"},
            "表类型": {"原始值": f"0x{table_type:02X}", "说明": "单相表" if table_type == 0x00 else "三相表" if table_type == 0x01 else "保留"},
            "起始点时间": {"原始值": content[3:8].hex().upper(), "解析值": start_time},
            "采集点数量": {"原始值": f"0x{n:02X}", "十进制": n},
            "采集时间间隔": {"原始值": f"0x{interval:02X}", "十进制": interval, "单位": "分钟"},
            "数据项数量": {"原始值": f"0x{m:02X}", "十进制": m},
            "数据项列表": []
        }

        # 判断是否有数据点：剩余长度 > m*4 说明有数据（上报帧），否则只有配置（添加任务帧）
        has_data = len(content) > 11 + m * 4

        pos = 11
        for i in range(m):
            if pos + 4 > len(content):
                result["数据项列表"].append({"说明": f"数据项{i+1}长度不足"})
                break

            di_bytes = content[pos:pos + 4]
            di_val = di_bytes[::-1]
            di0 = di_val[3]
            di1 = di_val[2]
            di3 = di_val[0]
            di2 = di_val[1]

            if di3 != 0x06 or di2 != 0x12:
                name = f"未知数据项 (DI={di_val.hex().upper()})"
                field_specs = ()
                point_len = 0
            else:
                di_info = curve_di_map.get((di1, di0))
                if di_info:
                    name, field_specs = di_info
                    point_len = sum(spec[3] for spec in field_specs)
                else:
                    name = f"未知数据项 (DI={di_val.hex().upper()})"
                    field_specs = ()
                    point_len = 0

            item_result = {
                "数据标识": {"原始值": di_bytes.hex().upper(), "解析值": di_val.hex().upper(), "说明": name}
            }
            pos += 4

            if has_data and point_len > 0:
                total_len = point_len * n
                if pos + total_len <= len(content):
                    data_bytes = content[pos:pos + total_len]
                    item_result["数据"] = data_bytes.hex().upper()

                    raw_point_strs = []
                    point_strs = []
                    for p in range(n):
                        pdata = data_bytes[p * point_len:(p + 1) * point_len]
                        raw_point_strs.append(f"点{p+1}: {pdata.hex().upper()}")
                        if all(b == 0xFF for b in pdata):
                            point_strs.append(f"点{p+1}: 无数据")
                        else:
                            text = self._format_curve_point(pdata, field_specs)
                            point_strs.append(f"点{p+1}: {text}")
                    if len(field_specs) == 1:
                        field_name, data_type, unit, _ = field_specs[0]
                        point_note = f"{field_name}；格式{data_type}" + (
                            f"；单位{unit}" if unit else "")
                    else:
                        point_note = f"{name}；按块内 {len(field_specs)} 个子项格式与单位解码"
                    item_result["数据点"] = {
                        "原始值": "; ".join(raw_point_strs),
                        "解析值": "; ".join(point_strs),
                        "说明": point_note,
                    }
                    pos += total_len
                else:
                    item_result["说明"] = f"数据长度不足（期望{total_len}字节，剩余{len(content)-pos}字节）"

            result["数据项列表"].append(item_result)

        if pos < len(content):
            result["剩余数据"] = content[pos:].hex().upper()

        return result

    @staticmethod
    def _format_curve_point(raw: bytes, field_specs) -> str:
        """按表62字段表解码一个曲线采集点（含单位）。

        ``field_specs`` 为 ((字段名, 数据格式, 单位, 字节数), ...)；
        单值数据项直接返回值，块数据项返回「字段名=值」列表。
        全 FF 子项显示「无数据」，BCD 非法时回退原始 HEX。
        """
        parts = []
        offset = 0
        multi = len(field_specs) > 1
        for field_name, data_type, unit, length in field_specs:
            chunk = raw[offset:offset + length]
            offset += length
            if len(chunk) < length:
                text = chunk.hex().upper()
            elif all(b == 0xFF for b in chunk):
                text = "无数据"
            else:
                text = decode_value(chunk, data_type, unit, field_name) or chunk.hex().upper()
            parts.append(f"{field_name}={text}" if multi else text)
        return ", ".join(parts)

    def _parse_report_event_data(self, data: bytes) -> Dict[str, Any]:
        """解析上报从节点事件数据内容 (DI=E8050502)

        外层：报文长度L + 报文内容。长度域兼容 1B（13文档 / 1-1.md 表45）与
        PLUZ 2B（PLUZ规范表90）——严格按长度自证二选一，互不吻合时保持 1B 并提示。
        报文内容（事件体）由 `_parse_event_body` 统一解析（事件扩展 E8050512 共用）。
        """
        if len(data) < 1:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}

        use_2byte = False
        if len(data) >= 3:
            l1_exact = (len(data) - 1) == data[0]
            l2_exact = (len(data) - 2) == int.from_bytes(data[0:2], 'little')
            if l2_exact and not l1_exact:
                use_2byte = True

        content_start = 2 if use_2byte else 1
        msg_len = int.from_bytes(data[0:content_start], 'little')
        raw_len_hex = (f"0x{data[0]:02X}" if not use_2byte else data[0:2].hex().upper())
        result = {
            "报文长度(L)": {"原始值": raw_len_hex, "十进制": msg_len}
        }
        if msg_len != len(data) - content_start:
            result["报文长度(L)"]["说明"] = (
                f"⚠ 声明报文长度 {msg_len} 字节与实际内容 {len(data) - content_start} 字节不符"
            )

        content = data[content_start:content_start + msg_len]
        result["报文内容"] = content.hex().upper()
        result.update(self._parse_event_body(content))
        if len(data) < content_start + msg_len and "说明" not in result:
            result["说明"] = "数据长度不足，报文内容被截断"
        return result

    def _parse_event_body(self, content: bytes) -> Dict[str, Any]:
        """事件报文内容公共解析（E8 05 05 02 与 E8 05 05 12 扩展共用）。

        依据 1-1.md 表45 及示例（`82 01 <6B> 02 <6B> 02 <6B>` = 22 字节）：
          事件类型(1B) + 重复 [ 类型(1B) + A0~A5(6B) ] 组（每组 7 字节，各组可不同节点类型）。
        保留顶层 `类型`（首组节点类型，兼容既有表格展示），并给出每组完整
        `节点类型 + 电表地址(A0~A5)` 列表与 `节点数量`，多组不再错位吃字节。
        """
        if not content:
            return {"说明": "报文内容为空"}

        event_type = content[0]
        result: Dict[str, Any] = {
            "事件类型": {
                "原始值": f"0x{event_type:02X}",
                "说明": self._get_event_type_desc(event_type)
            }
        }

        groups = []
        pos = 1
        while pos + 7 <= len(content):
            type_val = content[pos]
            addr = content[pos + 1:pos + 7]
            type_desc = self._get_event_node_type_desc(type_val, event_type)
            groups.append({
                "序号": len(groups) + 1,
                "节点类型": {"原始值": f"0x{type_val:02X}", "说明": type_desc},
                "电表地址(A0~A5)": {
                    "原始值": addr.hex().upper(),
                    "解析值": addr[::-1].hex().upper(),
                },
            })
            pos += 7

        if groups:
            first_t_raw = groups[0]["节点类型"]["原始值"]
            first_t_val = int(first_t_raw, 16)
            result["类型"] = {
                "原始值": first_t_raw,
                "说明": self._get_event_node_type_desc(first_t_val, event_type),
            }
            result["节点数量"] = {
                "原始值": f"0x{len(groups):02X}",
                "十进制": len(groups),
            }
            result["从节点列表"] = groups
        elif len(content) >= 2:
            # 不足一整组（2~7 字节）：保留首类型字段供排查，地址放剩余数据不猜组
            type_val = content[1]
            result["类型"] = {
                "原始值": f"0x{type_val:02X}",
                "说明": self._get_event_node_type_desc(type_val, event_type),
            }
            pos = 2

        if pos < len(content):
            result["剩余数据"] = content[pos:].hex().upper()
        return result

    def _get_event_type_desc(self, event_type: int) -> str:
        """获取事件类型说明"""
        events = {
            0x81: "停电事件",
            0x82: "上电事件",
            0xA1: "拒绝从节点信息上报事件",
        }
        return events.get(event_type, f"未知事件 ({event_type:02X})")

    def _get_event_node_type_desc(self, type_val: int, event_type: int) -> str:
        """获取事件中的节点类型说明"""
        if event_type in (0x81, 0x82):
            # 停/上电事件（1-1.md §5.5.1：00电表 01采集器 02采集器下接电表）
            types = {0x00: "电表", 0x01: "采集器", 0x02: "采集器下接电表"}
            return types.get(type_val, f"其他保留 ({type_val:02X})")
        elif event_type == 0xA1:
            # 拒绝从节点信息上报（PLUZ 规范：00单相模块 01三相模块）
            types = {0x00: "单相模块", 0x01: "三相模块"}
            return types.get(type_val, f"其他保留 ({type_val:02X})")
        return f"未知 ({type_val:02X})"
    
    # ==================== AFN=05H 上报信息 (续) ====================
    
    def _parse_report_slave_node_info_data(self, data: bytes) -> Dict[str, Any]:
        """解析上报从节点信息数据内容"""
        if len(data) < 1:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        node_count = data[0]
        result = {
            "上报从节点数量": {"原始值": f"0x{node_count:02X}", "十进制": node_count},
            "从节点列表": []
        }
        pos = 1
        for i in range(node_count):
            if pos + 6 > len(data):
                break
            result["从节点列表"].append({
                "序号": i + 1,
                "从节点地址": {"原始值": data[pos:pos+6].hex().upper(), "解析值": data[pos:pos+6][::-1].hex().upper()}
            })
            pos += 6
        if len(data) > pos:
            result["剩余数据"] = data[pos:].hex().upper()
        return result
    
    def _parse_report_reg_end_data(self, data: bytes) -> Dict[str, Any]:
        """解析上报从节点主动注册结束数据内容"""
        return {"说明": "从节点主动注册结束，无数据内容"}
    
    def _parse_report_task_status_data(self, data: bytes) -> Dict[str, Any]:
        """解析上报任务状态数据内容 (DI=E8:05:05:05)"""
        if len(data) < 9:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
            
        task_id = int.from_bytes(data[0:2], 'little')  # 任务 ID: 2 字节 (小端序)
        node_addr = data[2:8]  # 6 字节，从第 3 个字节开始
        task_status = data[8]
            
        # 任务状态说明
        status_desc = {
            0x00: "成功",
            0x01: "从节点无响应",
            0x02: "数据不合法",
            0X82: "从节点未入网",
            0xFF: "其他错误"
        }
            
        result = {
            "任务 ID": {
                "原始值": data[0:2].hex().upper(),
                "十进制": task_id
            },
            "从节点地址": {
                "原始值": node_addr.hex().upper(),
                "解析值": node_addr[::-1].hex().upper(),
                "说明": "从节点地址"
            },
            "任务状态": {
                "原始值": f"0x{task_status:02X}",
                "十进制": f"0x{task_status:02X}",
                "说明": status_desc.get(task_status, f"未知状态 ({task_status:02X})")
            }
        }
            
        if len(data) > 9:
            result["剩余数据"] = data[9:].hex().upper()
            
        return result

    def _parse_report_meter_data(self, data: bytes) -> Dict[str, Any]:
        """解析上报电能表数据内容（E8 05 05 06）

        PLUZ扩展 - 格式：报文长度L(2B BIN 小端) + 报文内容(L字节)
        与上报从节点事件(E8 05 05 02)格式相同，但语义为电能表原始报文。
        """
        if len(data) < 2:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}

        msg_len = int.from_bytes(data[0:2], 'little')
        result = {
            "报文长度": {"原始值": data[0:2].hex().upper(), "十进制": msg_len}
        }
        content = data[2:2 + msg_len] if len(data) >= 2 + msg_len else data[2:]
        if len(data) >= 2 + msg_len:
            result["报文内容"] = data[2:2 + msg_len].hex().upper()
        elif len(data) > 2:
            result["报文内容"] = data[2:].hex().upper()
            result["说明"] = "报文内容不完整"
        inner_rows = self._inner_645_rows(content)
        if inner_rows:
            result["内层645解析"] = inner_rows
        return result

    # ==================== AFN=06H 请求信息 ====================

    @staticmethod
    def _bcd_to_str(b: int) -> str:
        """将1字节按十六进制原值转为2位字符串，如0x26 -> '26', 0xC0 -> 'C0'"""
        return f"{b:02X}"

    def _parse_request_time_data(self, data: bytes) -> Dict[str, Any]:
        """解析请求/返回集中器时间数据内容（E8 06 06 01）

        上行（模块请求）：无数据内容
        下行（集中器应答）：6字节 BCD 时间（秒分时日月年）
        """
        if len(data) < 6:
            return {"说明": "请求时间命令，无数据内容"}

        sec = self._bcd_to_str(data[0])
        minute = self._bcd_to_str(data[1])
        hour = self._bcd_to_str(data[2])
        day = self._bcd_to_str(data[3])
        month = self._bcd_to_str(data[4])
        year = self._bcd_to_str(data[5])
        return {
            "当前时间-秒": {"原始值": f"0x{data[0]:02X}", "BCD": sec},
            "当前时间-分": {"原始值": f"0x{data[1]:02X}", "BCD": minute},
            "当前时间-时": {"原始值": f"0x{data[2]:02X}", "BCD": hour},
            "当前时间-日": {"原始值": f"0x{data[3]:02X}", "BCD": day},
            "当前时间-月": {"原始值": f"0x{data[4]:02X}", "BCD": month},
            "当前时间-年": {"原始值": f"0x{data[5]:02X}", "BCD": f"20{year}"},
            "时间": f"20{year}-{month}-{day} {hour}:{minute}:{sec}"
        }

    # ==================== AFN=07H 传输文件 ====================

    def _parse_start_file_transfer_data(self, data: bytes) -> Dict[str, Any]:
        """解析启动文件传输数据内容"""
        if len(data) < 16:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        return {
            "文件类型": {"原始值": f"0x{data[0]:02X}", "说明": self._get_file_type_desc(data[0])},
            "文件ID": {"原始值": f"0x{data[1]:02X}", "十进制": data[1]},
            "目的地址": {"原始值": data[2:8].hex().upper(), "解析值": data[2:8][::-1].hex().upper()},
            "总段数": {"原始值": data[8:10].hex().upper(), "十进制": int.from_bytes(data[8:10], 'little')},
            "文件大小": {"原始值": data[10:14].hex().upper(), "十进制": int.from_bytes(data[10:14], 'little'), "单位": "字节"},
            "文件校验和": data[14:16].hex().upper(),
            "超时时间": {"原始值": f"0x{data[16]:02X}", "十进制": data[16], "单位": "秒"} if len(data) > 16 else None
        }

    def _parse_file_content_data(self, data: bytes) -> Dict[str, Any]:
        """解析传输文件内容数据内容"""
        if len(data) < 6:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        segment_no = int.from_bytes(data[0:2], 'little')
        segment_len = int.from_bytes(data[2:4], 'little')
        result = {
            "段序号": {"原始值": data[0:2].hex().upper(), "十进制": segment_no},
            "段长度": {"原始值": data[2:4].hex().upper(), "十进制": segment_len},
            "段数据": data[4:4+segment_len].hex().upper() if len(data) >= 4 + segment_len else data[4:].hex().upper()
        }
        if len(data) >= 4 + segment_len + 2:
            result["段校验和"] = data[4+segment_len:6+segment_len].hex().upper()
        return result

    def _parse_query_file_info_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询/返回文件信息（E8 00 07 03）
        下行查询：无数据；上行应答：文件性质(1B) + 文件ID(1B) + 目的地址(6B) + 总段数(2B) + 文件大小(4B) + 总校验(2B) + 已接收段数(2B)
        """
        if len(data) < 18:
            return {"说明": "查询命令，无数据内容"}
        result = {
            "文件性质": {"原始值": f"0x{data[0]:02X}", "说明": self._get_file_nature_desc(data[0])},
            "文件ID": {"原始值": f"0x{data[1]:02X}", "十进制": data[1]},
            "目的地址": {"原始值": data[2:8].hex().upper(), "解析值": data[2:8][::-1].hex().upper()},
            "文件总段数": {"原始值": data[8:10].hex().upper(), "十进制": int.from_bytes(data[8:10], 'little')},
            "文件大小": {"原始值": data[10:14].hex().upper(), "十进制": int.from_bytes(data[10:14], 'little'), "单位": "字节"},
            "文件总校验": {"原始值": data[14:16].hex().upper()},
            "已成功接收文件段数": {"原始值": data[16:18].hex().upper(), "十进制": int.from_bytes(data[16:18], 'little')}
        }
        return result

    @staticmethod
    def _get_file_nature_desc(nature: int) -> str:
        """获取文件性质说明"""
        descs = {0: "清除下装文件", 1: "本地通信模块文件", 2: "从节点模块文件", 3: "采集器文件"}
        return descs.get(nature, f"未知({nature})")

    def _parse_query_file_progress_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询/返回文件处理进度（E8 00 07 04）
        下行查询：无数据；上行应答：文件处理进度(1B) + 处理未完成的文件ID(1B) + 失败的节点数量(2B)
        """
        if len(data) < 1:
            return {"说明": "查询命令，无数据内容"}
        progress = data[0]
        progress_map = {0: "全部成功，可接收新文件", 1: "正在处理", 2: "未全部成功，存在失败节点"}
        result = {
            "文件处理进度": {"原始值": f"0x{progress:02X}", "说明": progress_map.get(progress, f"未知({progress})")}
        }
        if len(data) >= 2:
            result["处理未完成的文件ID"] = {"原始值": f"0x{data[1]:02X}", "十进制": data[1]}
        if len(data) >= 4:
            result["失败的节点数量"] = {"原始值": data[2:4].hex().upper(), "十进制": int.from_bytes(data[2:4], 'little')}
        return result

    def _parse_query_file_failed_nodes_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询文件传输失败节点数据内容"""
        if len(data) < 3:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        return {
            "起始序号": {"原始值": data[0:2].hex().upper(), "十进制": int.from_bytes(data[0:2], 'little')},
            "查询数量": {"原始值": f"0x{data[2]:02X}", "十进制": data[2]}
        }

    def _parse_return_file_failed_nodes_data(self, data: bytes) -> Dict[str, Any]:
        """解析返回查询文件传输失败节点数据内容（E8 04 07 05）- 上行"""
        if len(data) < 3:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        total_count = int.from_bytes(data[0:2], 'little')
        return_count = data[2]
        result = {
            "总失败节点数": {"原始值": data[0:2].hex().upper(), "十进制": total_count},
            "返回节点数": {"原始值": f"0x{data[2]:02X}", "十进制": return_count},
            "失败节点列表": []
        }
        pos = 3
        for i in range(return_count):
            if pos + 6 > len(data):
                break
            result["失败节点列表"].append({
                "序号": i + 1,
                "从节点地址": {"原始值": data[pos:pos+6].hex().upper(), "解析值": data[pos:pos+6][::-1].hex().upper()}
            })
            pos += 6
        return result

    def _get_file_type_desc(self, file_type: int) -> str:
        """获取文件类型说明"""
        types = {
            0x01: "固件升级文件",
            0x02: "配置文件",
            0x03: "数据文件",
            0x04: "日志文件"
        }
        return types.get(file_type, f"未知类型({file_type:02X})")

    def _get_file_fail_reason_desc(self, reason: int) -> str:
        """获取文件传输失败原因说明"""
        reasons = {
            0x01: "存储空间不足",
            0x02: "校验错误",
            0x03: "写入失败",
            0x04: "超时",
            0x05: "不支持此文件类型",
            0x06: "文件过大",
            0x07: "正在处理其他文件"
        }
        return reasons.get(reason, f"未知原因({reason:02X})")

    # ==================== 厂商扩展 - 节点运行时长 ====================

    def _parse_query_node_runtime_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询节点运行时长数据内容（E8 03 03 66）- 下行查询"""
        if len(data) < 6:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        addr = data[0:6]
        return {
            "从节点地址": {"原始值": addr.hex().upper(), "解析值": addr[::-1].hex().upper()}
        }

    def _parse_return_node_runtime_data(self, data: bytes) -> Dict[str, Any]:
        """解析返回查询节点运行时长数据内容（E8 04 03 66）- 上行应答"""
        if len(data) < 4:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        runtime = int.from_bytes(data[0:4], 'little')
        return {
            "运行时长": {"原始值": data[0:4].hex().upper(), "十进制": runtime, "单位": "秒"}
        }

    def _parse_query_multi_network_data(self, data: bytes) -> Dict[str, Any]:
        """解析返回多网络信息数据内容（E8 00 03 91）- 上行响应"""
        if len(data) < 8:
            return {
                "原始数据": data.hex().upper(),
                "长度": len(data),
                "说明": f"返回多网络信息，数据长度不足（期望至少8字节，实际{len(data)}字节）"
            }

        n = data[0]
        local_nid = data[1]
        local_master = data[2:8]

        result = {
            "多网络节点总数量": {"原始值": f"0x{n:02X}", "十进制": n, "说明": "包含本节点和邻居网络节点总数"},
            "本节点网络标识号": {"原始值": f"0x{local_nid:02X}", "十进制": local_nid, "说明": ""},
            "本节点主节点地址": {"原始值": local_master.hex().upper(), "解析值": local_master[::-1].hex().upper(), "说明": "6字节BIN格式"},
        }

        offset = 8
        for i in range(n):
            if offset + 8 > len(data):
                result[f"邻居网络{i+1}"] = {"说明": "数据不足，无法解析"}
                break
            nid = data[offset]
            master = data[offset+1:offset+7]
            snr = data[offset+7]
            # SNR is signed: range -20~80 dB
            snr_val = snr if snr <= 127 else snr - 256
            result[f"邻居网络{i+1}标识号"] = {"原始值": f"0x{nid:02X}", "十进制": nid, "说明": ""}
            result[f"邻居网络{i+1}主节点地址"] = {"原始值": master.hex().upper(), "解析值": master[::-1].hex().upper(), "说明": "6字节BIN格式"}
            result[f"邻居网络{i+1}网间SNR"] = {"原始值": f"0x{snr:02X}", "十进制": snr_val, "说明": "单位dB，取值范围-20~80"}
            offset += 8

        return result

    def _parse_query_whitelist_data(self, data: bytes) -> Dict[str, Any]:
        """解析返回查询白名单生效信息数据内容（E8 00 03 93）- 上行响应"""
        if len(data) < 2:
            return {
                "原始数据": data.hex().upper(),
                "长度": len(data),
                "说明": f"返回白名单生效信息，数据长度不足（期望2字节，实际{len(data)}字节）"
            }
        switch_map = {0: "关闭", 1: "打开"}
        range_map = {0: "表档案", 1: "厂家自定义", 2: "表档案和厂家自定义的合集"}
        return {
            "白名单开关": {"原始值": f"0x{data[0]:02X}", "十进制": data[0], "说明": switch_map.get(data[0], "保留")},
            "白名单生效范围": {"原始值": f"0x{data[1]:02X}", "十进制": data[1], "说明": range_map.get(data[1], "保留")},
        }

    def _parse_afn_f0_32_data(self, data: bytes, chip_type: str = '3960B') -> Dict[str, Any]:
        """解析厂商详细版本信息数据内容 (E8 00 F0 32) - 上行响应
        
        Args:
            data: 数据标识内容字节流
            chip_type: 芯片类型，'3960A' 或 '3960B'（默认'3960B'），用于区分不同字段的解析方式
        
        数据格式参考 Lib.py 的 TLV 条目结构：
        - 信息条目信息(1B) + 信息条目数(1B) + 多个TLV条目
        - 每个TLV条目 = EntryHeader(2B) + Data(N B)
        - EntryHeader位域: Data_ID(6bits) + Classified_ID(3bits) + Coding(2bits) + Data_Length(5bits)
        - Coding: 1=ASCII, 2=BIN, 3=BCD
        """
        if len(data) < 2:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足，无法解析TLV条目"}
        
        result = {"原始值": data.hex().upper()}
        info_flag = data[0]
        entry_count = data[1]
        result["信息条目信息"] = info_flag
        result["信息条目数"] = entry_count
        result["条目列表"] = []
        
        pos = 2
        for i in range(entry_count):
            if pos + 2 > len(data):
                break
            
            # 解析 EntryHeader (2 bytes, little-endian packed bitfield)
            raw = int.from_bytes(data[pos:pos+2], 'little')
            data_id = raw & 0x3F              # 6 bits
            classified_id = (raw >> 6) & 0x07  # 3 bits
            coding = (raw >> 9) & 0x03        # 2 bits
            data_length = (raw >> 11) & 0x1F  # 5 bits
            
            header_hex = data[pos:pos+2].hex().upper()
            pos += 2
            
            if pos + data_length > len(data):
                break
            
            content = data[pos:pos+data_length]
            pos += data_length
            
            # 根据 Coding 解析数据内容
            coding_map = {1: "ASCII", 2: "BIN", 3: "BCD"}
            coding_str = coding_map.get(coding, f"未知({coding})")
            
            # 根据 (Classified_ID, Data_ID, Coding) 做详细解析
            entry_name = self._get_f0_32_entry_name(classified_id, data_id)
            
            entry_result = {
                "原始值": content.hex().upper(),
                "说明": f"条目{i+1}: {entry_name} (类{classified_id}, ID{data_id}, {coding_str})",
                "条目序号": i + 1,
                "条目头原始值": header_hex,
                "类ID(Classified_ID)": classified_id,
                "数据ID(Data_ID)": data_id,
                "编码(Coding)": coding_str,
                "数据长度": data_length,
                "条目名称": entry_name,
            }
            
            if coding == 1 and data_length > 0:  # ASCII
                try:
                    if classified_id == 0:
                        entry_result["解析值"] = content[::-1].decode('ascii')
                    else:
                        entry_result["解析值"] = content.decode('utf-8', errors='replace')
                except Exception:
                    entry_result["解析值"] = content.hex().upper()
            elif coding == 3 and data_length > 0:  # BCD
                if classified_id == 0 and data_id == 3 and data_length >= 3:
                    bcd_rev = content[::-1]
                    entry_result["解析值"] = f"20{bcd_rev[0]:02X}-{bcd_rev[1]:02X}-{bcd_rev[2]:02X}"
                elif classified_id == 0 and data_id == 4:
                    entry_result["解析值"] = content[::-1].hex().upper()
                elif classified_id == 0 and data_id == 12 and data_length >= 3:
                    bcd_rev = content[::-1]
                    entry_result["解析值"] = f"20{bcd_rev[0]:02X}-{bcd_rev[1]:02X}-{bcd_rev[2]:02X}"
                elif classified_id == 1 and data_id in (2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14):
                    entry_result["解析值"] = content[::-1].hex().upper()
                elif classified_id == 1 and data_id in (20, 21, 22, 23, 24):
                    entry_result["解析值"] = content[::-1].hex().upper()
                elif classified_id == 1 and data_id == 30:
                    entry_result["解析值"] = content[::-1].hex().upper()
                elif classified_id == 2 and data_id == 15 and data_length >= 26:
                    bcd_data = content
                    clock_source = bcd_data[0]
                    clock_map = {0: "未同步", 1: "设备时间", 2: "网络万年历"}
                    def _bcd_time(b):
                        if all(x == 0xFF for x in b):
                            return "无效时间(全F)"
                        # 6字节BCD时间格式: 秒(0)分(1)时(2)日(3)月(4)年(5)
                        return f"20{b[5]:02X}-{b[4]:02X}-{b[3]:02X} {b[2]:02X}:{b[1]:02X}:{b[0]:02X}"
                    entry_result["解析值"] = f"时钟源:{clock_map.get(clock_source, f'未知({clock_source})')}"
                    entry_result["保留"] = f"0x{bcd_data[1]:02X}"
                    entry_result["模块当前RTC时间"] = _bcd_time(bcd_data[2:8])
                    entry_result["上次获取设备时间"] = _bcd_time(bcd_data[8:14])
                    entry_result["上次校时RTC时间"] = _bcd_time(bcd_data[14:20])
                    entry_result["模拟设备运行时间"] = _bcd_time(bcd_data[20:26])
                elif classified_id == 7 and data_id == 15 and data_length >= 26:
                    bcd_data = content
                    clock_source = bcd_data[0]
                    clock_map = {0: "未同步", 1: "设备时间", 2: "网络万年历"}
                    def _bcd_time7(b):
                        if all(x == 0xFF for x in b):
                            return "无效时间(全F)"
                        # 6字节BCD时间格式: 秒(0)分(1)时(2)日(3)月(4)年(5)
                        return f"20{b[5]:02X}-{b[4]:02X}-{b[3]:02X} {b[2]:02X}:{b[1]:02X}:{b[0]:02X}"
                    entry_result["解析值"] = f"时钟源:{clock_map.get(clock_source, f'未知({clock_source})')}"
                    entry_result["保留"] = f"0x{bcd_data[1]:02X}"
                    entry_result["模块当前RTC时间"] = _bcd_time7(bcd_data[2:8])
                    entry_result["上次获取设备时间"] = _bcd_time7(bcd_data[8:14])
                    entry_result["上次校时RTC时间"] = _bcd_time7(bcd_data[14:20])
                    entry_result["模拟设备运行时间"] = _bcd_time7(bcd_data[20:26])
                else:
                    entry_result["解析值"] = content[::-1].hex().upper()
            elif coding == 2 and data_length > 0:  # BIN
                if classified_id == 0:
                    if data_id == 7 and data_length >= 1:
                        entry_result["解析值"] = content[0]
                    elif data_id == 8 and data_length >= 1:
                        if chip_type == '3960A':
                            entry_result["解析值"] = content[0]
                        else:
                            entry_result["解析值"] = ""
                            entry_result["说明"] += " [3960B不支持]"
                    elif data_id == 9 and data_length >= 1:
                        switch_byte = content[0]
                        entry_result["解析值"] = f"0x{switch_byte:02X} (0b{switch_byte:08b})"
                        entry_result["B0-即装即采功能开关"] = "打开" if (switch_byte & 0x01) else "关闭"
                        entry_result["B1-万年历启动开关"] = "打开" if (switch_byte & 0x02) else "关闭"
                        entry_result["B2-低功耗使能开关"] = "打开" if (switch_byte & 0x04) else "关闭"
                        entry_result["B3-白名单启动开关"] = "打开" if (switch_byte & 0x08) else "关闭"
                        entry_result["B4~B7保留"] = f"0b{(switch_byte >> 4):04b}"
                    elif data_id == 10 and data_length >= 1:
                        entry_result["解析值"] = content[0]
                    elif data_id == 11 and data_length >= 1:
                        entry_result["解析值"] = content[0]
                    elif data_id == 15:
                        if chip_type == '3960A' and data_length >= 2:
                            entry_result["解析值"] = f"波特率{content[0]}, 校验位{content[1]}"
                        else:
                            entry_result["解析值"] = ""
                            entry_result["说明"] += " [3960B不支持]"
                    elif data_id == 16 and data_length >= 1:
                        entry_result["解析值"] = content[0]
                    elif data_id == 18 and data_length >= 2:
                        entry_result["解析值"] = f"信道index:{content[0]}, 带宽option:{content[1] & 0x0F}, 信道切换使能:{(content[1] & 0x80) >> 7}"
                    elif data_id == 19 and data_length >= 2:
                        entry_result["解析值"] = f"发送功率:{content[0]}, 调整因子:{content[1]}"
                    elif data_id == 20:
                        entry_result["解析值"] = ""
                    elif data_id == 21:
                        entry_result["解析值"] = ""
                    elif data_id == 22 and data_length >= 1:
                        if chip_type == '3960A':
                            entry_result["解析值"] = content[0]
                        else:
                            entry_result["解析值"] = ""
                            entry_result["说明"] += " [3960B不支持]"
                    elif data_id == 23 and data_length >= 1:
                        if chip_type == '3960A':
                            entry_result["解析值"] = content[0]
                        else:
                            entry_result["解析值"] = ""
                            entry_result["说明"] += " [3960B不支持]"
                    elif data_id == 24 and data_length >= 1:
                        if chip_type == '3960A':
                            entry_result["解析值"] = content[0]
                        else:
                            entry_result["解析值"] = ""
                            entry_result["说明"] += " [3960B不支持]"
                    elif data_id == 25 and data_length >= 1:
                        if chip_type == '3960A':
                            entry_result["解析值"] = content[0]
                        else:
                            entry_result["解析值"] = ""
                            entry_result["说明"] += " [3960B不支持]"
                    else:
                        entry_result["解析值"] = content.hex().upper()
                elif classified_id == 2:
                    if data_id == 4 and data_length >= 1:
                        entry_result["解析值"] = content[0]
                    elif data_id == 5:
                        entry_result["解析值"] = content.hex().upper()
                    elif data_id == 6 and data_length >= 1:
                        entry_result["解析值"] = content[0]
                    elif data_id == 7 and data_length >= 1:
                        entry_result["解析值"] = content[0]
                    elif data_id == 8 and data_length >= 1:
                        entry_result["解析值"] = content[0]
                    elif data_id == 9 and data_length >= 1:
                        entry_result["解析值"] = content[0]
                    elif data_id == 10 and data_length >= 1:
                        entry_result["解析值"] = content[0]
                    elif data_id == 20 and data_length >= 25:
                        entry_result["解析值"] = f"过零标志:{content[0]}"
                        entry_result["A相(下降沿)频率"] = f"{int.from_bytes(content[1:3], 'little') * 0.01}Hz"
                        entry_result["A相(下降沿)占空比"] = f"{int.from_bytes(content[3:5], 'little') * 0.1:.2f}%"
                        entry_result["B相(下降沿)频率"] = f"{int.from_bytes(content[5:7], 'little') * 0.01}Hz"
                        entry_result["B相(下降沿)占空比"] = f"{int.from_bytes(content[7:9], 'little') * 0.1:.2f}%"
                        entry_result["C相(下降沿)频率"] = f"{int.from_bytes(content[9:11], 'little') * 0.01}Hz"
                        entry_result["C相(下降沿)占空比"] = f"{int.from_bytes(content[11:13], 'little') * 0.1:.2f}%"
                        entry_result["A相(上升沿)频率"] = f"{int.from_bytes(content[13:15], 'little') * 0.01}Hz"
                        entry_result["A相(上升沿)占空比"] = f"{int.from_bytes(content[15:17], 'little') * 0.1:.2f}%"
                        entry_result["B相(上升沿)频率"] = f"{int.from_bytes(content[17:19], 'little') * 0.01}Hz"
                        entry_result["B相(上升沿)占空比"] = f"{int.from_bytes(content[19:21], 'little') * 0.1:.2f}%"
                        entry_result["C相(上升沿)频率"] = f"{int.from_bytes(content[21:23], 'little') * 0.01}Hz"
                        entry_result["C相(上升沿)占空比"] = f"{int.from_bytes(content[23:25], 'little') * 0.1:.2f}%"
                    elif data_id == 20 and data_length >= 1:
                        entry_result["解析值"] = content.hex().upper()
                    elif data_id == 21:
                        entry_result["解析值"] = content.hex().upper()
                    elif data_id == 23 and data_length >= 2:
                        entry_result["解析值"] = f"信号强度RSSI:{content[0]}, 信噪比SNR:{content[1]}"
                    else:
                        entry_result["解析值"] = content.hex().upper()
                elif classified_id == 3 and data_id == 1 and data_length >= 1:
                    entry_result["解析值"] = f"确认(ACK)={content[0] & 0x01}, 否认(NAK)={(content[0] >> 1) & 0x01}"
                elif classified_id == 5 and data_id == 1 and data_length >= 1:
                    entry_result["解析值"] = content[0]
                elif classified_id == 7:
                    if data_id == 1 and data_length >= 11:
                        entry_result["解析值"] = f"芯片型号:{content[0]}"
                        entry_result["Flash型号及容量"] = content[1:5].hex().upper()
                        entry_result["电容容量"] = content[5]
                        entry_result["过零电路类型"] = content[6]
                        entry_result["天线类型"] = content[7]
                        entry_result["载波功放型号"] = content[8]
                        entry_result["特征电流拓朴类型"] = content[9]
                        if data_length >= 11:
                            entry_result["无线射频开关类型"] = content[10]
                        if data_length >= 31:
                            try:
                                entry_result["硬件编码"] = content[11:31].decode('utf-8', errors='replace').rstrip('\x00')
                            except Exception:
                                entry_result["硬件编码"] = content[11:31].hex().upper()
                    elif data_id == 2 and data_length >= 3:
                        entry_result["解析值"] = f"应用省份:{content[0]}, 应用方案:{content[1]}, 模块类型:{content[2]}"
                    elif data_id == 5 and data_length >= 1:
                        entry_result["解析值"] = str(content[0])
                    elif data_id == 6 and data_length >= 1:
                        entry_result["解析值"] = str(content[0])
                    elif data_id == 7 and data_length >= 1:
                        entry_result["解析值"] = str(content[0])
                    elif data_id == 8 and data_length >= 1:
                        entry_result["解析值"] = str(content[0])
                    elif data_id == 9 and data_length >= 1:
                        entry_result["解析值"] = str(content[0])
                    elif data_id == 10 and data_length >= 1:
                        entry_result["解析值"] = str(content[0])
                    elif data_id == 20 and data_length >= 25:
                        entry_result["解析值"] = f"过零标志:{content[0]}"
                        entry_result["A相(下降沿)频率"] = f"{int.from_bytes(content[1:3], 'little') * 0.01}Hz"
                        entry_result["A相(下降沿)占空比"] = f"{int.from_bytes(content[3:5], 'little') * 0.1:.2f}%"
                        entry_result["B相(下降沿)频率"] = f"{int.from_bytes(content[5:7], 'little') * 0.01}Hz"
                        entry_result["B相(下降沿)占空比"] = f"{int.from_bytes(content[7:9], 'little') * 0.1:.2f}%"
                        entry_result["C相(下降沿)频率"] = f"{int.from_bytes(content[9:11], 'little') * 0.01}Hz"
                        entry_result["C相(下降沿)占空比"] = f"{int.from_bytes(content[11:13], 'little') * 0.1:.2f}%"
                        entry_result["A相(上升沿)频率"] = f"{int.from_bytes(content[13:15], 'little') * 0.01}Hz"
                        entry_result["A相(上升沿)占空比"] = f"{int.from_bytes(content[15:17], 'little') * 0.1:.2f}%"
                        entry_result["B相(上升沿)频率"] = f"{int.from_bytes(content[17:19], 'little') * 0.01}Hz"
                        entry_result["B相(上升沿)占空比"] = f"{int.from_bytes(content[19:21], 'little') * 0.1:.2f}%"
                        entry_result["C相(上升沿)频率"] = f"{int.from_bytes(content[21:23], 'little') * 0.01}Hz"
                        entry_result["C相(上升沿)占空比"] = f"{int.from_bytes(content[23:25], 'little') * 0.1:.2f}%"
                    elif data_id == 20 and data_length >= 1:
                        entry_result["解析值"] = content.hex().upper()
                    elif data_id == 21:
                        entry_result["解析值"] = content.hex().upper()
                    else:
                        entry_result["解析值"] = content.hex().upper()
                else:
                    entry_result["解析值"] = content.hex().upper()
            
            result["条目列表"].append(entry_result)
        
        return result
    
    @staticmethod
    def _get_f0_32_entry_name(classified_id: int, data_id: int) -> str:
        """获取 F0 32 条目的名称（基于 LME 产品相关信息生产运维接口手册 V2.4）"""
        names = {
            # === Class 0: 基本信息 ===
            (0, 0): "本分类ID所有数据ID",
            (0, 1): "外部厂商代码",
            (0, 2): "外部芯片代码",
            (0, 3): "外部版本日期",
            (0, 4): "外部版本号",
            (0, 5): "内部厂商代码",
            (0, 6): "内部芯片代码",
            (0, 7): "应用省份",
            (0, 8): "应用方案",
            (0, 9): "模块功能开关",
            (0, 11): "模块类型",
            (0, 12): "模块生产信息",
            (0, 13): "最后升级时间",
            (0, 14): "程序CRC32校验",
            (0, 15): "本地接口默认信息（CCO：生产设置波特率）",
            (0, 16): "默认HPLC频段信息",
            (0, 17): "默认HPLC参数信息",
            (0, 18): "默认HRF信道信息",
            (0, 19): "默认HRF参数信息",
            (0, 20): "以太网参数",
            (0, 21): "双模身份证书有效性",
            (0, 22): "波特率协商使能",
            (0, 23): "初始串口波特率",
            (0, 24): "协商串口波特率",
            (0, 25): "当前串口波特率",
            (0, 26): "当前通信参数",
            (0, 27): "信道使能类型",
            (0, 28): "模块组网类型",
            (0, 29): "日志串口波特率",
            (0, 30): "继电器控制及反馈",

            # === Class 1: 版本信息 ===
            (1, 0): "本分类ID所有数据ID",
            (1, 1): "编译时间",
            (1, 2): "程序总版本",
            (1, 3): "总工程版本",
            (1, 4): "boot程序版本",
            (1, 5): "芯片程序版本",
            (1, 6): "驱动层版本",
            (1, 7): "载波接口层版本",
            (1, 8): "无线PHY层版本",
            (1, 9): "载波MAC层版本",
            (1, 10): "无线MAC层版本",
            (1, 11): "网络层版本",
            (1, 12): "应用APS层版本",
            (1, 13): "应用APP层版本",
            (1, 14): "应用接口层版本",
            (1, 15): "以太网驱动版本",
            (1, 16): "USB驱动版本",
            (1, 17): "USB芯片版本",
            (1, 20): "加密程序库版本",
            (1, 21): "时钟管理库版本",
            (1, 22): "虚拟扇区VSS库版本",
            (1, 23): "台区识别库版本",
            (1, 24): "通用数据采集库版本",
            (1, 30): "深化应用库版本",

            # === Class 2: 硬件信息 ===
            (2, 0): "本分类ID所有数据ID",
            (2, 1): "芯片ID",
            (2, 2): "模块ID",
            (2, 3): "硬件型号",
            (2, 4): "芯片型号",
            (2, 5): "Flash型号及容量",
            (2, 6): "电容容量",
            (2, 7): "过零电路类型",
            (2, 8): "天线类型",
            (2, 9): "载波PA功放型号",
            (2, 10): "特征电流拓朴类型",
            (2, 11): "无线射频开关类型",
            (2, 12): "(ECU、SCU)功能模块设备ID",
            (2, 15): "模块时钟信息",
            (2, 16): "模块MAC地址",
            (2, 17): "模块资产编码",
            (2, 18): "模块备案信息",
            (2, 20): "过零检测信息",
            (2, 21): "NTB采样信息",
            (2, 22): "载波接收信息",
            (2, 23): "无线接收信息",
            (2, 24): "USB频偏信息",
            (2, 25): "无线校准信息",
            (2, 26): "温度校准信息",

            # === Class 3: 网络信息 ===
            (3, 1): "节点网络信息",
            (3, 2): "节点工作频段",
            (3, 3): "已选代理节点信息",
            (3, 4): "低电压统计参数",
            (3, 5): "代理组1信息",
            (3, 6): "代理组2信息",
            (3, 7): "代理组3信息",
            (3, 8): "代理组4信息",
            (3, 9): "代理组5信息",
            (3, 10): "代理组6信息",
            (3, 11): "代理组7信息",
            (3, 12): "代理组8信息",
            (3, 13): "代理组9信息",
            (3, 14): "代理组10信息",
            (3, 15): "当前加密模式和加密算法",
            (3, 16): "关联请求信息列表组1-4",
            (3, 17): "关联请求信息列表组5-8",
            (3, 18): "代理变更信息列表",

            # === Class 4: 运行信息 ===
            (4, 1): "复位计数",
            (4, 2): "停电计数",
            (4, 3): "复电计数",
            (4, 4): "过零计数",
            (4, 5): "主串口发送次数",
            (4, 6): "主串口接收次数",
            (4, 7): "广播校时次数",
            (4, 8): "精准校时次数",
            (4, 9): "MAC层接收HPLC帧总次数",
            (4, 10): "MAC层接收RF帧总次数",
            (4, 11): "MAC层接收HPLC信标帧次数",
            (4, 12): "MAC层接收RF信标帧次数",
            (4, 13): "MAC层接收网络帧次数",
            (4, 14): "MAC层接收应用帧次数",
            (4, 15): "接收本地广播帧次数",
            (4, 16): "接收代理广播帧次数",
            (4, 17): "作为目标接收单播帧次数",
            (4, 18): "作为代理处理转发次数",
            (4, 19): "节点离线次数",
            (4, 20): "代理变更次数",
            (4, 21): "节点发送帧总次数",
            (4, 22): "节点发送成功次数",
            (4, 23): "节点发送失败次数",
            (4, 24): "节点发送失败原因1次数",
            (4, 25): "节点发送失败原因2次数",
            (4, 26): "节点发送失败原因3次数",
            (4, 27): "节点发送失败原因4次数",
            (4, 28): "节点发送失败原因5次数",
            (4, 29): "节点发送失败原因6次数",
            (4, 30): "节点发送失败原因7次数",
            (4, 31): "节点发送失败原因8次数",
            (4, 32): "节点发送失败原因9次数",
            (4, 33): "节点发送失败原因10次数",
            (4, 34): "复位原因1次数",
            (4, 35): "复位原因6次数",
            (4, 36): "最近一次复位原因",
            (4, 37): "无线接收报文次数",
            (4, 38): "载波接收报文次数",
            (4, 39): "电表接口交互发送报文次数",
            (4, 40): "电表接口交互接受报文次数",

            # === Class 5: CCO运行信息 ===
            (5, 1): "开关信息",
            (5, 2): "本地串口当前通信参数",
            (5, 3): "以太网参数",
            (5, 4): "复位信息",
            (5, 5): "电压跌落信息",
            (5, 6): "组网完成标识",

            # === Class 7: 组合信息 ===
            (7, 0): "本分类ID所有数据ID",
            (7, 1): "硬件信息组",
            (7, 2): "软件信息组",
        }
        return names.get((classified_id, data_id), f"未知条目(类{classified_id}, ID{data_id})")

    def _parse_query_broadband_province_data(self, data: bytes) -> Dict[str, Any]:
        """解析返回查询宽带应用省份数据内容（E8 00 F0 DF）- 上行响应"""
        if len(data) < 1:
            return {
                "原始数据": data.hex().upper(),
                "长度": len(data),
                "说明": f"返回宽带应用省份，数据长度不足（期望至少1字节，实际{len(data)}字节）"
            }
        province = data[0]
        province_map = {
            0x01: "北京", 0x02: "天津", 0x03: "河北", 0x04: "山西", 0x05: "内蒙古",
            0x06: "辽宁", 0x07: "吉林", 0x08: "黑龙江", 0x09: "上海", 0x0A: "江苏",
            0x0B: "浙江", 0x0C: "安徽", 0x0D: "福建", 0x0E: "江西", 0x0F: "山东",
            0x10: "河南", 0x11: "湖北", 0x12: "湖南", 0x13: "广东", 0x14: "广西",
            0x15: "海南", 0x16: "重庆", 0x17: "四川", 0x18: "贵州", 0x19: "云南",
            0x1A: "西藏", 0x1B: "陕西", 0x1C: "甘肃", 0x1D: "青海", 0x1E: "宁夏",
            0x1F: "新疆", 0x20: "台湾", 0x21: "香港", 0x22: "澳门"
        }
        return {
            "宽带应用省份": {"原始值": f"0x{province:02X}", "十进制": province, "说明": province_map.get(province, "保留")},
        }

    # ==================== 深化应用 - 模块资产信息（1-1.md 表69~73）====================

    def _get_asset_element_name(self, element_id: int) -> str:
        """获取信息元素名称"""
        info = self.ASSET_INFO_ELEMENT.get(element_id)
        return info["名称"] if info else f"未知元素(0x{element_id:02X})"

    def _format_asset_value(self, element_id: int, raw: bytes) -> str:
        """格式化信息元素的值"""
        info = self.ASSET_INFO_ELEMENT.get(element_id)
        if not info:
            return raw.hex().upper()
        fmt = info["格式"]
        if fmt == "ASCII":
            try:
                return raw[::-1].decode('ascii')
            except Exception:
                return raw.hex().upper()
        elif fmt == "BCD":
            return raw[::-1].hex().upper()
        elif fmt == "YYMMDD":
            if len(raw) >= 3:
                r = raw[0:3][::-1]
                return f"20{self._bcd_to_str(r[0])}-{self._bcd_to_str(r[1])}-{self._bcd_to_str(r[2])}"
            return raw.hex().upper()
        elif fmt == "BIN":
            if element_id == 0x08 and all(b == 0xFF for b in raw):
                return raw.hex().upper() + "（不支持或读取错误）"
            return raw.hex().upper()
        return raw.hex().upper()

    def _parse_query_asset_info_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询模块资产信息（E8 03 03 13）- 下行

        格式：节点地址(6B) + 信息列表元素数量n(1B) + 信息元素ID1(1B) ... IDn(1B)
        """
        if len(data) < 7:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        addr = data[0:6]
        result = {
            "节点地址": {"原始值": addr.hex().upper(), "解析值": addr[::-1].hex().upper()}
        }
        elem_count = data[6]
        ids = []
        for i in range(elem_count):
            pos = 7 + i
            if pos >= len(data):
                break
            eid = data[pos]
            ids.append({
                "条目名称": self._get_asset_element_name(eid),
                "原始值": f"0x{eid:02X}",
                "解析值": "-",
                "说明": f"信息元素ID=0x{eid:02X}"
            })
        result["信息列表元素数量"] = {"原始值": f"0x{elem_count:02X}", "十进制": elem_count}
        result["信息元素列表"] = ids
        return result

    def _parse_return_asset_info_data(self, data: bytes) -> Dict[str, Any]:
        """解析返回查询模块资产信息（E8 04 03 13）- 上行

        格式：节点地址(6B) + [信息元素ID(1B) + 长度(1B) + 数据(变长)] * n
        """
        if len(data) < 6:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        addr = data[0:6]
        result = {
            "节点地址": {"原始值": addr.hex().upper(), "解析值": addr[::-1].hex().upper()}
        }
        elements = []
        pos = 6
        idx = 0
        while pos + 2 <= len(data):
            eid = data[pos]
            length = data[pos + 1]
            pos += 2
            if pos + length > len(data):
                raw = data[pos:]
                pos = len(data)
            else:
                raw = data[pos:pos + length]
                pos += length
            elements.append({
                "条目名称": self._get_asset_element_name(eid),
                "原始值": raw.hex().upper(),
                "解析值": self._format_asset_value(eid, raw),
                "说明": f"信息元素ID=0x{eid:02X}, 数据长度={length}"
            })
            idx += 1
        result["信息元素列表"] = elements
        return result

    def _parse_batch_query_asset_info_data(self, data: bytes) -> Dict[str, Any]:
        """解析批量查询模块资产信息（E8 03 03 14）- 下行

        格式：节点起始序号m(2B) + 节点数量n(1B) + 信息元素ID(1B)
        """
        if len(data) < 4:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        eid = data[3]
        return {
            "节点起始序号": {"原始值": data[0:2].hex().upper(), "十进制": int.from_bytes(data[0:2], 'little')},
            "节点数量": {"原始值": f"0x{data[2]:02X}", "十进制": data[2]},
            "信息元素ID": {"原始值": f"0x{eid:02X}", "名称": self._get_asset_element_name(eid)}
        }

    def _parse_batch_return_asset_info_data(self, data: bytes) -> Dict[str, Any]:
        """解析批量返回查询模块资产信息（E8 04 03 14）- 上行

        格式：本次应答从节点数量n(1B) + 信息元素ID(1B)
              + [从节点地址(6B) + 信息元素数据(变长，长度由元素ID确定)] * n
        """
        if len(data) < 2:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        node_count = data[0]
        eid = data[1]
        elem_info = self.ASSET_INFO_ELEMENT.get(eid)
        elem_len = elem_info["字节数"] if elem_info else 0

        result = {
            "本次应答从节点数量": {"原始值": f"0x{node_count:02X}", "十进制": node_count},
            "信息元素ID": {"原始值": f"0x{eid:02X}", "名称": self._get_asset_element_name(eid)}
        }
        nodes = []
        pos = 2
        for i in range(node_count):
            if pos + 6 > len(data):
                break
            addr = data[pos:pos + 6]
            pos += 6
            if elem_len > 0 and pos + elem_len <= len(data):
                raw = data[pos:pos + elem_len]
                pos += elem_len
            else:
                raw = data[pos:]
                pos = len(data)
            nodes.append({
                "序号": i + 1,
                "从节点地址": {"原始值": addr.hex().upper(), "解析值": addr[::-1].hex().upper()},
                "数据值": self._format_asset_value(eid, raw),
                "原始值": raw.hex().upper()
            })
        result["从节点列表"] = nodes
        return result

    # ==================== 深化应用 - 台区识别（1-1.md）====================

    def _parse_query_region_status_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询台区识别状态（E8 03 03 10）- 下行查询，无数据"""
        return {"说明": "查询命令，无数据内容"}

    def _parse_return_region_status_data(self, data: bytes) -> Dict[str, Any]:
        """解析返回查询台区识别状态（E8 04 03 10）

        格式：台区识别状态(1B) + 剩余时长(2B) + 保留(1B)
        """
        if len(data) < 4:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        status = data[0]
        remain = int.from_bytes(data[1:3], 'little')
        status_desc = "识别中" if status == 1 else "未识别或识别完成或识别停止"
        remain_desc = "无效(0xFF)" if status == 0 and remain == 0xFFFF else f"{remain}分钟"
        result = {
            "台区识别状态": {"原始值": f"0x{status:02X}", "十进制": status, "说明": status_desc},
            "剩余时长": {"原始值": data[1:3].hex().upper(), "十进制": remain, "说明": remain_desc}
        }
        if len(data) > 3:
            result["保留"] = f"0x{data[3]:02X}"
        return result

    def _parse_start_region_identify_data(self, data: bytes) -> Dict[str, Any]:
        """解析启动台区识别（E8 02 04 80）

        格式：台区特征发送时长(2B) + 保留(1B)
        """
        if len(data) < 2:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        duration = int.from_bytes(data[0:2], 'little')
        duration_desc = "1440分钟" if duration == 0 else f"{duration}分钟"
        result = {
            "台区特征发送时长": {"原始值": data[0:2].hex().upper(), "十进制": duration, "说明": duration_desc}
        }
        if len(data) > 2:
            result["保留"] = f"0x{data[2]:02X}"
        return result

    def _parse_stop_region_identify_data(self, data: bytes) -> Dict[str, Any]:
        """解析停止台区识别（E8 02 04 81）- 无数据"""
        return {"说明": "停止台区识别命令，无数据内容"}

    def _parse_report_other_region_node_data(self, data: bytes) -> Dict[str, Any]:
        """解析上报非本台区从节点信息（E8 05 05 80）

        格式：从节点地址(6B) + 从节点设备类型(1B) + 采集器下接电表数量n(1B)
              + 应属台区主节点地址(6B) + 保留(2B)
              + [电表地址(6B)] * n（仅采集器类型时有效）
        """
        if len(data) < 16:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        node_addr = data[0:6]
        device_type = data[6]
        meter_count = data[7]
        region_addr = data[8:14]
        device_type_desc = "采集器" if device_type == 0x00 else "电表" if device_type == 0x01 else f"未知(0x{device_type:02X})"

        result = {
            "从节点地址": {"原始值": node_addr.hex().upper(), "解析值": node_addr[::-1].hex().upper()},
            "从节点设备类型": {"原始值": f"0x{device_type:02X}", "说明": device_type_desc},
            "采集器下接电表数量": {"原始值": f"0x{meter_count:02X}", "十进制": meter_count},
            "应属台区主节点地址": {"原始值": region_addr.hex().upper(), "解析值": region_addr[::-1].hex().upper()}
        }
        if len(data) >= 16:
            result["保留"] = data[14:16].hex().upper()

        # 当设备类型为采集器(0x00)时，解析电表地址列表
        pos = 16
        if device_type == 0x00 and meter_count > 0:
            meters = []
            for i in range(meter_count):
                if pos + 6 > len(data):
                    break
                addr = data[pos:pos+6]
                meters.append({
                    "序号": i + 1,
                    "电表地址": {"原始值": addr.hex().upper(), "解析值": addr[::-1].hex().upper()}
                })
                pos += 6
            result["电表地址列表"] = meters

        if pos < len(data):
            result["剩余数据"] = data[pos:].hex().upper()
        return result

    # ==================== 深化应用 - 交采数据（1-1.md）====================

    def _parse_request_acquisition_data(self, data: bytes) -> Dict[str, Any]:
        """解析请求交采数据（E8 03 06 02）

        格式：数据项类型(1B) + 交采数据项标识(4B) + 采集周期(1B) + 采集数量(1B)
        """
        if len(data) < 7:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        data_type = data[0]
        type_desc = "DL/T645-2007数据项标识" if data_type == 1 else f"保留({data_type})"
        return {
            "数据项类型": {"原始值": f"0x{data_type:02X}", "说明": type_desc},
            "交采数据项标识": {"原始值": data[1:5].hex().upper()},
            "采集周期": {"原始值": f"0x{data[5]:02X}", "十进制": data[5], "单位": "秒"},
            "采集数量": {"原始值": f"0x{data[6]:02X}", "十进制": data[6]}
        }

    def _parse_return_acquisition_data(self, data: bytes) -> Dict[str, Any]:
        """解析返回请求交采数据（E8 04 06 02）

        格式：数据项类型(1B) + 交采数据项标识(4B) + 交采数据项内容(NB)
        """
        if len(data) < 5:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        data_type = data[0]
        type_desc = "DL/T645-2007数据项标识" if data_type == 1 else f"保留({data_type})"
        result = {
            "数据项类型": {"原始值": f"0x{data_type:02X}", "说明": type_desc},
            "交采数据项标识": {"原始值": data[1:5].hex().upper()}
        }
        if len(data) > 5:
            result["交采数据项内容"] = data[5:].hex().upper()
        return result

    # ==================== 深化应用 - 返回相位信息（1-1.md 表37/39/40）====================

    def _parse_phase_info(self, phase_bytes: bytes) -> Dict[str, Any]:
        """解析扩展的2字节相位信息（1-1.md 表40）

        字节1: 相序类型(D7-D5) + 相线特征(D4-D3) + 相线标识(D2-D1-D0)
        字节2: 模块类型(D7-D6) + 保留(D5-D3) + 规约类型(D2-D1-D0)
        """
        if len(phase_bytes) < 2:
            return {"原始值": phase_bytes.hex().upper(), "说明": "数据不足"}

        b1 = phase_bytes[0]
        b2 = phase_bytes[1]

        # 字节1解析
        phase_seq = (b1 >> 5) & 0x07
        phase_seq_map = {
            0: "三相表ABC(正常相序)", 1: "三相表ACB(逆相序)",
            2: "三相表BAC(逆相序)", 3: "三相表BCA(逆相序)",
            4: "三相表CAB(逆相序)", 5: "三相表CBA(逆相序)",
            6: "零火反接", 7: "保留"
        }
        line_feature = (b1 >> 3) & 0x03
        line_feature_map = {0: "支持相线识别", 1: "不支持相线识别", 2: "相线不确定"}
        line_flag = b1 & 0x07
        phases = []
        if line_flag & 0x01: phases.append("A相")
        if line_flag & 0x02: phases.append("B相")
        if line_flag & 0x04: phases.append("C相")
        line_flag_desc = ",".join(phases) if phases else "无"

        # 字节2解析
        # 合并 PLUZ 技术规范 + 深化应用技术手册(1-1.md) 定义
        module_type = (b2 >> 6) & 0x03
        module_type_map = {
            0: "采集器", 1: "单相表", 2: "三相表", 3: "采集器下接电能表"
        }
        proto_type = b2 & 0x07
        proto_type_map = {
            0: "未知规约", 1: "DLT/645-1997", 2: "DLT/645-2007",
            3: "CJ/T188", 4: "DLMS规约"
        }

        return {
            "原始值": phase_bytes.hex().upper(),
            "相序类型": phase_seq_map.get(phase_seq, f"保留({phase_seq})"),
            "相线特征": line_feature_map.get(line_feature, f"保留({line_feature})"),
            "相线标识": line_flag_desc,
            "模块类型": module_type_map.get(module_type, f"保留({module_type})"),
            "规约类型": proto_type_map.get(proto_type, f"保留({proto_type})")
        }

    def _parse_return_slave_phase_data(self, data: bytes) -> Dict[str, Any]:
        """解析返回查询从节点相位信息（E8 04 03 0C）- 1-1.md 表37

        格式：本次应答从节点数量n(1B) + [从节点地址(6B) + 相位信息(2B)] * n
        """
        if len(data) < 1:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        node_count = data[0]
        result = {
            "本次应答的从节点数量": {"原始值": f"0x{node_count:02X}", "十进制": node_count},
            "从节点列表": []
        }
        pos = 1
        for i in range(node_count):
            if pos + 8 > len(data):
                break
            addr_raw = data[pos:pos+6].hex().upper()
            addr_parsed = data[pos:pos+6][::-1].hex().upper()
            phase = self._parse_phase_info(data[pos+6:pos+8])
            result["从节点列表"].append({
                "序号": i + 1,
                "从节点地址": {"原始值": addr_raw, "解析值": addr_parsed},
                "相位信息": phase
            })
            pos += 8
        return result

    def _parse_return_batch_phase_data(self, data: bytes) -> Dict[str, Any]:
        """解析返回批量查询从节点相位信息（E8 04 03 0D）- 1-1.md 表39

        格式：从节点总数量(2B) + 本次应答从节点数量n(1B)
              + [从节点地址(6B) + 相位信息(2B)] * n
        """
        if len(data) < 3:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        total = int.from_bytes(data[0:2], 'little')
        node_count = data[2]
        result = {
            "从节点总数量": {"原始值": data[0:2].hex().upper(), "十进制": total},
            "本次应答的从节点数量": {"原始值": f"0x{node_count:02X}", "十进制": node_count},
            "从节点列表": []
        }
        pos = 3
        for i in range(node_count):
            if pos + 8 > len(data):
                break
            addr_raw = data[pos:pos+6].hex().upper()
            addr_parsed = data[pos:pos+6][::-1].hex().upper()
            phase = self._parse_phase_info(data[pos+6:pos+8])
            result["从节点列表"].append({
                "序号": i + 1,
                "从节点地址": {"原始值": addr_raw, "解析值": addr_parsed},
                "相位信息": phase
            })
            pos += 8
        return result

    # ==================== 深化应用 - 批量查询厂商代码和版本信息（1-1.md）====================

    def _parse_batch_query_vendor_info_data(self, data: bytes) -> Dict[str, Any]:
        """解析批量查询厂商代码和版本信息（E8 03 03 12）- 下行

        格式：节点起始序号m(2B) + 节点数量n(1B)
        """
        if len(data) < 3:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        return {
            "节点起始序号": {"原始值": data[0:2].hex().upper(), "十进制": int.from_bytes(data[0:2], 'little')},
            "节点数量": {"原始值": f"0x{data[2]:02X}", "十进制": data[2]}
        }

    def _parse_batch_return_vendor_info_data(self, data: bytes) -> Dict[str, Any]:
        """解析批量返回查询厂商代码和版本信息（E8 04 03 12）- 上行

        格式：节点总数量m(2B) + 本次应答从节点数量n(1B)
              + [节点地址(6B) + 节点信息(9B: 厂商代码2B + 芯片代码2B + 版本时间3B + 版本号2B)] * n
        """
        if len(data) < 3:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        total = int.from_bytes(data[0:2], 'little')
        node_count = data[2]
        result = {
            "节点总数量": {"原始值": data[0:2].hex().upper(), "十进制": total},
            "本次应答的从节点数量": {"原始值": f"0x{node_count:02X}", "十进制": node_count},
            "节点列表": []
        }
        pos = 3
        for i in range(node_count):
            if pos + 15 > len(data):
                break
            addr_raw = data[pos:pos+6].hex().upper()
            addr_parsed = data[pos:pos+6][::-1].hex().upper()
            info = data[pos+6:pos+15]
            vendor_info = {"原始值": info.hex().upper()}
            try:
                # ASCII字段按小端序解析：低字节在前，解析时反转；BCD日期字段按自然序YYMMDD解析
                vendor_info["厂商代码"] = {
                    "原始值": info[0:2].hex().upper(),
                    "解析值": info[0:2][::-1].decode('ascii')
                }
                vendor_info["芯片代码"] = {
                    "原始值": info[2:4].hex().upper(),
                    "解析值": info[2:4][::-1].decode('ascii')
                }
                vdate = info[4:7][::-1]
                vendor_info["版本时间"] = {
                    "原始值": info[4:7].hex().upper(),
                    "解析值": f"20{self._bcd_to_str(vdate[0])}-{self._bcd_to_str(vdate[1])}-{self._bcd_to_str(vdate[2])}"
                }
                ver = info[7:9][::-1]
                vendor_info["版本号"] = {
                    "原始值": info[7:9].hex().upper(),
                    "解析值": self._bcd_to_str(ver[0]) + self._bcd_to_str(ver[1])
                }
            except Exception:
                pass
            result["节点列表"].append({
                "序号": i + 1,
                "节点地址": {"原始值": addr_raw, "解析值": addr_parsed},
                "节点信息": vendor_info
            })
            pos += 15
        return result

    # ==================== PLUZ扩展解析方法 ====================

    def _parse_refuse_report_enable_data(self, data: bytes) -> Dict[str, Any]:
        """解析允许/禁止拒绝从节点信息上报使能（E8 00 03 6C / E8 02 04 6C）
        0：禁止；1：允许
        """
        if len(data) < 1:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        enable = data[0]
        desc = {0: "禁止拒绝从节点信息上报", 1: "允许拒绝从节点信息上报"}.get(enable, f"保留({enable})")
        return {
            "拒绝从节点信息上报使能": {
                "原始值": f"0x{enable:02X}",
                "十进制": enable,
                "说明": desc
            }
        }

    def _parse_simple_bin1_data(self, data: bytes) -> Dict[str, Any]:
        """解析1字节BIN数据的通用方法（用于最大网络级数、并发数等）"""
        if len(data) < 1:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        return {
            "数据值": {
                "原始值": f"0x{data[0]:02X}",
                "十进制": data[0]
            }
        }

    def _parse_network_success_rate_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询台区组网成功率（E8 00 03 97）
        模块上报扩大100倍，如组网成功率为100%，上报信息为10000
        """
        if len(data) < 2:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        value = int.from_bytes(data[0:2], 'little')
        actual_rate = value / 100.0
        return {
            "组网成功率": {
                "原始值": data[0:2].hex().upper(),
                "十进制": value,
                "说明": f"{actual_rate:.2f}%（模块上报扩大100倍）"
            }
        }

    def _parse_simple_bin2_data(self, data: bytes) -> Dict[str, Any]:
        """解析2字节BIN数据的通用方法（用于最大网络规模、并发数等）"""
        if len(data) < 2:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        value = int.from_bytes(data[0:2], 'little')
        return {
            "数据值": {
                "原始值": data[0:2].hex().upper(),
                "十进制": value
            }
        }

    def _parse_return_slave_realtime_info_data(self, data: bytes) -> Dict[str, Any]:
        """解析返回查询从节点实时信息（E8 04 03 61）- 上行

        格式：从节点地址(6B) + 节点运行时间(4B) + 上行通信成功率(1B) + 下行通信成功率(1B)
              + 邻居网络总数(1B) + [邻居网络标识号(1B) + CCO地址(6B) + HPLC通信质量(1B)] * n
        """
        if len(data) < 13:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        pos = 0
        addr = data[pos:pos+6][::-1].hex().upper()
        pos += 6
        runtime = int.from_bytes(data[pos:pos+4], 'little')
        pos += 4
        up_rate = data[pos]
        pos += 1
        down_rate = data[pos]
        pos += 1
        neighbor_count = data[pos]
        pos += 1

        result = {
            "从节点地址": {"原始值": data[0:6].hex().upper(), "解析值": addr},
            "节点运行时间": {"原始值": data[6:10].hex().upper(), "十进制": runtime, "单位": "秒"},
            "上行通信成功率": {"原始值": f"0x{up_rate:02X}", "十进制": up_rate},
            "下行通信成功率": {"原始值": f"0x{down_rate:02X}", "十进制": down_rate},
            "邻居网络总数": {"原始值": f"0x{neighbor_count:02X}", "十进制": neighbor_count},
            "邻居网络列表": []
        }
        for i in range(neighbor_count):
            if pos + 8 > len(data):
                break
            snid = data[pos]
            cco_addr = data[pos+1:pos+7][::-1].hex().upper()
            hplc_quality = data[pos+7]
            result["邻居网络列表"].append({
                "序号": i + 1,
                "网络标识号": {"原始值": f"0x{snid:02X}", "十进制": snid},
                "CCO地址": {"原始值": data[pos+1:pos+7].hex().upper(), "解析值": cco_addr},
                "HPLC通信质量": {"原始值": f"0x{hplc_quality:02X}", "十进制": hplc_quality}
            })
            pos += 8
        return result

    def _parse_return_device_online_status_data(self, data: bytes) -> Dict[str, Any]:
        """解析返回查询设备在线状态（E8 04 03 64）- 上行"""
        if len(data) < 3:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        total = int.from_bytes(data[0:2], 'little')
        node_count = data[2]
        result = {
            "入网节点总数量": {"原始值": data[0:2].hex().upper(), "十进制": total},
            "本次应答的节点数量": {"原始值": f"0x{node_count:02X}", "十进制": node_count},
            "节点列表": []
        }
        pos = 3
        for i in range(node_count):
            if pos + 6 > len(data):
                break
            result["节点列表"].append({
                "序号": i,
                "节点地址": {"原始值": data[pos:pos+6].hex().upper(), "解析值": data[pos:pos+6][::-1].hex().upper()}
            })
            pos += 6
        return result

    def _parse_return_network_topology_data(self, data: bytes) -> Dict[str, Any]:
        """解析返回查询网络拓扑信息（E8 04 03 65）- 上行"""
        if len(data) < 5:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        total = int.from_bytes(data[0:2], 'little')
        start_seq = int.from_bytes(data[2:4], 'little')
        node_count = data[4]
        result = {
            "节点总数量": {"原始值": data[0:2].hex().upper(), "十进制": total},
            "节点起始序号": {"原始值": data[2:4].hex().upper(), "十进制": start_seq},
            "本次应答的节点数量": {"原始值": f"0x{node_count:02X}", "十进制": node_count},
            "节点列表": []
        }
        pos = 5
        for i in range(node_count):
            if pos + 19 > len(data):
                break
            addr = data[pos:pos+6][::-1].hex().upper()
            # 拓扑信息: 节点标识(2B) + 代理节点标识(2B) + 入网时间(4B) + 代理变更次数(2B)
            # + 离线次数(2B) + 节点信息(1B) = 13B
            topo = data[pos+6:pos+19]
            node_id = int.from_bytes(topo[0:2], 'little')
            proxy_id = int.from_bytes(topo[2:4], 'little')
            join_time = int.from_bytes(topo[4:8], 'little')
            proxy_changes = int.from_bytes(topo[8:10], 'little')
            offline_count = int.from_bytes(topo[10:12], 'little')
            node_info = topo[12]
            node_layer = node_info & 0x0F
            node_role = (node_info >> 4) & 0x07
            node_channel = (node_info >> 7) & 0x01
            role_map = {0: "无效", 1: "末梢节点(STA)", 2: "代理节点(PCO)", 4: "主节点(CCO)"}
            channel_map = {0: "载波", 1: "无线"}
            result["节点列表"].append({
                "序号": start_seq + i,
                "节点地址": {"原始值": data[pos:pos+6].hex().upper(), "解析值": addr},
                "代理节点标识": {"原始值": topo[2:4].hex().upper(), "十进制": proxy_id},
                "入网时间": {"原始值": topo[4:8].hex().upper(), "十进制": join_time, "单位": "秒"},
                "代理变更次数": {"原始值": topo[8:10].hex().upper(), "十进制": proxy_changes},
                "离线次数": {"原始值": topo[10:12].hex().upper(), "十进制": offline_count},
                "节点层级": node_layer,
                "节点角色": role_map.get(node_role, f"未知({node_role})"),
                "通信信道": channel_map.get(node_channel, f"未知({node_channel})")
            })
            pos += 19
        return result

    def _parse_return_slave_detail_info_data(self, data: bytes) -> Dict[str, Any]:
        """解析返回查询指定从节点信息（E8 04 03 6E）- 上行"""
        if len(data) < 7:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        addr = data[0:6][::-1].hex().upper()
        result = {
            "从节点地址": {"原始值": data[0:6].hex().upper(), "解析值": addr}
        }
        pos = 6
        if pos < len(data):
            result["相位"] = {"原始值": f"0x{data[pos]:02X}", "十进制": data[pos]}
            pos += 1
        if pos < len(data):
            network_status = data[pos]
            result["网络状态"] = {"原始值": f"0x{network_status:02X}", "说明": "入网" if network_status == 1 else "离网"}
            pos += 1
        if pos < len(data):
            result["载波通道接收质量"] = {"原始值": f"0x{data[pos]:02X}", "十进制": data[pos]}
            pos += 1
        if pos < len(data):
            result["无线通道接收质量"] = {"原始值": f"0x{data[pos]:02X}", "十进制": data[pos]}
            pos += 1
        if pos < len(data):
            reboot_reason = data[pos]
            reason_map = {0: "正常启动", 1: "断电重启", 2: "看门狗复位", 3: "程序异常复位"}
            result["系统启动原因"] = {"原始值": f"0x{reboot_reason:02X}", "说明": reason_map.get(reboot_reason, f"未知({reboot_reason})")}
            pos += 1
        if pos + 6 <= len(data):
            mid = data[pos:pos+6]
            result["节点模块ID"] = {"原始值": mid.hex().upper(), "解析值": mid[::-1].hex().upper()}
            pos += 6
        if pos < len(data):
            result["入网次数"] = {"原始值": f"0x{data[pos]:02X}", "十进制": data[pos]}
            pos += 1
        if pos < len(data):
            result["代理变更次数"] = {"原始值": f"0x{data[pos]:02X}", "十进制": data[pos]}
            pos += 1
        return result

    def _parse_return_master_node_runtime_info_data(self, data: bytes) -> Dict[str, Any]:
        """解析返回查询主节点运行信息（E8 00 03 6F）- 上行"""
        if len(data) < 4:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        pos = 0
        result = {
            "累计运行时间": {"原始值": data[0:4].hex().upper(), "十进制": int.from_bytes(data[0:4], 'little'), "单位": "秒"}
        }
        pos += 4
        if pos + 11 <= len(data):
            result["节点模块ID"] = {"原始值": data[pos:pos+11].hex().upper()}
            pos += 11
        if pos + 6 <= len(data):
            result["发现站点数最大的站点"] = {"原始值": data[pos:pos+6][::-1].hex().upper()}
            pos += 6
        if pos + 2 <= len(data):
            result["最大的发现站点数"] = {"原始值": data[pos:pos+2].hex().upper(), "十进制": int.from_bytes(data[pos:pos+2], 'little')}
            pos += 2
        if pos < len(data):
            reboot_reason = data[pos]
            reason_map = {0: "正常启动", 1: "断电重启", 2: "看门狗复位", 3: "程序异常复位"}
            result["系统启动原因"] = {"原始值": f"0x{reboot_reason:02X}", "说明": reason_map.get(reboot_reason, f"未知({reboot_reason})")}
            pos += 1
        if pos < len(data):
            result["本地邻居网络个数"] = {"原始值": f"0x{data[pos]:02X}", "十进制": data[pos]}
            pos += 1
        # 邻居网络列表
        neighbor_list = []
        while pos + 8 <= len(data):
            snid = data[pos]
            cco_addr = data[pos+1:pos+7][::-1].hex().upper()
            hplc_quality = data[pos+7]
            neighbor_list.append({
                "网络标识号": {"原始值": f"0x{snid:02X}", "十进制": snid},
                "CCO地址": {"原始值": data[pos+1:pos+7].hex().upper(), "解析值": cco_addr},
                "HPLC通信质量": {"原始值": f"0x{hplc_quality:02X}", "十进制": hplc_quality}
            })
            pos += 8
        if neighbor_list:
            result["邻居网络列表"] = neighbor_list
        return result

    def _parse_return_node_selfcheck_data(self, data: bytes) -> Dict[str, Any]:
        """解析返回查询节点自检结果（E8 04 03 70）- 上行"""
        if len(data) < 4:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        pos = 0
        result = {}
        zero_cross = data[pos]
        zero_map = {0: "未知", 1: "支持过零(单相)/ABC(三相)", 2: "三相相序错误", 3: "存在断相", 4: "存在相同相位"}
        result["过零自检结果"] = {"原始值": f"0x{zero_cross:02X}", "说明": zero_map.get(zero_cross, f"保留({zero_cross})")}
        pos += 1
        result["串口/485不通状态"] = {"原始值": f"0x{data[pos]:02X}", "说明": {0: "正常", 1: "历史上出现过不通", 2: "目前不通"}.get(data[pos], f"未知({data[pos]})")}
        pos += 1
        offline_reason = data[pos]
        reason_map = {0: "未知", 1: "组网序列号变化", 2: "2个路由周期收不到信标帧", 3: "与代理节点连续四个路由周期通信成功率为0", 4: "站点所在层级超过15级",
                      5: "收到离线指示"}
        if 0x80 <= offline_reason <= 0xEF:
            reason_str = "厂家自定义"
        elif 0xF0 <= offline_reason <= 0xFF:
            reason_str = "保留"
        else:
            reason_str = reason_map.get(offline_reason, f"保留({offline_reason})")
        result["上次离网原因"] = {"原始值": f"0x{offline_reason:02X}", "说明": reason_str}
        pos += 1
        reset_reason = data[pos]
        reset_map = {0: "掉电复位", 1: "复位引脚复位", 2: "升级完成复位", 3: "CCO控制从节点重启"}
        if 0x80 <= reset_reason <= 0xEF:
            reset_str = "厂家自定义"
        elif 0xF0 <= reset_reason <= 0xFF:
            reset_str = "保留"
        else:
            reset_str = reset_map.get(reset_reason, f"保留({reset_reason})")
        result["复位原因"] = {"原始值": f"0x{reset_reason:02X}", "说明": reset_str}
        return result

    def _parse_return_run_params_data(self, data: bytes) -> Dict[str, Any]:
        """解析返回查询运行参数信息（E8 04 03 74）- 上行"""
        if len(data) < 7:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        addr = data[0:6][::-1].hex().upper()
        pos = 6
        result = {
            "节点地址": {"原始值": data[0:6].hex().upper(), "解析值": addr}
        }
        if pos >= len(data):
            return result
        param_count = data[pos]
        result["运行参数总数"] = {"原始值": f"0x{param_count:02X}", "十进制": param_count}
        pos += 1

        RUN_PARAM_MAP = {
            0x01: ("从节点RF发送功率", 1),
            0x02: ("从节点PLC发送功率", 1),
            0x03: ("异常离网锁定时间", 2),
            0x04: ("RF通道控制开关", 1),
        }
        
        # 参数值说明映射
        PARAM_VALUE_DESC = {
            0x01: {0: "自动", 1: "功率等级1", 2: "功率等级2", 3: "功率等级3", 4: "功率等级4"},
            0x02: {0: "自动", 1: "功率等级1", 2: "功率等级2", 3: "功率等级3", 4: "功率等级4"},
            0x03: None,  # 时间值，直接使用数值
            0x04: {0: "关闭", 1: "开启"},
        }
        
        for i in range(param_count):
            if pos + 2 > len(data):
                break
            param_id = data[pos]
            pos += 1
            param_info = RUN_PARAM_MAP.get(param_id, (f"未知参数(0x{param_id:02X})", 1))
            param_name, param_len = param_info
            
            # 检查是否有数据长度字段
            if pos >= len(data):
                break
            actual_len = data[pos]
            pos += 1
            param_data = data[pos:pos+actual_len] if pos + actual_len <= len(data) else data[pos:]
            
            # 提前计算参数值，用于参数组的汇总信息
            param_int_val = 0
            if param_data:
                param_int_val = int.from_bytes(param_data, 'little')
            
            # 创建参数组，包含参数ID、长度、值三个子字段
            param_group = {}
            
            # 参数组的汇总信息（用于在表格中显示为一行）
            param_group["原始值"] = param_data.hex(' ').upper() if param_data else "-"
            param_group["解析值"] = f"{param_name}: {param_int_val}" if param_data else "-"
            param_group["说明"] = f"参数ID=0x{param_id:02X}"
            
            # 参数ID
            param_group["参数ID"] = {
                "原始值": f"0x{param_id:02X}",
                "解析值": f"{param_id:02X}",
                "说明": param_name
            }
            
            # 参数值长度
            param_group["参数值长度"] = {
                "原始值": f"0x{actual_len:02X}",
                "解析值": str(actual_len),
                "说明": f"长度{actual_len}字节"
            }
            
            # 参数值
            if param_data:
                # 尝试解析数值（小端序）
                param_int_val = int.from_bytes(param_data, 'little')
                param_hex = param_data.hex(' ').upper()
                
                # 获取参数值说明
                value_desc = None
                if param_id in PARAM_VALUE_DESC and PARAM_VALUE_DESC[param_id]:
                    value_desc = PARAM_VALUE_DESC[param_id].get(param_int_val, f"未知值({param_int_val})")
                elif param_id == 0x03:
                    value_desc = f"默认30分钟" if param_int_val == 30 else f"{param_int_val}分钟"
                
                desc = value_desc if value_desc else f"{param_int_val}"
                
                param_group["参数值"] = {
                    "原始值": param_hex,
                    "解析值": str(param_int_val),
                    "说明": desc
                }
            else:
                param_group["参数值"] = {
                    "原始值": "-",
                    "解析值": "-",
                    "说明": "无数据"
                }
            
            # 将参数组添加到结果中（使用带序号的键名）
            param_key = f"参数{i+1}"
            result[param_key] = param_group
            
            pos += actual_len
        return result

    def _parse_set_run_params_data(self, data: bytes) -> Dict[str, Any]:
        """解析配置运行参数（E8 02 04 74）"""
        if len(data) < 7:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        addr = data[0:6][::-1].hex().upper()
        pos = 6
        result = {
            "站点MAC地址": {"原始值": data[0:6].hex().upper(), "解析值": addr}
        }
        if pos >= len(data):
            return result
        param_count = data[pos]
        result["配置参数总数"] = {"原始值": f"0x{param_count:02X}", "十进制": param_count}
        pos += 1

        RUN_PARAM_MAP = {
            0x01: ("从节点RF发送功率", 1),
            0x02: ("从节点PLC发送功率", 1),
            0x03: ("异常离网锁定时间", 2),
            0x04: ("RF通道控制开关", 1),
        }
        
        # 参数值说明映射
        PARAM_VALUE_DESC = {
            0x01: {0: "自动", 1: "功率等级1", 2: "功率等级2", 3: "功率等级3", 4: "功率等级4"},
            0x02: {0: "自动", 1: "功率等级1", 2: "功率等级2", 3: "功率等级3", 4: "功率等级4"},
            0x03: None,  # 时间值，直接使用数值
            0x04: {0: "关闭", 1: "开启"},
        }
        
        for i in range(param_count):
            if pos + 2 > len(data):
                break
            param_id = data[pos]
            pos += 1
            actual_len = data[pos]
            pos += 1
            param_info = RUN_PARAM_MAP.get(param_id, (f"未知参数(0x{param_id:02X})", 1))
            param_name, param_len = param_info
            param_data = data[pos:pos+actual_len] if pos + actual_len <= len(data) else data[pos:]
            
            # 提前计算参数值，用于参数组的汇总信息
            param_int_val = 0
            if param_data:
                param_int_val = int.from_bytes(param_data, 'little')
            
            # 创建参数组，包含参数ID、长度、值三个子字段
            param_group = {}
            
            # 参数组的汇总信息（用于在表格中显示为一行）
            param_group["原始值"] = param_data.hex(' ').upper() if param_data else "-"
            param_group["解析值"] = f"{param_name}: {param_int_val}" if param_data else "-"
            param_group["说明"] = f"参数ID=0x{param_id:02X}"
            
            # 参数ID
            param_group["参数ID"] = {
                "原始值": f"0x{param_id:02X}",
                "解析值": f"{param_id:02X}",
                "说明": param_name
            }
            
            # 参数值长度
            param_group["参数值长度"] = {
                "原始值": f"0x{actual_len:02X}",
                "解析值": str(actual_len),
                "说明": f"长度{actual_len}字节"
            }
            
            # 参数值
            if param_data:
                # 尝试解析数值（小端序）
                param_hex = param_data.hex(' ').upper()
                
                # 获取参数值说明
                value_desc = None
                if param_id in PARAM_VALUE_DESC and PARAM_VALUE_DESC[param_id]:
                    value_desc = PARAM_VALUE_DESC[param_id].get(param_int_val, f"未知值({param_int_val})")
                elif param_id == 0x03:
                    value_desc = f"默认30分钟" if param_int_val == 30 else f"{param_int_val}分钟"
                
                desc = value_desc if value_desc else f"{param_int_val}"
                
                param_group["参数值"] = {
                    "原始值": param_hex,
                    "解析值": str(param_int_val),
                    "说明": desc
                }
            else:
                param_group["参数值"] = {
                    "原始值": "-",
                    "解析值": "-",
                    "说明": "无数据"
                }
            
            # 将参数组添加到结果中（使用带序号的键名）
            param_key = f"参数{i+1}"
            result[param_key] = param_group
            
            pos += actual_len
        return result

    # ==================== PLUZ扩展 - 下行查询参数解析器 ====================

    def _parse_query_slave_realtime_info_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询从节点实时信息下行数据（E8 03 03 61）
        格式：从节点地址(6B BIN)
        """
        if len(data) < 6:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        addr = data[0:6][::-1].hex().upper()
        return {
            "从节点地址": {"原始值": data[0:6].hex().upper(), "解析值": addr}
        }

    def _parse_query_device_online_status_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询设备在线状态下行数据（E8 03 03 64）
        格式：节点起始序号(2B BIN, 小端序) + 节点数量 n(1B BIN)
        """
        if len(data) < 3:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        start_seq = int.from_bytes(data[0:2], 'little')
        node_count = data[2]
        return {
            "节点起始序号": {"原始值": data[0:2].hex().upper(), "十进制": start_seq},
            "节点数量": {"原始值": f"0x{node_count:02X}", "十进制": node_count}
        }

    def _parse_query_network_topology_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询网络拓扑信息下行数据（E8 03 03 65）
        格式（PLUZ 表 36）：节点起始序号(2B BIN, 小端序) + 节点数量 n(1B BIN)
        """
        if len(data) < 3:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        start_seq = int.from_bytes(data[0:2], 'little')
        node_count = data[2]
        return {
            "节点起始序号": {"原始值": data[0:2].hex().upper(), "十进制": start_seq},
            "节点数量": {"原始值": f"0x{node_count:02X}", "十进制": node_count}
        }

    def _parse_query_slave_detail_info_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询指定从节点信息下行数据（E8 03 03 6E）
        格式：从节点地址(6B BIN)
        """
        if len(data) < 6:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        addr = data[0:6][::-1].hex().upper()
        return {
            "从节点地址": {"原始值": data[0:6].hex().upper(), "解析值": addr}
        }

    def _parse_query_node_selfcheck_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询节点自检数据下行数据（E8 03 03 70）
        格式：节点地址(6B BIN)
        """
        if len(data) < 6:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        addr = data[0:6][::-1].hex().upper()
        return {
            "节点地址": {"原始值": data[0:6].hex().upper(), "解析值": addr}
        }

    def _parse_query_run_params_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询运行参数信息下行数据（E8 03 03 74）
        格式：节点地址(6B BIN) + 运行参数总数(1B) + 运行参数ID列表(每个1B)
        """
        if len(data) < 7:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        addr = data[0:6][::-1].hex().upper()
        param_count = data[6]
        result = {
            "节点地址": {"原始值": data[0:6].hex().upper(), "解析值": addr},
            "运行参数总数": {"原始值": f"0x{param_count:02X}", "十进制": param_count}
        }
        param_ids = []
        RUN_PARAM_MAP = {
            0x01: "从节点RF发送功率",
            0x02: "从节点PLC发送功率",
            0x03: "异常离网锁定时间",
            0x04: "RF通道控制开关",
        }
        # 参数ID列表从 byte 7 开始
        for i in range(param_count):
            pos = 7 + i
            if pos >= len(data):
                break
            pid = data[pos]
            param_name = RUN_PARAM_MAP.get(pid, f"未知参数(0x{pid:02X})")
            param_ids.append({
                "条目名称": "参数ID",
                "原始值": f"0x{pid:02X}",
                "解析值": f"{pid:02X}",
                "说明": param_name
            })
        if param_ids:
            result["运行参数ID列表"] = param_ids
        return result

    def _parse_query_device_type_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询设备类型下行数据（E8 03 03 96）
        格式：节点起始序号(2B BIN 小端) + 节点数量(1B BIN)
        """
        if len(data) < 3:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        start_seq = int.from_bytes(data[0:2], 'little')
        node_count = data[2]
        return {
            "节点起始序号": {"原始值": data[0:2].hex().upper(), "十进制": start_seq},
            "节点数量": {"原始值": f"0x{node_count:02X}", "十进制": node_count}
        }

    def _parse_query_node_channel_info_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询节点信道信息下行数据（E8 03 03 98）
        格式：节点地址(6B BIN) + 周边节点起始序号(2B BIN 小端) + 周边节点数量(1B BIN)
        """
        if len(data) < 9:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        addr = data[0:6][::-1].hex().upper()
        neighbor_start = int.from_bytes(data[6:8], 'little')
        neighbor_count = data[8]
        return {
            "节点地址": {"原始值": data[0:6].hex().upper(), "解析值": addr},
            "周边节点起始序号": {"原始值": data[6:8].hex().upper(), "十进制": neighbor_start},
            "周边节点数量": {"原始值": f"0x{neighbor_count:02X}", "十进制": neighbor_count}
        }

    # ==================== PLUZ扩展 - 其他补充方法 ====================

    def _parse_query_rf_params_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询无线参数下行数据（E8 00 03 6D）
        格式：空（无数据内容，DI2=0x00表示上下行均用，下行无数据内容）
        """
        if len(data) < 2:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        result = {
            "OPTION": {"原始值": f"0x{data[0]:02X}", "十进制": data[0],
                       "说明": {0: "OPTION1", 1: "OPTION2", 2: "OPTION3"}.get(data[0], f"保留({data[0]})")},
            "CHANNEL": {"原始值": f"0x{data[1]:02X}", "十进制": data[1]}
        }
        return result

    def _parse_set_rf_params_data(self, data: bytes) -> Dict[str, Any]:
        """解析设置无线参数（E8 02 04 6D）"""
        return self._parse_query_rf_params_data(data)

    def _parse_return_device_type_data(self, data: bytes) -> Dict[str, Any]:
        """解析返回查询设备类型（E8 04 03 96）- 上行"""
        if len(data) < 5:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        total = int.from_bytes(data[0:2], 'little')
        start_seq = int.from_bytes(data[2:4], 'little')
        node_count = data[4]
        result = {
            "节点总数量": {"原始值": data[0:2].hex().upper(), "十进制": total},
            "节点起始序号": {"原始值": data[2:4].hex().upper(), "十进制": start_seq},
            "本次应答的节点数量": {"原始值": f"0x{node_count:02X}", "十进制": node_count},
            "节点列表": []
        }
        dev_type_map = {0x01: "抄控器", 0x02: "集中器通信模块", 0x03: "单相电表通信模块", 0x04: "中继器", 0x07: "三相电表通信模块"}
        pos = 5
        for i in range(node_count):
            if pos + 11 > len(data):
                break
            addr = data[pos:pos+6][::-1].hex().upper()
            dev_type = data[pos+6]
            offline_time = int.from_bytes(data[pos+7:pos+11], 'little')
            result["节点列表"].append({
                "序号": start_seq + i,
                "节点地址": {"原始值": data[pos:pos+6].hex().upper(), "解析值": addr},
                "设备类型": {"原始值": f"0x{dev_type:02X}", "说明": dev_type_map.get(dev_type, f"保留({dev_type})")},
                "离线时长": {"原始值": data[pos+7:pos+11].hex().upper(), "十进制": offline_time, "单位": "秒"}
            })
            pos += 11
        return result

    def _parse_query_neighbor_table_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询从节点邻居表（E8 03 10 10）- 下行
        格式：从节点地址(6BCD) + 开始邻居节点指针(1B) + 读取邻居节点数量(1B)
        """
        if len(data) < 8:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        return {
            "从节点地址": {"原始值": data[0:6].hex().upper(), "解析值": data[0:6][::-1].hex().upper()},
            "开始邻居节点指针": {"原始值": f"0x{data[6]:02X}", "十进制": data[6]},
            "读取邻居节点数量": {"原始值": f"0x{data[7]:02X}", "十进制": data[7]}
        }

    def _parse_return_neighbor_table_data(self, data: bytes) -> Dict[str, Any]:
        """解析返回查询从节点邻居表（E8 04 10 10）- 上行
        格式：从节点地址(6BCD) + 侦听到邻居节点总数量m(1B) + 本帧传输的侦听邻居节点数量n(1B)
              + [邻居节点1地址(6BCD) + 邻居节点1信息(2B)] * n
        """
        if len(data) < 8:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        addr = data[0:6][::-1].hex().upper()
        total_count = data[6]
        return_count = data[7]
        result = {
            "从节点地址": {"原始值": data[0:6].hex().upper(), "解析值": addr},
            "侦听到邻居节点总数量": {"原始值": f"0x{total_count:02X}", "十进制": total_count},
            "本帧传输的邻居节点数量": {"原始值": f"0x{return_count:02X}", "十进制": return_count},
            "邻居节点列表": []
        }
        pos = 8
        for i in range(return_count):
            if pos + 8 > len(data):
                break
            neighbor_addr = data[pos:pos+6][::-1].hex().upper()
            info_raw = int.from_bytes(data[pos+6:pos+8], 'little')
            # 邻居节点信息：2字节，具体格式由厂家定义，这里显示原始值
            result["邻居节点列表"].append({
                "序号": i + 1,
                "邻居节点地址": {"原始值": data[pos:pos+6].hex().upper(), "解析值": neighbor_addr},
                "邻居节点信息": {"原始值": data[pos+6:pos+8].hex().upper(), "十进制": info_raw}
            })
            pos += 8
        return result

    def _parse_request_switch_channel_data(self, data: bytes) -> Dict[str, Any]:
        """解析请求切换通信速率和信道（E8 03 10 15）- 下行
        格式：通信速率(1B) + 通信信道(1B) + 维护信道空闲恢复时间(1B) + 保留(2B)
        """
        if len(data) < 5:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        rate = data[0]
        channel = data[1]
        recovery = data[2]
        reserved = int.from_bytes(data[3:5], 'little')
        rate_map = {0: "10kbps", 1: "50kbps", 2: "100kbps"}
        return {
            "通信速率": {"原始值": f"0x{rate:02X}", "解析值": rate, "说明": rate_map.get(rate, f"保留({rate})")},
            "通信信道": {"原始值": f"0x{channel:02X}", "解析值": channel, "说明": "私有信道组" if channel == 0 else ("维护信道组" if channel == 33 else f"保留({channel})")},
            "维护信道空闲恢复时间": {"原始值": f"0x{recovery:02X}", "解析值": recovery, "说明": "分钟"},
            "保留": {"原始值": data[3:5].hex().upper(), "解析值": reserved}
        }

    def _parse_response_switch_channel_data(self, data: bytes) -> Dict[str, Any]:
        """解析响应切换通信速率和信道（E8 04 10 15）- 上行
        格式：确认/否认，无数据内容或1字节状态
        """
        if len(data) == 0:
            return {"说明": "切换成功"}
        status = data[0]
        status_map = {0: "切换成功", 1: "切换失败"}
        return {
            "响应状态": {"原始值": f"0x{status:02X}", "解析值": status, "说明": status_map.get(status, f"保留({status})")}
        }

    def _parse_return_node_channel_info_data(self, data: bytes) -> Dict[str, Any]:
        """解析返回查询节点信道信息（E8 04 03 98）- 上行"""
        if len(data) < 13:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        addr = data[0:6][::-1].hex().upper()
        tei = int.from_bytes(data[6:8], 'little')
        proxy_tei = int.from_bytes(data[8:10], 'little')
        total_neighbors = int.from_bytes(data[10:12], 'little')
        node_count = data[12]
        result = {
            "本节点地址": {"原始值": data[0:6].hex().upper(), "解析值": addr},
            "本节点标识(TEI)": {"原始值": data[6:8].hex().upper(), "十进制": tei},
            "代理节点标识(TEI)": {"原始值": data[8:10].hex().upper(), "十进制": proxy_tei},
            "周边节点总数": {"原始值": data[10:12].hex().upper(), "十进制": total_neighbors},
            "本次应答的周边节点数量": {"原始值": f"0x{node_count:02X}", "十进制": node_count},
            "周边节点列表": []
        }
        pos = 13
        for i in range(node_count):
            if pos + 3 > len(data):
                break
            neighbor_tei = int.from_bytes(data[pos:pos+2], 'little')
            neighbor_lqi = data[pos+2]
            result["周边节点列表"].append({
                "序号": i,
                "邻居节点标识(TEI)": {"原始值": data[pos:pos+2].hex().upper(), "十进制": neighbor_tei},
                "链路质量指示(LQI)": {"原始值": f"0x{neighbor_lqi:02X}", "十进制": neighbor_lqi}
            })
            pos += 3
        return result

    def _parse_set_whitelist_data(self, data: bytes) -> Dict[str, Any]:
        """解析允许/禁止白名单功能（E8 02 04 93）
        格式：白名单开关(1B BIN) + 白名单生效范围(1B BIN)
        """
        if len(data) < 2:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        enable = data[0]
        scope = data[1]
        enable_map = {0: "关闭", 1: "打开"}
        scope_map = {0: "表档案", 1: "厂家自定义", 2: "表档案和厂家自定义的合集"}
        return {
            "白名单开关": {"原始值": f"0x{enable:02X}", "解析值": enable, "说明": enable_map.get(enable, f"保留({enable})")},
            "白名单生效范围": {"原始值": f"0x{scope:02X}", "解析值": scope, "说明": scope_map.get(scope, f"保留({scope})")}
        }

    def _parse_reboot_node_data(self, data: bytes) -> Dict[str, Any]:
        """解析重启节点（E8 02 04 F0）
        格式：节点地址(6B BIN) + 等待时长(2B BIN, 小端序)
        """
        if len(data) < 6:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        addr = data[0:6][::-1].hex().upper()
        result = {
            "节点地址": {"原始值": data[0:6].hex().upper(), "解析值": addr}
        }
        if len(data) >= 8:
            wait_time = int.from_bytes(data[6:8], 'little')
            result["等待时长"] = {"原始值": data[6:8].hex().upper(), "解析值": str(wait_time), "说明": f"节点重启前的等待时长（秒），范围5~300"}
        return result

    def _parse_set_master_node_band_data(self, data: bytes) -> Dict[str, Any]:
        """解析设置主节点频段（E8 04 F0 01）
        下行：频段 1B BIN，0=10M；1=3M；2=2.2M；3=1.2M
        上行：设置结果 4B BIN，0=成功，其他=失败
        """
        if len(data) == 1:
            band = data[0]
            band_map = {0: "10M", 1: "3M", 2: "2.2M", 3: "1.2M"}
            return {
                "频段": {"原始值": f"0x{band:02X}", "十进制": band, "说明": band_map.get(band, f"保留({band})")}
            }
        elif len(data) == 4:
            result_val = int.from_bytes(data, 'little')
            return {
                "设置结果": {"原始值": data.hex().upper(), "十进制": result_val, "说明": "成功" if result_val == 0 else "失败"}
            }
        else:
            return {"原始数据": data.hex().upper(), "说明": f"数据长度异常（期望1字节下行或4字节上行，实际{len(data)}字节）"}

    # ==================== 本地通信模块接口协议（13 计量自动化终端本地通信模块接口协议.md）====================

    def _parse_set_pnp_switch_data(self, data: bytes) -> Dict[str, Any]:
        """解析设置即插即用功能开关数据内容（E8 02 04 A0）

        格式：即插即用功能开关(2B BIN 小端)，0=关闭，1=开启
        """
        if len(data) < 2:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足，期望2字节即插即用功能开关"}
        switch = int.from_bytes(data[0:2], 'little')
        return {
            "即插即用功能开关": {
                "原始值": data[0:2].hex().upper(),
                "十进制": switch,
                "说明": "开启" if switch == 1 else "关闭" if switch == 0 else f"保留({switch})"
            }
        }

    def _parse_add_blacklist_node_data(self, data: bytes) -> Dict[str, Any]:
        """解析添加黑名单节点数据内容（E8 02 04 A1）

        格式：黑名单节点数量n(1B BIN) + 黑名单节点地址(6B×n)
        """
        if len(data) < 1:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        node_count = data[0]
        result = {
            "黑名单节点数量": {"原始值": f"0x{node_count:02X}", "十进制": node_count}
        }
        pos = 1
        nodes = []
        for i in range(node_count):
            if pos + 6 > len(data):
                break
            nodes.append({
                "序号": i + 1,
                "黑名单节点地址": {"原始值": data[pos:pos+6].hex().upper(), "解析值": data[pos:pos+6][::-1].hex().upper()}
            })
            pos += 6
        result["黑名单节点列表"] = nodes
        return result

    def _parse_delete_blacklist_node_data(self, data: bytes) -> Dict[str, Any]:
        """解析删除黑名单节点数据内容（E8 02 04 A2）

        格式：黑名单节点数量n(1B BIN) + 黑名单节点地址(6B×n)
        """
        if len(data) < 1:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        node_count = data[0]
        result = {
            "黑名单节点数量": {"原始值": f"0x{node_count:02X}", "十进制": node_count}
        }
        pos = 1
        nodes = []
        for i in range(node_count):
            if pos + 6 > len(data):
                break
            nodes.append({
                "序号": i + 1,
                "黑名单节点地址": {"原始值": data[pos:pos+6].hex().upper(), "解析值": data[pos:pos+6][::-1].hex().upper()}
            })
            pos += 6
        result["黑名单节点列表"] = nodes
        return result

    def _parse_set_cco_time_data(self, data: bytes) -> Dict[str, Any]:
        """解析设置CCO时钟数据内容（E8 02 04 A3）

        格式：6字节BCD时间（秒分时日月年），与请求集中器时间(E8 06 06 01)内容一致
        """
        if len(data) < 6:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足，期望6字节BCD时间"}
        sec = self._bcd_to_str(data[0])
        minute = self._bcd_to_str(data[1])
        hour = self._bcd_to_str(data[2])
        day = self._bcd_to_str(data[3])
        month = self._bcd_to_str(data[4])
        year = self._bcd_to_str(data[5])
        return {
            "当前时间-秒": {"原始值": f"0x{data[0]:02X}", "BCD": sec},
            "当前时间-分": {"原始值": f"0x{data[1]:02X}", "BCD": minute},
            "当前时间-时": {"原始值": f"0x{data[2]:02X}", "BCD": hour},
            "当前时间-日": {"原始值": f"0x{data[3]:02X}", "BCD": day},
            "当前时间-月": {"原始值": f"0x{data[4]:02X}", "BCD": month},
            "当前时间-年": {"原始值": f"0x{data[5]:02X}", "BCD": f"20{year}"},
            "时间": f"20{year}-{month}-{day} {hour}:{minute}:{sec}"
        }

    def _parse_batch_query_module_feature_data(self, data: bytes) -> Dict[str, Any]:
        """解析批量查询模块特征信息数据内容（E8 03 03 15）

        格式：节点起始序号(2B BIN 小端) + 节点数量(1B BIN)
        """
        if len(data) < 3:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        return {
            "节点起始序号": {"原始值": data[0:2].hex().upper(), "十进制": int.from_bytes(data[0:2], 'little')},
            "节点数量": {"原始值": f"0x{data[2]:02X}", "十进制": data[2]}
        }

    def _parse_query_module_feature_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询指定模块特征信息数据内容（E8 03 03 16）

        格式：本次查询从节点数量n(1B BIN) + 从节点地址(6B×n)，0<n≤16
        """
        if len(data) < 1:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        node_count = data[0]
        result = {
            "本次查询从节点数量": {"原始值": f"0x{node_count:02X}", "十进制": node_count}
        }
        pos = 1
        nodes = []
        for i in range(node_count):
            if pos + 6 > len(data):
                break
            nodes.append({
                "序号": i + 1,
                "从节点地址": {"原始值": data[pos:pos+6].hex().upper(), "解析值": data[pos:pos+6][::-1].hex().upper()}
            })
            pos += 6
        result["从节点地址列表"] = nodes
        return result

    def _parse_query_pnp_switch_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询即插即用功能开关数据内容（E8 03 03 A0）

        文档定义无数据标识内容
        """
        return {"说明": "查询即插即用功能开关命令，无数据内容"}

    def _parse_query_blacklist_data(self, data: bytes) -> Dict[str, Any]:
        """解析查询黑名单节点信息数据内容（E8 03 03 A1）

        格式：从节点起始序号(2B BIN 小端) + 从节点数量(1B BIN)
        """
        if len(data) < 3:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        return {
            "从节点起始序号": {"原始值": data[0:2].hex().upper(), "十进制": int.from_bytes(data[0:2], 'little')},
            "从节点数量": {"原始值": f"0x{data[2]:02X}", "十进制": data[2]}
        }

    @staticmethod
    def _parse_module_feature_info(info: bytes) -> Dict[str, Any]:
        """解析模块特征信息(8B)：保留7B + 特征字节1B

        特征字节位定义：D1=载波多帧支持，D0=数据有效标志（0=节点离线，数据无效），D7~D2保留
        """
        feature_byte = info[7]
        multi_frame = (feature_byte >> 1) & 0x01
        valid = feature_byte & 0x01
        return {
            "原始值": info.hex().upper(),
            "保留": info[0:7].hex().upper(),
            "特征字节": f"0x{feature_byte:02X}",
            "载波多帧支持": "支持" if multi_frame else "不支持",
            "数据有效标志": "数据有效" if valid else "节点离线，数据无效"
        }

    def _parse_batch_return_module_feature_data(self, data: bytes) -> Dict[str, Any]:
        """解析批量返回查询模块特征信息数据内容（E8 04 03 15）

        格式：节点总数量(2B BIN 小端) + 本次应答的节点数量n(1B BIN)
              + n×(节点地址6B + 模块特征信息8B)
        """
        if len(data) < 3:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        total_count = int.from_bytes(data[0:2], 'little')
        return_count = data[2]
        result = {
            "节点总数量": {"原始值": data[0:2].hex().upper(), "十进制": total_count},
            "本次应答的节点数量": {"原始值": f"0x{return_count:02X}", "十进制": return_count},
            "节点列表": []
        }
        pos = 3
        for i in range(return_count):
            if pos + 14 > len(data):
                break
            result["节点列表"].append({
                "序号": i + 1,
                "节点地址": {"原始值": data[pos:pos+6].hex().upper(), "解析值": data[pos:pos+6][::-1].hex().upper()},
                "模块特征信息": self._parse_module_feature_info(data[pos+6:pos+14])
            })
            pos += 14
        return result

    def _parse_return_module_feature_data(self, data: bytes) -> Dict[str, Any]:
        """解析返回查询指定模块特征信息数据内容（E8 04 03 16）

        格式：本次应答的节点数量n(1B BIN) + n×(节点地址6B + 模块特征信息8B)
        """
        if len(data) < 1:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        return_count = data[0]
        result = {
            "本次应答的节点数量": {"原始值": f"0x{return_count:02X}", "十进制": return_count},
            "节点列表": []
        }
        pos = 1
        for i in range(return_count):
            if pos + 14 > len(data):
                break
            result["节点列表"].append({
                "序号": i + 1,
                "节点地址": {"原始值": data[pos:pos+6].hex().upper(), "解析值": data[pos:pos+6][::-1].hex().upper()},
                "模块特征信息": self._parse_module_feature_info(data[pos+6:pos+14])
            })
            pos += 14
        return result

    def _parse_return_pnp_switch_data(self, data: bytes) -> Dict[str, Any]:
        """解析返回查询即插即用功能开关数据内容（E8 04 03 A0）

        格式：即采功能开关(2B BIN 小端)，0=关闭即插即用功能，1=开启即插即用功能
        """
        if len(data) < 2:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        switch = int.from_bytes(data[0:2], 'little')
        return {
            "即采功能开关": {
                "原始值": data[0:2].hex().upper(),
                "十进制": switch,
                "说明": "开启即插即用功能" if switch == 1 else "关闭即插即用功能" if switch == 0 else f"保留({switch})"
            }
        }

    def _parse_return_blacklist_data(self, data: bytes) -> Dict[str, Any]:
        """解析返回查询黑名单节点信息数据内容（E8 04 03 A1）

        格式：黑名单节点总数量(2B BIN 小端) + 本次应答的黑名单节点数量n(1B BIN)
              + 黑名单节点地址(6B×n)
        """
        if len(data) < 3:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        total_count = int.from_bytes(data[0:2], 'little')
        return_count = data[2]
        result = {
            "黑名单节点总数量": {"原始值": data[0:2].hex().upper(), "十进制": total_count},
            "本次应答的黑名单节点数量": {"原始值": f"0x{return_count:02X}", "十进制": return_count},
            "黑名单节点列表": []
        }
        pos = 3
        for i in range(return_count):
            if pos + 6 > len(data):
                break
            result["黑名单节点列表"].append({
                "序号": i + 1,
                "黑名单节点地址": {"原始值": data[pos:pos+6].hex().upper(), "解析值": data[pos:pos+6][::-1].hex().upper()}
            })
            pos += 6
        return result

    def _parse_report_unknown_node_data(self, data: bytes) -> Dict[str, Any]:
        """解析上报未识别节点信息数据内容（E8 05 05 A0）

        格式：上报未识别节点的数量n(1B BIN，n≥1) + 未识别节点地址(6B×n)
        """
        if len(data) < 1:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        node_count = data[0]
        result = {
            "上报未识别节点数量": {"原始值": f"0x{node_count:02X}", "十进制": node_count}
        }
        pos = 1
        nodes = []
        for i in range(node_count):
            if pos + 6 > len(data):
                break
            nodes.append({
                "序号": i + 1,
                "未识别节点地址": {"原始值": data[pos:pos+6].hex().upper(), "解析值": data[pos:pos+6][::-1].hex().upper()}
            })
            pos += 6
        result["未识别节点列表"] = nodes
        return result

    def _parse_report_combined_frame_task_data(self, data: bytes) -> Dict[str, Any]:
        """解析上报组合多帧任务数据内容（E8 05 05 11）

        格式：任务ID(2B BIN 小端) + 报文长度(2B BIN 小端) + 报文内容
        组合多帧内容：[报文长度D11~D0, D15~D12保留](2B 小端) + 报文内容(LB)，逐项重复
        """
        if len(data) < 4:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        task_id = int.from_bytes(data[0:2], 'little')
        msg_len = int.from_bytes(data[2:4], 'little')
        result = {
            "任务ID": {"原始值": data[0:2].hex().upper(), "十进制": task_id},
            "报文长度": {"原始值": data[2:4].hex().upper(), "十进制": msg_len}
        }
        if len(data) >= 4 + msg_len:
            content = data[4:4 + msg_len]
        else:
            content = data[4:]
        result["报文内容"] = content.hex().upper()

        # 深度解析组合多帧内容
        sub_frames = []
        inner_all = []
        pos = 0
        index = 1
        while pos + 2 <= len(content):
            header = int.from_bytes(content[pos:pos+2], 'little')
            sub_len = header & 0x0FFF
            pos += 2
            sub_content = content[pos:pos + sub_len]
            sub_frames.append({
                "序号": index,
                "报文长度": sub_len,
                "报文内容": sub_content.hex().upper()
            })
            inner_rows = self._inner_645_rows(sub_content)
            if inner_rows:
                inner_all.extend(inner_rows)
            pos += sub_len
            index += 1
            if sub_len == 0:
                break
        result["组合多帧列表"] = sub_frames
        if inner_all:
            result["内层645解析"] = inner_all
        return result

    def _parse_report_slave_event_ext_data(self, data: bytes) -> Dict[str, Any]:
        """解析上报从节点事件扩展数据内容（E8 05 05 12）

        格式：报文长度L(2B BIN 小端) + 报文内容(LB)
        """
        if len(data) < 2:
            return {"原始数据": data.hex().upper(), "说明": "数据长度不足"}
        msg_len = int.from_bytes(data[0:2], 'little')
        result = {
            "报文长度": {"原始值": data[0:2].hex().upper(), "十进制": msg_len}
        }
        if len(data) >= 2 + msg_len:
            content = data[2:2 + msg_len]
        else:
            content = data[2:]
        result["报文内容"] = content.hex().upper()
        # 深度展开事件体（事件类型 + 各节点类型/地址），同时保留原有 报文长度/报文内容 键
        result.update(self._parse_event_body(content))
        return result

    def _calculate_checksum(self, data: bytes) -> int:
        """计算校验和"""
        return sum(data) & 0xFF

    def verify(self, frame_bytes: bytes):
        """验证帧的协议一致性，返回 ValidationResult"""
        from validator.nw_validator import NWValidator
        validator = NWValidator()
        return validator.verify(frame_bytes)


