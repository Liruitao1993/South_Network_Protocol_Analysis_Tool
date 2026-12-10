# -*- coding: utf-8 -*-
"""从 SGCM010720240329 检测报告提取「互换性（协议一致性）」测试用例并生成 Excel。"""
import os
from openpyxl import Workbook
from openpyxl.styles import Font, Alignment, Border, Side, PatternFill
from openpyxl.utils import get_column_letter

OUT_DIR = r"E:\python\南网解析工具\报告整理"
os.makedirs(OUT_DIR, exist_ok=True)
OUT = os.path.join(OUT_DIR, "互换性协议一致性测试用例-本地通信单元(能源控制器(专变)-双模)-SGCM010720240329.xlsx")

# (通道, 分组, 测试项, 结果, 页码)
DATA = [
    ("管理通道测试", "管理通道互换性测试", "管理通道互换性测试（链路协商请求、模块信息读取、文件传输）", "符合要求", "第5页"),
    ("数据通道测试", "初始化测试", "硬件区初始化", "符合要求", "第5页"),
    ("数据通道测试", "初始化测试", "参数区初始化", "符合要求", "第5页"),
    ("数据通道测试", "初始化测试", "数据区初始化", "符合要求", "第5页"),
    ("数据通道测试", "数据转发", "转发通信协议数据帧", "符合要求", "第5页"),
    ("数据通道测试", "查询数据", "厂商代码和版本信息", "符合要求", "第5页"),
    ("数据通道测试", "查询数据", "噪声值", "符合要求", "第5页"),
    ("数据通道测试", "查询数据", "从节点侦听信息", "符合要求", "第5页"),
    ("数据通道测试", "查询数据", "主节点地址", "符合要求", "第5页"),
    ("数据通道测试", "查询数据", "主节点状态字和通信速率", "符合要求", "第5页"),
    ("数据通道测试", "查询数据", "主节点干扰状态", "符合要求", "第5页"),
    ("数据通道测试", "查询数据", "读取从节点监控最大超时时间", "符合要求", "第5页"),
    ("数据通道测试", "查询数据", "查询无线通信参数", "符合要求", "第5页"),
    ("数据通道测试", "查询数据", "通信延时相关广播通信时长", "符合要求", "第5页"),
    ("数据通道测试", "查询数据", "本地通信模块运行模式信息", "符合要求", "第5页"),
    ("数据通道测试", "查询数据", "本地通信模块 AFN 索引", "符合要求", "第5页"),
    ("数据通道测试", "查询数据", "查询本地主节点通信模块 ID 号信息", "符合要求", "第5页"),
    ("数据通道测试", "查询数据", "宽带载波通信参数", "符合要求", "第5页"),
    ("数据通道测试", "查询数据", "场强门限", "符合要求", "第5页"),
    ("数据通道测试", "链路接口检测", "发送测试", "符合要求", "第5页"),
    ("数据通道测试", "链路接口检测", "从节点点名", "符合要求", "第5页"),
    ("数据通道测试", "链路接口检测", "本地通信模块报文通信测试", "符合要求", "第5页"),
    ("数据通道测试", "控制命令", "设置主节点地址", "符合要求", "第5页"),
    ("数据通道测试", "控制命令", "允许从节点上报", "符合要求", "第5页"),
    ("数据通道测试", "控制命令", "启动广播", "符合要求", "第5页"),
    ("数据通道测试", "控制命令", "设置从节点监控最大超时时间", "符合要求", "第5页"),
    ("数据通道测试", "控制命令", "设置无线通信参数", "符合要求", "第5页"),
    ("数据通道测试", "控制命令", "允许/禁止台区识别", "符合要求", "第5页"),
    ("数据通道测试", "控制命令", "设置宽带载波通信参数", "符合要求", "第5页"),
    ("数据通道测试", "控制命令", "设置场强门限", "符合要求", "第5页"),
    ("数据通道测试", "控制命令", "设置中心节点时间", "符合要求", "第5页"),
    ("数据通道测试", "控制命令", "控制拒绝节点上报", "符合要求", "第5页"),
    ("数据通道测试", "主动上报", "上报从节点信息", "符合要求", "第5页"),
    ("数据通道测试", "主动上报", "上报抄读数据", "符合要求", "第5页"),
    ("数据通道测试", "主动上报", "上报路由工况变动信息", "符合要求", "第5页"),
    ("数据通道测试", "主动上报", "上报从节点信息及设备类型", "符合要求", "第5页"),
    ("数据通道测试", "主动上报", "上报从节点事件", "符合要求", "第5页"),
    ("数据通道测试", "路由查询", "从节点数量", "符合要求", "第6页"),
    ("数据通道测试", "路由查询", "从节点信息", "符合要求", "第6页"),
    ("数据通道测试", "路由查询", "指定从节点的上一级中继路由信息", "符合要求", "第6页"),
    ("数据通道测试", "路由查询", "路由运行状态", "符合要求", "第6页"),
    ("数据通道测试", "路由查询", "未抄读成功的从节点信息", "符合要求", "第6页"),
    ("数据通道测试", "路由查询", "主动注册的从节点信息", "符合要求", "第6页"),
    ("数据通道测试", "路由查询", "查询从节点 ID 号信息", "符合要求", "第6页"),
    ("数据通道测试", "路由查询", "查询 HPLC 网络规模", "符合要求", "第6页"),
    ("数据通道测试", "路由查询", "查询网络拓扑信息", "符合要求", "第6页"),
    ("数据通道测试", "路由查询", "查询相线信息", "符合要求", "第6页"),
    ("数据通道测试", "路由查询", "查询流水线 ID 信息", "符合要求", "第6页"),
    ("数据通道测试", "路由查询", "查询网络规模", "符合要求", "第6页"),
    ("数据通道测试", "路由查询", "查询微功率无线从节点信息", "符合要求", "第6页"),
    ("数据通道测试", "路由查询", "查询网络信息", "符合要求", "第6页"),
    ("数据通道测试", "路由查询", "查询宽带载波芯片信息", "符合要求", "第6页"),
    ("数据通道测试", "路由设置", "添加从节点", "符合要求", "第6页"),
    ("数据通道测试", "路由设置", "删除从节点", "符合要求", "第6页"),
    ("数据通道测试", "路由设置", "设置从节点固定中继路径", "符合要求", "第6页"),
    ("数据通道测试", "路由设置", "设置路由工作模式", "符合要求", "第6页"),
    ("数据通道测试", "路由设置", "激活从节点主动注册", "符合要求", "第6页"),
    ("数据通道测试", "路由设置", "终止从节点主动注册", "符合要求", "第6页"),
    ("数据通道测试", "路由设置", "设置网络规模", "符合要求", "第6页"),
    ("数据通道测试", "路由设置", "启动网络维护进程", "符合要求", "第6页"),
    ("数据通道测试", "路由设置", "启动组网", "符合要求", "第6页"),
    ("数据通道测试", "路由控制", "重启", "符合要求", "第6页"),
    ("数据通道测试", "路由控制", "暂停", "符合要求", "第6页"),
    ("数据通道测试", "路由控制", "恢复", "符合要求", "第6页"),
    ("数据通道测试", "路由数据转发", "监控从节点", "符合要求", "第6页"),
    ("数据通道测试", "路由数据抄读", "路由请求抄读内容", "符合要求", "第6页"),
    ("数据通道测试", "路由数据抄读", "路由请求集中器时钟", "符合要求", "第6页"),
    ("数据通道测试", "路由数据抄读", "请求依通信延时修正通信数据", "符合要求", "第6页"),
    ("数据通道测试", "文件传输", "文件传输方式", "符合要求", "第6页"),
    ("数据通道测试", "流程测试", "识别流程", "符合要求", "第6页"),
    ("数据通道测试", "流程测试", "档案同步流程", "符合要求", "第6页"),
    ("数据通道测试", "流程测试", "点抄流程", "符合要求", "第6页"),
    ("数据通道测试", "流程测试", "从节点主动注册流程", "符合要求", "第6页"),
    ("数据通道测试", "流程测试", "能源控制器主动方式抄表", "符合要求", "第6页"),
    ("数据通道测试", "流程测试", "路由模块主动方式抄表", "符合要求", "第6页"),
    ("数据通道测试", "流程测试", "广播流程中通信时延相关报文通信机制流程", "符合要求", "第6页"),
    ("数据通道测试", "流程测试", "宽带增补协议测试流程", "符合要求", "第6页"),
    ("数据通道测试", "抄表测试", "进行能源控制器本地模块的抄表测试", "符合要求", "第6页"),
]

