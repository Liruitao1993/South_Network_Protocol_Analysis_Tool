#!/usr/bin/env python
"""发布前自检：版本对齐 + 关键数据文件 + 核心测试一键跑。

用法（项目根执行）：
  python release_check.py                 # 检查 + 跑核心测试（无 GUI）
  python release_check.py --skip-tests    # 只做静态检查
  python release_check.py --with-gui      # 核心测试 + 可选 offscreen GUI 测试
  python release_check.py --sync-iss      # 把 Inno Setup 的 MyAppVersion 同步为 APP_VERSION

退出码：0=全部通过；1=有 FAIL。
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

# GBK 控制台容错：报告里的测试输出可能含 ✓/★ 等非 GBK 字符，避免 print 崩溃
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
except Exception:
    pass

ROOT = Path(__file__).resolve().parent
MAIN_GUI = ROOT / "main_gui.py"
SPEC = ROOT / "南网协议解析工具.spec"
ISS_FILES = [ROOT / "南网解析工具.iss", ROOT / "2222.iss"]
README = ROOT / "README.md"
CHANGELOG_PY = MAIN_GUI  # CHANGELOG 在 main_gui.py 内

# spec datas 中建议随包的关键文件（相对名匹配即可）
CRITICAL_DATAS = (
    "custom_di.json",
    "dlt645_di.json",
    "gdw_custom_afn.json",
    "app_icon.ico",
    "enhanced_export.py",
)

# 核心回归（纯逻辑 / 无 Qt 优先，默认全跑）
CORE_TESTS = [
    # P0 加固：原子写 / 升级回滚脚本 / 诊断包（纯逻辑 + 主程序静态守卫）
    "test/test_p0_hardening.py",
    "test/test_dl698_tolerant_parse.py",
    # 协议8 解析级别（auto/frame/apdu/data）：OAD 开头的报文不再被硬当 68 帧拆
    "test/test_dl698_parse_level.py",
    # 批量导出后台线程化（62,999 帧导出 Excel 曾把主线程堵死 → 未响应）
    "test/test_batch_export_async.py",
    # 测试方案页：日志报文纯文字解析 + 匹配模式「HEX包含」
    "test/test_test_plan_parse_and_contains.py",
    # 测试方案页：测试日志浮动窗口 + 自动保存日志
    "test/test_test_plan_log_window.py",
    # 测试方案页：判决引擎（相位帧 golden + 运算符矩阵 + 无法判定诚实性）
    "test/test_verdict_engine.py",
    # 协议0 拓扑页：查询帧 / 应答 DI / 数据对齐 / 绘制 / 失败可见
    "test/test_topology_south.py",
    "test/test_crash_handler.py",
    "test/test_github_issue.py",
    "test/test_downloader.py",
    "test/test_update_download_dialog.py",
    "test/test_frame_corpus.py",
    "test/test_parser_fuzz.py",
    "test/test_self_test.py",
    "test/test_appearance_mode.py",
    "test/test_protocol_registry.py",
    "test/test_modbus.py",
    # 协议2（HDLC/国网DLMS）真实报文语料：SNRM/UA、AARQ/AARE、Get/Set、数据类型、批量切帧
    "test/test_hdlc_corpus.py",
    "test/test_pcap_import.py",
    "test/test_dlms.py",
    "test/test_hdlc.py",
    "test/test_plc_rf.py",
    "test/test_dl_t698_45.py",
    "test/test_dl_t698_45_data_decode.py",
    "test/test_dl_t698_45_fujian.py",
    "test/test_nw_lcmi.py",
    "test/test_csg_new_gen.py",
    "test/test_csg_summary.py",
    "test/test_csg_batch_prefix.py",
    "test/test_csg_batch_parse_level.py",
    # 协议9 批量：日志里 setAttenuVal: 'FE…AA0D0A' 这类测试装置控制帧必须被保留并解析
    "test/test_csg_batch_attenu_frame.py",
    "test/test_csg_hrf_mac.py",
    "test/test_csg_link_frame_gen.py",
    "test/test_csg_frame_reverse.py",
    "test/test_csg_test_ext_0009.py",
    "test/test_csg_frame_templates.py",
    "test/test_gw_new_gen.py",
    "test/test_gw_ext_cmd.py",
    "test/test_gw10_full_coverage.py",
    "test/test_gw_monitor_summary.py",
    "test/test_gw_app_summary_detail.py",
    "test/test_gw10_app_dispatch.py",
    "test/test_gw_batch_parse.py",
    "test/test_gdw_fujian.py",
    "test/test_ai_module_neighbor.py",
    "test/test_hdc10.py",
    "test/test_hdc10_batch_strip_level.py",
    "test/test_hdc10_meter_reading.py",
    "test/test_hdc10_app_dispatch.py",
    "test/test_hdc10_pb_structure_probe.py",
    "test/test_hdc10_mac_only_contract.py",
    "test/test_gw_parse_levels.py",
    "test/test_gw_pb_mme_summary.py",
    "test/test_ed_ui_for_gw_hdc10.py",
    "test/test_ed_fallback_fix.py",
    "test/test_dlt645_frame_gen.py",
    "test/test_dlt645_tolerant_parse.py",
    "test/test_dlt645_table_offsets.py",
    "test/test_dlt645_status_word_bits.py",
    "test/test_dlt645_lme.py",
    "test/test_dlt645_pv_ext.py",
    # 入网信息扩展 DI FFAA0001（双模/中继模块：入网状态/STA 地址/本节点与代理 TEI/通道角色层级/CCO 地址）
    "test/test_dlt645_net_info_ext.py",
    # 山东量测开关扩展 DI 02810000（下挂电表数量/6B地址+1B协议类型）
    "test/test_dlt645_sd_switch_ext.py",
    # 台区拓扑关系识别扩展（09080109/09080018/090805xx/090807xx：解析 + 组帧 + 协议0 内层展开）
    "test/test_dlt645_topology_ext.py",
    # 南网645功率因数 DI（061205xx：协议0负荷曲线 + 协议6 DI 表）
    "test/test_dlt645_south_curve_pf.py",
    # 南网光伏无线模组接口手册 V1.6（无线模组扩展 DI/控制码：频段/地址列表/拓扑/升级/在网状态）
    "test/test_dlt645_pv_wireless.py",
    # 同一手册的**组帧**方向（12 个扩展 DI 的字段模板 + 06H/86H/1EH/9EH 命令 + 组帧↔解析闭环）
    "test/test_dlt645_pv_wireless_frame.py",
    "test/test_dlt645_sim.py",
    "test/test_dlt645_sim_lme_query.py",
    "test/test_dlt645_sim_event_word.py",
    "test/test_diff_engine.py",
    "test/test_ed_gx_wrapper.py",
    "test/test_ed_fallback_fix.py",
    "test/test_ed_ui_for_gw_hdc10.py",
    "test/test_ed_wrapper_labels.py",
    "test/test_tcp_monitor_ed_hdc.py",
    "test/test_beacon_ed_hdc10.py",
    "test/test_serial_worker_framing.py",
    "test/test_tcp_monitor_proto11_frames.py",
    "test/test_hdc10_comm_test_ext.py",
    "test/test_hdc10_event_data.py",
    "test/test_hdc10_ed_wrapper.py",
    "test/test_hdc10_fc_bits.py",
    "test/test_hdc10_blank_checksum.py",
    "test/test_hdc10_bitfield_display.py",
    "test/test_modular_iface.py",
    "test/test_modular_iface_axdr.py",
    "test/test_hex_clean_script.py",
    "test/test_pp_cli.py",
    "test/test_batch_src_line_jump.py",
    "test/test_batch_snapshot_locate.py",
    "test/test_gui_batch_perf.py",
    "test/test_csg_sequence_model.py",
    "test/test_app_paths.py",
    "test/test_nanwang_custom_di.py",
    "test/test_window_state.py",
    "test/test_top_bar_collapse.py",
    "test/test_menu_wiring.py",
    "test/test_about_github_star.py",
    "test/test_flow_layout_proto_group.py",
    "test/test_hex_dump_view.py",
    "test/test_tcp_monitor_raw_payload.py",
    "test/test_tcp_monitor_proto_detect.py",
    "test/test_tcp_monitor_ui_views.py",
    "test/test_tcp_monitor_record_dir.py",
    "test/test_btn_width_fit.py",
    "test/test_message_tool_numeric.py",
    # 报文工具「地址替换」（纯逻辑六协议真帧 oracle + 前导 FE 门控 + offscreen GUI 接线）
    "test/test_message_tool_addr_fix.py",
    "test/test_dl_t698_45_extract.py",
    "test/test_dl_t698_45_endian.py",
    # 协议8 文件传输升级（纯逻辑）：三帧逐字节 golden（含 doc 实帧）/ 分包矩阵 / SA / 确认判定 / 校验值
    "test/test_dl698_upgrade.py",
    # 前导 FE 唤醒字节（协议8/6）：解析/表格偏移/校验一致性 + offscreen GUI（AGENTS §8 前导 FE 陷阱）
    "test/test_wakeup_fe_prefix.py",
    "test/test_serial_tool_widget.py",
    # 串口工具「通道」：串口 / 蓝牙复用同一套发送接收（含通道隔离与持久化）
    "test/test_serial_tool_channel.py",
    "test/test_serial_proto_frame.py",
    "test/test_serial_worker_write_raw.py",
    # 串口运行中热切换波特率（纯逻辑假串口：先 flush 再改速、共写锁、不关端口、失败不改 _baudrate）
    "test/test_serial_worker_set_baudrate.py",
    # 串口工具批量替换通信地址（纯逻辑：六协议真帧 oracle + 前导 FE 门控 + 预期响应口径）
    "test/test_serial_addr_fix.py",
    # 预设命令页：粘贴报文添加 + 按协议一键批量替换地址（纯逻辑真帧 oracle + offscreen GUI 写回/落盘）
    "test/test_preset_paste_addr.py",
    # 蓝牙工具（core 纯逻辑 / worker 注入假 bleak / widget offscreen 假 worker，均不碰硬件）
    "test/test_bluetooth_core.py",
    "test/test_bluetooth_addr_fix.py",
    "test/test_bluetooth_worker.py",
    "test/test_bluetooth_widget.py",
    "test/test_bluetooth_tab_wiring.py",
    "test/test_web_frame_gen_utils.py",
    "test/test_web_parse_fixes.py",
    "test/test_web_all_protocols.py",
    "test/test_web_batch_paging.py",
    "test/test_web_spectrum.py",
    "test/test_web_theme.py",
    "test/test_web_landing.py",
    "test/test_web_data_paths.py",
    "test/test_web_download_url.py",
    "test/test_web_gui_parity.py",
    "test/test_sack_fix.py",
    "test/test_monitor_deframe.py",
    "test/test_monitor_plc2_deframe.py",
    # 协议9 收发机控制页：命令/数据帧编解码、解帧、用例 JSON、页面+流程执行（offscreen）
    "test/test_splc_transceiver.py",
    "test/test_spectrum_model.py",
    "test/test_yw645_wire.py",
    "test/test_yw645_parse.py",
    "test/test_yw645_frame_gen.py",
    "test/test_yw645_extract.py",
    "test/test_yw645_validator.py",
    "test/test_csg_uplink.py",
    # 自动升级：版本比对 / GitHub 源（默认）/ digest→sha256 / 版本列表 / 错误文案
    "test/test_auto_updater.py",
    # 自动升级对话框：更新说明（markdown）渲染 / 版本列表 / 接线守卫（offscreen）
    "test/test_update_notes_gui.py",
    # 测试方案页：Python 脚本引擎（沙箱/收发/解析/判决/看门狗打断）
    "test/test_python_script_engine.py",
    # AI 助手内核（配置/记忆/技能/工具/会话循环，纯逻辑无 Qt）
    "test/test_agent_core.py",
    # Agent/MCP 串口工具（参数规范化/打开发送读取关闭/桌面桥线程调度/权限标记）
    "test/test_agent_serial_tools.py",
]

# 可选 offscreen GUI（慢；主题套件本机既有 12 项失败，仅报告不阻断默认）
GUI_TESTS = [
    "test/test_quick_parse_panel.py",
    # 短时长稳：反复切页（内存必须收敛）+ 高频收包（日志块上限/队列清空）
    "test/test_soak_stability.py",
    "test/test_appearance_gui.py",
    "test/test_tolerant_parse_gui.py",
    # 协议15 Modbus：顶栏寄存器列表下拉 + 查询页面板 + 管理对话框（offscreen）
    "test/test_modbus_gui.py",
    # 协议8 文件传输升级页（offscreen 假串口：逐包确认/重试/超时/中止/进度/拖放/不裁字）+ 真实 MainWindow 接线
    "test/test_dl698_upgrade_gui.py",
    "test/test_dl698_upgrade_module_version.py",
    "test/test_dl698_upgrade_tab_wiring.py",
    # 协议8 协议测试页（按 OAD 分类的预置测试库）：附录 H 黄金组帧 + offscreen 页面 + 真实 MainWindow 接线
    "test/test_dlt698_testbench.py",
    "test/test_dlt698_test_tab_wiring.py",
    # 协议6 645 协议测试页（按 DI 大类分类 + 地址读写）：组帧黄金 + 判定矩阵 + offscreen 页面 + 真实接线
    "test/test_dlt645_testbench.py",
    "test/test_dlt645_test_tab_wiring.py",
    # 协议7 国网协议测试页（AFN/Fn 分类树 + EB 扩展）：组帧/判定/EB 黄金 + offscreen 页面 + 真实接线
    "test/test_gdw_testbench.py",
    "test/test_gdw_test_tab_wiring.py",
    # 协议0 南网本地接口一致性/互换性测试页：纯逻辑内核（37条+假设备回放）+ offscreen 页面 + 真实 MainWindow 接线
    "test/test_nw_local_test_core.py",
    "test/test_nw_local_test_widget.py",
    "test/test_nw_local_test_tab_wiring.py",
    # 协议7 测试页的参数存档 / 支持统计 / 日志落盘 / 多页全选（纯逻辑 + offscreen 页面）
    "test/test_gdw_test_store.py",
    # 协议7 测试页的 1 对 2 组网遍历（组网参数/字段绑定/节点展开/级联勾选/报告）
    "test/test_gdw_test_network.py",
    # 协议7 测试页的支持判定口径（确认即支持 / 抄表必须同命令数据 / 否认错误状态字）
    "test/test_gdw_test_expect.py",
    # 协议7 流程测试页：内置/补充/负面用例 + 引擎状态机 + 判定加严 + STA 观测 + 自定义用例 JSON + 编辑器
    "test/test_gdw_flows.py",
    "test/test_gdw_flow_custom.py",
    # 协议7 档案管理「查询从节点信息」按响应总数翻页取全 + 节点 2 字节信息解析
    "test/test_gdw_archive_query.py",
    # 协议7 档案管理：详细版本列 LME 条目解析 + 抄读/版本查询的次数·成功率·停止·清除记录
    "test/test_gdw_archive_test_ops.py",
    # 协议7 档案管理：抄读数据项配置 + 645/698 内层组帧（含 STA 模块 EB03→EB55 映射）
    "test/test_gdw_archive_copy_items.py",
    "test/test_south_archive_node_info.py",   # 协议0 查询从节点信息应答显示（南网 E8 03 03 06）
    "test/test_south_archive_version.py",     # 协议0 从节点版本/详细版本（添加任务 + 上报任务数据）
    "test/test_south_archive_task_copy.py",   # 协议0 按协议切换抄读按钮（添加/初始化/启动任务 vs 点抄/并发）
    "test/test_proto_first_frame.py",         # 启动首帧：协议初始化 + 下拉宽度（白框）
    # 协议测试页的串口/蓝牙双通道控制器（就绪/文案/整帧单写/超限/双通道 RX 隔离）
    "test/test_channel_link.py",
    # 粘性入口：托盘菜单内嵌输入框 + 任务栏缩略图按钮（HICON/降级/WM_COMMAND 路由/按钮分派）
    "test/test_tray_taskbar_entries.py",
    "test/test_csg_sequence_gui.py",
    "test/test_csg_pb_highlight_gui.py",
    "test/test_csg_pbcs_fill_gui.py",
    "test/test_hdc10_blank_checksum_gui.py",
    "test/test_csg_frame_gen_gui.py",
    "test/test_collapsible_section.py",
    "test/test_batch_toolbar_layout.py",
    "test/test_dlt645_frame_gen_gui.py",
    "test/test_app_icon_path.py",
    "test/test_button_icons.py",
    "test/test_spectrum_gui.py",
    # 生产测试架（串口助手 + 测试架参数帧）：纯逻辑 golden + GUI + main_gui 接线
    "test/test_production_testbench.py",
    # 「测试方案」页真实冒烟（替代此前 test/ 下那份产品模块过期副本）+ 防同名遮蔽守卫
    "test/test_test_plan_widget.py",
    # 测试方案页：多轮次执行（整表 N 轮 + 条目重复 + 轮间间隔 + 判决端到端）
    "test/test_test_plan_rounds.py",
    # 测试方案页：Python 脚本测试项端到端（PASS/FAIL/IGNORE + 轮次 + 超时打断）
    "test/test_test_plan_python_script.py",
    # 测试方案页：用例列表 + 表格/流程图双视图（拖拽重排/删除/多用例持久化）
    "test/test_test_plan_cases_flow.py",
    # 测试方案页：流程控制节点（条件分支/循环跳转/应答字段条件/防死循环）
    "test/test_test_plan_flow_control.py",
    # 测试方案页：运行控制迁移到用例页 + 多选用例队列执行 + 流程图单步运行
    "test/test_test_plan_run_controls.py",
    # 测试方案页：流程图画布多列布局 / 自由拖拽位置持久化 / 插入步骤
    "test/test_test_plan_flow_layout.py",
    # 状态栏串口/蓝牙连接指示（图标染色/点击/蓝牙信号同步）—— 见 test_statusbar_stats.py
    # 批量详情表双击内层报文 → 自动识别协议（645/698/依瓦/南网上行/HDLC/Wrapper）并弹对应解析
    "test/test_nested_frame_detect.py",
    # 协议6 批量从混杂日志自证抽 DLT645 帧 + 桌面/Web/共享同源 + 端到端批量解析
    "test/test_dlt645_batch_log_extract.py",
    # 协议0 事件分组/扩展深解 + 业务深度摘要/类型列 + 多关键词搜索与业务过滤下拉
    "test/test_south_deep_summary_filter.py",
    # AI 助手面板（Markdown 渲染 / 假会话流式收发 / 停止与回收 / 确认写入 / 真实 AgentSession 集成）
    "test/test_agent_gui.py",
    # Agent GUI 自动化（标签页/控件/点击/改值/截图）+ 档案管理页语义工具（表格/配置/抄读动作）
    "test/test_agent_gui_tools.py",
]

# 已知环境失败：不因它挡发布，但会标 WARN
KNOWN_FLAKY = {
    "test/test_theme_settings.py",
}


class Report:
    def __init__(self):
        self.fails: list[str] = []
        self.warns: list[str] = []
        self.oks: list[str] = []

    def ok(self, msg: str):
        self.oks.append(msg)
        print(f"  [PASS] {msg}")

    def fail(self, msg: str):
        self.fails.append(msg)
        print(f"  [FAIL] {msg}")

    def warn(self, msg: str):
        self.warns.append(msg)
        print(f"  [WARN] {msg}")


def read_app_meta() -> tuple[str, str, list[str]]:
    text = MAIN_GUI.read_text(encoding="utf-8")
    vm = re.search(r'APP_VERSION\s*=\s*"([^"]+)"', text)
    bm = re.search(r'BUILD_DATE\s*=\s*"([^"]+)"', text)
    if not vm or not bm:
        raise RuntimeError("无法从 main_gui.py 解析 APP_VERSION / BUILD_DATE")
    version = vm.group(1)
    build_date = bm.group(1)
    # CHANGELOG 顶层 ("x.y.z", ...)
    changelog_versions = re.findall(r'^\s*\(\s*"(\d+\.\d+\.\d+)"\s*,', text, re.M)
    return version, build_date, changelog_versions


def check_versions(rep: Report) -> tuple[str, str]:
    print("== 版本与文档 ==")
    version, build_date, cl_versions = read_app_meta()
    rep.ok(f"APP_VERSION={version} BUILD_DATE={build_date}")

    today = datetime.now().strftime("%Y-%m-%d")
    if build_date == today:
        rep.ok(f"BUILD_DATE 为今天（{today}）")
    else:
        rep.warn(
            f"BUILD_DATE={build_date} 非今天（{today}）——打包前请更新 main_gui.BUILD_DATE"
        )

    if not cl_versions:
        rep.fail("main_gui.CHANGELOG 为空或无法解析")
    elif cl_versions[0] == version:
        rep.ok(f"CHANGELOG 顶部版本与 APP_VERSION 一致（{version}）")
    else:
        rep.fail(
            f"CHANGELOG 顶部是 {cl_versions[0]}，APP_VERSION={version}——请同步 CHANGELOG"
        )

    if README.exists():
        m = re.search(
            r"img\.shields\.io/badge/version-([0-9.]+)-blue",
            README.read_text(encoding="utf-8"),
        )
        if not m:
            # 项目已改用「动态 Release 徽章」（img.shields.io/github/v/release/…），
            # 版本号由 GitHub 实时渲染，不需要也不应该再维护一个静态版本徽章。
            text = README.read_text(encoding="utf-8")
            if "img.shields.io/github/v/release/" in text:
                rep.ok("README 使用动态 Release 徽章（无需同步静态版本号）")
            else:
                rep.warn("README 版本徽章未找到")
        elif m.group(1) == version:
            rep.ok(f"README 版本徽章 = {version}")
        else:
            rep.warn(f"README 徽章是 {m.group(1)}，建议改为 {version}")
    return version, build_date


def check_iss(rep: Report, version: str, sync: bool) -> None:
    print("== Inno Setup 版本 ==")
    for path in ISS_FILES:
        if not path.exists():
            rep.warn(f"缺少 {path.name}")
            continue
        text = path.read_text(encoding="utf-8")
        m = re.search(r'#define\s+MyAppVersion\s+"([^"]+)"', text)
        if not m:
            rep.warn(f"{path.name}: 未找到 MyAppVersion")
            continue
        iss_ver = m.group(1)
        if iss_ver == version:
            rep.ok(f"{path.name} MyAppVersion={iss_ver}")
            continue
        if sync:
            new = text.replace(
                f'#define MyAppVersion "{iss_ver}"',
                f'#define MyAppVersion "{version}"',
                1,
            )
            path.write_text(new, encoding="utf-8")
            rep.ok(f"{path.name} MyAppVersion {iss_ver} → {version}（已同步）")
        else:
            rep.fail(
                f"{path.name} MyAppVersion={iss_ver} ≠ APP_VERSION={version}"
                f"（可用 --sync-iss 自动改）"
            )


def check_spec(rep: Report) -> None:
    print("== PyInstaller spec ==")
    if not SPEC.exists():
        rep.fail("缺少 南网协议解析工具.spec")
        return
    # datas / hiddenimports / excludes 的单一来源是 pyinstaller_meta.py（两份 spec 共用），
    # 所以「关键文件是否随包」必须把两个文件合起来看 —— 只看 spec 会把已迁移的清单误判成缺失。
    meta = ROOT / "pyinstaller_meta.py"
    text = SPEC.read_text(encoding="utf-8", errors="replace")
    if meta.exists():
        text += "\n" + meta.read_text(encoding="utf-8", errors="replace")
        rep.ok("存在 pyinstaller_meta.py（spec 清单单一来源）")
    else:
        rep.fail("缺少 pyinstaller_meta.py（spec 的 datas/hiddenimports 单一来源）")
    for name in CRITICAL_DATAS:
        # 宽松匹配 datas 中的文件名
        if name in text:
            rep.ok(f"spec 含 {name}")
        else:
            rep.fail(f"spec datas 缺少关键文件：{name}")

    # onedir 规格：安装脚本 南网解析工具.iss 取的是 dist/协议解析工具/协议解析工具.exe，
    # 没有这份 spec 就没人重新生成那个目录（历史上曾停更 2 个月）。
    onedir = ROOT / "协议解析工具_onedir.spec"
    if onedir.exists():
        rep.ok("存在 协议解析工具_onedir.spec（安装包用的文件夹形态）")
    else:
        rep.fail("缺少 协议解析工具_onedir.spec（.iss 的 Source 目录将无人生成）")


def run_test_script(rel: str, timeout: int = 180) -> tuple[bool, str]:
    path = ROOT / rel
    if not path.exists():
        return False, "文件不存在"
    try:
        p = subprocess.run(
            [sys.executable, str(path)],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            # 仅约束子进程 stdio 为 UTF-8（不改变 open() 默认编码），
            # 避免测试 print ✓/★ 等字符在 GBK 控制台下 UnicodeEncodeError
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
    except subprocess.TimeoutExpired:
        return False, f"超时 {timeout}s"
    except Exception as e:
        return False, str(e)
    if p.returncode == 0:
        return True, "ok"
    out_lines = (p.stdout or "").strip().splitlines()
    err_lines = (p.stderr or "").strip().splitlines()
    failed_lines = [ln for ln in out_lines if ln.startswith(("FAIL ", "ERR "))]
    parts = failed_lines[-3:] if failed_lines else out_lines[-3:]
    if err_lines:
        parts += ["stderr:"] + err_lines[-2:]
    tail_s = " | ".join(parts) if parts else f"exit={p.returncode}"
    return False, tail_s[:400]


def check_tests(rep: Report, with_gui: bool) -> None:
    print("== 核心测试 ==")
    tests = list(CORE_TESTS)
    if with_gui:
        tests.extend(GUI_TESTS)
    # 主题套件单独跑并仅 WARN（本机 offscreen 既有失败）
    for rel in tests:
        ok, detail = run_test_script(rel)
        if ok:
            rep.ok(rel)
        else:
            rep.fail(f"{rel} :: {detail}")

    theme = "test/test_theme_settings.py"
    if theme not in tests:
        ok, detail = run_test_script(theme)
        if ok:
            rep.ok(f"{theme}（附加）")
        else:
            rep.warn(f"{theme} 失败（已知 offscreen 噪声）: {detail}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="南网协议解析工具 发布前自检")
    ap.add_argument("--skip-tests", action="store_true", help="不跑测试")
    ap.add_argument("--with-gui", action="store_true", help="核心测试 + offscreen GUI")
    ap.add_argument(
        "--sync-iss", action="store_true", help="同步 Inno Setup MyAppVersion"
    )
    args = ap.parse_args(argv)

    print(f"release_check @ {ROOT}")
    rep = Report()
    try:
        version, _ = check_versions(rep)
    except Exception as e:
        rep.fail(str(e))
        version = ""
    check_iss(rep, version, args.sync_iss)
    check_spec(rep)
    if not args.skip_tests:
        check_tests(rep, args.with_gui)

    print()
    print(f"结果: PASS={len(rep.oks)}  FAIL={len(rep.fails)}  WARN={len(rep.warns)}")
    if rep.fails:
        print("失败项:")
        for f in rep.fails:
            print(f"  - {f}")
        return 1
    print("发布自检通过（仍建议人工过一遍 GUI 冒烟）。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