NOTE_MAP = {
    "管理通道互换性测试（链路协商请求、模块信息读取、文件传输）":
        "模块能够通过管理通道进行链路协商请求、模块信息读取以及文件传输符合标准要求",
}

thin = Side(style="thin", color="B7C3D0")
BORDER = Border(left=thin, right=thin, top=thin, bottom=thin)
HDR_FILL = PatternFill("solid", fgColor="1F4E79")
HDR_FONT = Font(name="微软雅黑", size=10.5, bold=True, color="FFFFFF")
TITLE_FONT = Font(name="微软雅黑", size=15, bold=True, color="1F4E79")
INFO_FONT = Font(name="微软雅黑", size=10)
BODY_FONT = Font(name="微软雅黑", size=10)
GROUP_COLORS = {
    "管理通道测试": "FFF2CC",
    "数据通道测试": "EAF1FB",
}

wb = Workbook()
ws = wb.active
ws.title = "互换性测试用例"

HEADERS = ["序号", "测试通道", "参数分组", "测试项（技术要求条目）", "测试结果", "备注 / 技术要求描述", "样品编号", "报告页码"]
WIDTHS = [6, 13, 15, 46, 11, 52, 22, 9.5]
for i, w in enumerate(WIDTHS, start=1):
    ws.column_dimensions[get_column_letter(i)].width = w

# ---- 标题区 ----
ws.merge_cells("A1:H1")
c = ws["A1"]
c.value = "互换性（协议一致性）测试用例清单"
c.font = TITLE_FONT
c.alignment = Alignment(horizontal="center", vertical="center")
ws.row_dimensions[1].height = 32

infos = [
    ("报告编号", "SGCM010720240329", "样品名称", "本地通信单元（能源控制器（专变）/双模）"),
    ("核准型号", "TXLDF13-LH90", "样品型号", "TXLDF13-LNY3960（原代号）"),
    ("制造单位", "深圳市力合微电子股份有限公司", "委托单位", "深圳市力合微电子股份有限公司"),
    ("检测类别", "委托试验　（2024-03-14 至 2024-04-26）", "样品编号", "SGCM010720240329-001"),
    ("检测依据", "Q/GDW 12087.42/12087.43-2020 双模通信互联互通技术规范（数据链路层/应用层）、Q/GDW 11778-2017、能源控制器（专变）通用技术规范 2022", None, None),
    ("所在章节", "2. 通信性能和基本传输性能（2）（3）　报告第 5～6 页　试验结论：合格", None, None),
]
r = 2
for a, b, cc, d in infos:
    ws.cell(r, 1, a).font = Font(name="微软雅黑", size=10, bold=True, color="1F4E79")
    if d is None:
        ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=8)
        cell = ws.cell(r, 2, b)
        cell.font = INFO_FONT
        cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        ws.row_dimensions[r].height = 30 if "检测依据" in a else 20
    else:
        ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=4)
        cell = ws.cell(r, 2, b); cell.font = INFO_FONT
        cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        ws.cell(r, 5, cc).font = Font(name="微软雅黑", size=10, bold=True, color="1F4E79")
        ws.merge_cells(start_row=r, start_column=6, end_row=r, end_column=8)
        cell2 = ws.cell(r, 6, d); cell2.font = INFO_FONT
        cell2.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        ws.row_dimensions[r].height = 20
    r += 1

# ---- 表头 ----
HDR_ROW = r + 1
for i, h in enumerate(HEADERS, start=1):
    c = ws.cell(HDR_ROW, i, h)
    c.font = HDR_FONT
    c.fill = HDR_FILL
    c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    c.border = BORDER
ws.row_dimensions[HDR_ROW].height = 30

# ---- 数据 ----
start = HDR_ROW + 1
prev_group = None
group_span = {}
for idx, (chan, grp, item, res, page) in enumerate(DATA, start=1):
    row = start + idx - 1
    vals = [idx, chan, grp, item, res, NOTE_MAP.get(item, ""), "SGCM010720240329-001", page]
    for col, v in enumerate(vals, start=1):
        c = ws.cell(row, col, v)
        c.font = BODY_FONT
        c.border = BORDER
        c.alignment = Alignment(
            horizontal="center" if col in (1, 2, 5, 7, 8) else "left",
            vertical="center",
            wrap_text=col in (3, 4, 6),
        )
        c.fill = PatternFill("solid", fgColor=GROUP_COLORS[chan] if col <= 3 else "FFFFFF")
    ws.row_dimensions[row].height = 22
    group_span.setdefault((chan, grp), []).append(row)

# 合并分组列，观感清晰
for (chan, grp), rows in group_span.items():
    if len(rows) > 1:
        ws.merge_cells(start_row=rows[0], start_column=3, end_row=rows[-1], end_column=3)
        ws.cell(rows[0], 3).alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        for rr in rows:
            ws.cell(rr, 3).border = BORDER

# 通道列合并
mrows = [start + i for i, d in enumerate(DATA) if d[0] == "管理通道测试"]
drows = [start + i for i, d in enumerate(DATA) if d[0] == "数据通道测试"]
for rows, txt in ((mrows, "管理通道测试"), (drows, "数据通道测试")):
    ws.merge_cells(start_row=rows[0], start_column=2, end_row=rows[-1], end_column=2)
    cell = ws.cell(rows[0], 2)
    cell.value = txt
    cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for rr in rows:
        ws.cell(rr, 2).border = BORDER

# 结果列着色（绿=符合要求）
green = PatternFill("solid", fgColor="E2EFDA")
for i in range(len(DATA)):
    ws.cell(start + i, 5).fill = green

# 合计行
tot = start + len(DATA)
ws.merge_cells(start_row=tot, start_column=1, end_row=tot, end_column=3)
c = ws.cell(tot, 1, "合计")
c.font = Font(name="微软雅黑", size=10.5, bold=True)
c.alignment = Alignment(horizontal="center", vertical="center")
c.fill = PatternFill("solid", fgColor="D9E2F3")
c2 = ws.cell(tot, 4, f"共 {len(DATA)} 条用例（管理通道 1 条，数据通道 {len(DATA)-1} 条），测试结果全部为「符合要求」")
c2.font = Font(name="微软雅黑", size=10.5, bold=True)
c2.alignment = Alignment(horizontal="left", vertical="center")
c2.fill = PatternFill("solid", fgColor="D9E2F3")
for col in range(1, 9):
    ws.cell(tot, col).border = BORDER
    if col >= 5:
        ws.cell(tot, col).fill = PatternFill("solid", fgColor="D9E2F3")
ws.row_dimensions[tot].height = 24

ws.freeze_panes = ws.cell(HDR_ROW + 1, 4)
ws.auto_filter.ref = f"A{HDR_ROW}:H{start + len(DATA) - 1}"
ws.sheet_view.zoomScale = 100

# ---- Sheet2 统计 ----
ws2 = wb.create_sheet("分组统计")
ws2.column_dimensions["A"].width = 6
ws2.column_dimensions["B"].width = 14
ws2.column_dimensions["C"].width = 18
ws2.column_dimensions["D"].width = 10
ws2.column_dimensions["E"].width = 12
ws2.merge_cells("A1:E1")
ws2["A1"] = "互换性测试用例分组统计"
ws2["A1"].font = TITLE_FONT
ws2["A1"].alignment = Alignment(horizontal="center", vertical="center")
ws2.row_dimensions[1].height = 30
for i, h in enumerate(["序号", "测试通道", "参数分组", "用例数", "测试结果"], start=1):
    c = ws2.cell(3, i, h)
    c.font = HDR_FONT; c.fill = HDR_FILL
    c.alignment = Alignment(horizontal="center", vertical="center")
    c.border = BORDER
order = []
for d in DATA:
    k = (d[0], d[1])
    if k not in order:
        order.append(k)
cnt = {}
for d in DATA:
    cnt[(d[0], d[1])] = cnt.get((d[0], d[1]), 0) + 1
row = 4
for i, k in enumerate(order, start=1):
    vals = [i, k[0], k[1], cnt[k], "符合要求" if cnt[k] else ""]
    for col, v in enumerate(vals, start=1):
        c = ws2.cell(row, col, v)
        c.font = BODY_FONT; c.border = BORDER
        c.alignment = Alignment(horizontal="center" if col != 3 else "left", vertical="center")
    row += 1
ws2.cell(row, 3, "合计").font = Font(name="微软雅黑", size=10.5, bold=True)
ws2.cell(row, 4, len(DATA)).font = Font(name="微软雅黑", size=10.5, bold=True)
for col in range(1, 6):
    ws2.cell(row, col).border = BORDER
    ws2.cell(row, col).fill = PatternFill("solid", fgColor="D9E2F3")

wb.save(OUT)
print("saved:", OUT)
print("cases:", len(DATA))
print("groups:", len(order))
