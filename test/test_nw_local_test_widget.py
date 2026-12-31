# -*- coding: utf-8 -*-
"""南网协议测试页 —— GUI 离屏回归（假串口，不依赖真实设备）。

覆盖：
  [1] 构建：37 条、7 个分组、默认选中首条详情、未连接禁用运行
  [2] 串口接线：共享 worker 连接/断开、按钮使能、发送走 write_raw
  [3] 筛选/分组/勾选：AFN 分组、搜索、状态/属性过滤、全选/全不选
  [4] 运行：查询+确认两条通过、行状态、进度/统计、断言/证据详情、报告落盘、
      双击证据发单帧解析信号
  [5] 停止：运行中停止即收口（已停止）、断开串口即停止、未连接不启动
  [6] 超时失败、选配否认跳过、写操作确认取消时不启动
  [7] 参数对话框、配置持久化、主题切换、日志清空、cleanup 幂等

运行: python test/test_nw_local_test_widget.py   （QT_QPA_PLATFORM=offscreen）
"""

import _path_setup  # noqa: E402,F401

import os  # noqa: E402
import sys  # noqa: E402

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, QTimer, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

import shutil  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest.mock import patch  # noqa: E402

from send_frame_lib import ProtocolFrameGenerator  # noqa: E402
from nw_local_test.catalog import default_params, validate_params  # noqa: E402
from nw_local_test.frames import extract_header  # noqa: E402
from nw_local_test_widget import (  # noqa: E402
    CaseStatus, NwLocalTestWidget, NwParamsDialog, COL_ID, COL_STATUS, COL_CHECK,
)

FAILED = []
CHECKS = [0]
ROOT = Path(__file__).resolve().parent.parent
TMP = ROOT / ".nw_local_test_widget_tmp"
_QUESTION_ANSWER = {"value": QMessageBox.StandardButton.Yes}
_WARNINGS = []
_WARNING_TEXT = []


def check(name, cond, detail=""):
    CHECKS[0] += 1
    if cond:
        return True
    FAILED.append(f"{name}" + (f"\n    {detail}" if detail else ""))
    return False


def section(title):
    print()
    print(f"-- {title} " + "-" * max(0, 60 - len(title)))


def app():
    return QApplication.instance() or QApplication([])


def _question(*args, **kwargs):
    return _QUESTION_ANSWER["value"]


def _warning(*args, **kwargs):
    _WARNING_TEXT.append(str(args[2]) if len(args) > 2 else "")
    return QMessageBox.StandardButton.Ok


for _name in ("information", "critical"):
    patch.object(QMessageBox, _name, lambda *a, **k: QMessageBox.StandardButton.Ok).start()
patch.object(QMessageBox, "warning", _warning).start()
patch.object(QMessageBox, "question", _question).start()


SAMPLE_QUERY = "681500800300010300e8484c303925032513501c16"
MODE_REPORT = "682a00c00300020300e8029808000202129078563412f80700000f00010817484c30392503251350e716"
# 用户 2026-12-30 现场日志中的运行模式上报帧（校验和/长度/字段均已验证可解析）
USER_MODE_REPORT = "682A00C00300020300E8029808000202129078563412F40101000F00010817574E574E12112611ECC116"
CONFIRM_DIS = {
    "E8020101", "E8020102", "E8020103", "E8020208", "E8020201", "E8020207",
    "E8020202", "E8020209", "E8020401", "E8020402", "E8020403", "E8020404",
    "E8020405", "E8020406", "E8020701", "E8020702",
}


class FakeSerial(QObject):
    raw_data_received = Signal(bytes)
    connection_changed = Signal(bool)
    error_occurred = Signal(str)

    def __init__(self, mode="normal"):
        super().__init__()
        self.mode = mode
        self.open = True
        self.tx = []
        self.closed = False
        self.report_delay = 8

    def is_open(self):
        return self.open

    def port_name(self):
        return "COM9"

    def baudrate(self):
        return 9600

    def bytesize(self):
        return 8

    def parity(self):
        return "E"

    def stopbits(self):
        return 1

    def close_port(self):
        self.closed = True

    def _later(self, frame, delay=8):
        QTimer.singleShot(delay, lambda: self.raw_data_received.emit(frame) if self.open else None)

    def write_raw(self, data):
        if not self.open:
            return False
        data = bytes(data)
        self.tx.append(data)
        g = ProtocolFrameGenerator()
        h = extract_header(data)
        if h is None or h.dir != 0 or h.afn in (0, 6):
            return True
        if self.mode == "silent":
            return True
        if self.mode == "init_report_only" and h.afn == 1 and h.di == "E8020101":
            # 现场实测：复位后不回确认，只主动上报运行模式（可能早于或晚于可选确认等待结束）
            self._later(bytes.fromhex(MODE_REPORT), self.report_delay)
            return True
        if self.mode == "init_report_chunks" and h.afn == 1 and h.di == "E8020101":
            # 模拟串口驱动按任意字节边界分包：上报帧分三片进入页面的 raw_data_received
            raw = bytes.fromhex(USER_MODE_REPORT)
            # 第一片只有 1 字节 0x68、第二片只有长度域首字节：专打旧版「<3 字节丢帧头」缺陷
            parts = (raw[:1], raw[1:2], raw[2:])
            for i, part in enumerate(parts):
                QTimer.singleShot(self.report_delay + i * 18,
                                  lambda p=part: self.raw_data_received.emit(p) if self.open else None)
            return True
        if self.mode == "deny" and h.di == "E8020207":
            self._later(g._build_frame(0xE8, 0x01, 0x00, 0x02, data=bytes([0x0A]),
                                       dir_flag=1, prm=0, seq=h.seq))
            return True
        if h.di == "E8000301":
            b = bytearray.fromhex(SAMPLE_QUERY)
            b[5] = h.seq & 0xFF
            b[-2] = sum(b[3:-2]) & 0xFF
            self._later(bytes(b))
            return True
        if h.di in CONFIRM_DIS:
            self._later(g._build_frame(0xE8, 0x01, 0x00, 0x01, data=bytes(2),
                                       dir_flag=1, prm=0, seq=h.seq))
        return True


def _prep_tmp():
    TMP.mkdir(parents=True, exist_ok=True)
    for p in TMP.iterdir():
        if p.is_file():
            try:
                p.unlink()
            except OSError:
                pass


def new_widget(name="w.json", *, fake=None, connected=True, app_version="widget-test", fresh=True):
    cfg = TMP / name
    if fresh:
        try:
            cfg.unlink()
        except FileNotFoundError:
            pass
    w = NwLocalTestWidget(config_path=cfg, report_dir=TMP, app_version=app_version)
    if fake is not None:
        w.set_serial_worker(fake)
        if connected:
            fake.open = True
            fake.connection_changed.emit(True)
    return w


def test_deframer_partial_headers():
    section("[0] 串口分片：帧头/长度域跨原始字节块")
    app_ = app()
    w = new_widget("deframe.json")
    try:
        frame = bytes.fromhex(SAMPLE_QUERY)
        for cut in (1, 2):
            w._rx_buffer.clear()
            w._clear_log()
            w._on_raw_data(frame[:cut])
            w._on_raw_data(frame[cut:])
            txt = w.log_view.toPlainText().replace(" ", "")
            check("帧头被切在 %d 字节处仍能重组出完整帧" % cut,
                  frame.hex().upper() in txt and "空闲接收" in w.log_view.toPlainText(),
                  w.log_view.toPlainText()[:160])
        w._rx_buffer.clear()
        w._clear_log()
        for b in frame:
            w._on_raw_data(bytes([b]))
        txt = w.log_view.toPlainText().replace(" ", "")
        check("逐字节到达仍能重组出完整帧", frame.hex().upper() in txt and "空闲接收" in w.log_view.toPlainText(),
              w.log_view.toPlainText()[:160])
        # 垃圾前缀 + 分片帧头 + 紧随其后的第二帧也要连续组出
        w._rx_buffer.clear()
        w._clear_log()
        second = frame[:5] + bytes([frame[5] ^ 0xFF]) + frame[6:]
        w._on_raw_data(b"\x00\xFF\x16" + frame[:1])
        w._on_raw_data(frame[1:2])
        w._on_raw_data(frame[2:] + second[:2])
        w._on_raw_data(second[2:])
        txt = w.log_view.toPlainText().replace(" ", "")
        check("噪声前缀 + 分片帧头 + 粘包两帧均能恢复",
              frame.hex().upper() in txt and second.hex().upper() in txt,
              w.log_view.toPlainText()[:220])
    finally:
        w.cleanup()
        app_.processEvents()


def wait_until(app_, cond, timeout=4.0):
    t0 = time.time()
    while not cond() and time.time() - t0 < timeout:
        app_.processEvents()
        time.sleep(0.008)
    app_.processEvents()
    return cond()


def _pick(w, ids):
    w._model.set_all_checked(False)
    for cid in ids:
        w._model.set_checked(cid, True)
    w._apply_filters(select_first=False)


def _select(w, cid, app_):
    w._select_case_in_table(cid)
    app_.processEvents()


def test_build():
    section("[1] 页面构建")
    app_ = app()
    w = new_widget("build.json")
    try:
        check("表格 37 条", w._model.rowCount() == 37 and w._proxy.rowCount() == 37,
              f"{w._model.rowCount()}/{w._proxy.rowCount()}")
        check("分组树：全部 + 6 个 AFN 分组", w.group_tree.topLevelItemCount() == 7,
              str(w.group_tree.topLevelItemCount()))
        labels = [w.group_tree.topLevelItem(i).text(0) for i in range(w.group_tree.topLevelItemCount())]
        check("分组按 AFN 升序", labels == ["全部用例", "AFN01 初始化模块", "AFN02 管理任务", "AFN03 读参数",
                                          "AFN04 写参数", "AFN06 请求信息", "AFN07 传输文件"], str(labels))
        check("未连接：运行按钮禁用、停止禁用", not w.run_selected_btn.isEnabled()
              and not w.run_group_btn.isEnabled() and not w.run_all_btn.isEnabled()
              and not w.stop_btn.isEnabled())
        check("默认首条执行序为 1（时间应答）", w._selected_case_id == "CSG-LI-0601", str(w._selected_case_id))
        check("详情标题显示编号/名称", "时间应答" in w.detail_title.text() and "CSG-LI-0601" in w.detail_title.text())
        check("说明页含依据/目的/步骤", "标准依据" in w.info_view.toPlainText()
              and "目的/说明" in w.info_view.toPlainText() and "步骤" in w.info_view.toPlainText())
        check("未运行断言页列计划检查项", "尚未运行" in w.assert_view.toPlainText()
              and "帧结构/校验合法" in w.assert_view.toPlainText())
        check("证据页空态提示", w.evidence_view.rowCount() == 1 and "尚无收发证据" in w.evidence_view.item(0, 2).text())
        check("默认全选 37、统计文本含未测/通过", len(w._model.checked_ids()) == 37
              and "未测" in w.stats_label.text())
        check("用例包标签含 37 条", "37" in w.suite_label.text(), w.suite_label.text())
        check("列头与列数", w._model.columnCount() == 7 and w.table.model() is w._proxy)
        check("配置不会在仅打开页面时创建", not (TMP / "build.json").exists())
    finally:
        w.cleanup()
        app_.processEvents()


def test_serial_and_theme():
    section("[2] 串口接线与主题")
    app_ = app()
    fake = FakeSerial()
    w = new_widget("serial.json", fake=fake, connected=True)
    try:
        check("连接后运行按钮启用、停止禁用", w.run_all_btn.isEnabled() and w.run_selected_btn.isEnabled()
              and not w.stop_btn.isEnabled())
        check("连接标签显示端口/波特率", "串口已连接" in w.serial_status_label.text()
              and "COM9" in w.serial_status_label.text() and "9600" in w.serial_status_label.text(),
              w.serial_status_label.text())
        # 断开
        fake.open = False
        fake.connection_changed.emit(False)
        app_.processEvents()
        check("断开后按钮禁用、标签更新", not w.run_all_btn.isEnabled()
              and "串口未连接" in w.serial_status_label.text() and not w._connected)
        # 重新连接
        fake.open = True
        fake.connection_changed.emit(True)
        app_.processEvents()
        check("重连后按钮恢复", w.run_all_btn.isEnabled() and w._connected)
        # 主题
        w.restyle_for_theme(True)
        check("深色主题写入 _dark 与样式", w._dark is True and "#1E1F22" in w.styleSheet() and w._model._dark is True)
        w.restyle_for_theme(False)
        check("浅色主题切回", w._dark is False and "#FFFFFF" in w.styleSheet() and w._model._dark is False)
        # 共享串口对象保持、cleanup 不关闭
        worker_ref = w._serial_worker
        w.cleanup()
        w.cleanup()
        check("cleanup 幂等、不关共享串口", fake.closed is False and w._serial_worker is None)
        check("cleanup 后串口信号已断开（断开事件不再影响页面）",
              w._connected is False)
        worker_ref.connection_changed.emit(True)
        app_.processEvents()
        check("cleanup 后不响应原串口信号", w._connected is False)
    finally:
        try:
            w.cleanup()
        except Exception:
            pass
        app_.processEvents()


def test_filters_and_persistence():
    section("[3] 筛选/分组/勾选/持久化")
    app_ = app()
    w = new_widget("persist.json")
    try:
        # 分组
        w.group_tree.setCurrentItem(w._group_tree_items["AFN07 传输文件"])
        app_.processEvents()
        check("点击 AFN07 分组后仅 5 条", w._proxy.rowCount() == 5, str(w._proxy.rowCount()))
        rows = [w._proxy.mapToSource(w._proxy.index(r, 0)).row() for r in range(w._proxy.rowCount())]
        check("分组过滤结果正确", all(w._cases[r]["group"].startswith("AFN07") for r in rows))
        w.group_tree.setCurrentItem(w._group_tree_items[""])
        app_.processEvents()
        check("回到全部用例 37 条", w._proxy.rowCount() == 37)
        # 搜索
        w.search_edit.setText("文件")
        app_.processEvents()
        check("搜索「文件」过滤出文件传输相关用例", w._proxy.rowCount() >= 5
              and all("文件" in (w._model.case_at(w._proxy.mapToSource(w._proxy.index(r, 0)).row())["name"])
                      if True else True for r in range(w._proxy.rowCount())),
              str(w._proxy.rowCount()))
        w.search_edit.setText("不存在关键字xyz")
        app_.processEvents()
        check("搜索无结果时表格为空且详情提示", w._proxy.rowCount() == 0 and "没有用例" in w.info_view.toPlainText())
        w.search_edit.setText("")
        app_.processEvents()
        # 属性
        w.attr_combo.setCurrentText("选配")
        app_.processEvents()
        check("属性=选配只有多播任务", w._proxy.rowCount() == 1
              and w._proxy.mapToSource(w._proxy.index(0, 0)).isValid()
              and w._model.case_at(w._proxy.mapToSource(w._proxy.index(0, 0)).row())["id"] == "CSG-LI-0207")
        w.attr_combo.setCurrentText("只读")
        app_.processEvents()
        n_read = w._proxy.rowCount()
        check("属性=只读条数与模型一致", n_read == 16, str(n_read))
        w.attr_combo.setCurrentText("全部属性")
        app_.processEvents()
        w.status_combo.setCurrentText("通过")
        app_.processEvents()
        check("初始状态=通过时无行", w._proxy.rowCount() == 0)
        w.status_combo.setCurrentText("全部状态")
        app_.processEvents()
        # 全选/全不选
        w.select_none_btn.click()
        app_.processEvents()
        check("全不选", len(w._model.checked_ids()) == 0)
        w.select_all_btn.click()
        app_.processEvents()
        check("全选", len(w._model.checked_ids()) == 37)
        _pick(w, ["CSG-LI-0301", "CSG-LI-0308"])
        check("仅勾选 2 条", len(w._model.checked_ids()) == 2)
        w.group_tree.setCurrentItem(w._group_tree_items["AFN03 读参数"])
        app_.processEvents()
        w.search_edit.setText("从节点")
        app_.processEvents()
        w.attr_combo.setCurrentText("必测")
        app_.processEvents()
        # 写盘（筛选/勾选信号会自动保存；确保落盘）
        w._persist_config()
    finally:
        w.cleanup()
        app_.processEvents()
    stored = __import__("json").loads((TMP / "persist.json").read_text(encoding="utf-8"))
    check("配置已落盘含勾选与筛选", stored.get("checked") == ["CSG-LI-0301", "CSG-LI-0308"]
          and stored.get("group") == "AFN03 读参数" and stored.get("search") == "从节点"
          and stored.get("attr_filter") == "必测", str(stored)[:260])
    w2 = new_widget("persist.json", fresh=False)
    try:
        check("重开页面恢复勾选", w2._model.checked_ids() == ["CSG-LI-0301", "CSG-LI-0308"])
        check("重开页面恢复分组/搜索/属性", w2._group_filter == "AFN03 读参数"
              and w2.search_edit.text() == "从节点" and w2.attr_combo.currentText() == "必测")
        check("重开后筛选行数一致（AFN03 中含「从节点」的 4 条）", w2._proxy.rowCount() == 4,
              str(w2._proxy.rowCount()))
    finally:
        w2.cleanup()
        app_.processEvents()
    # 损坏配置回落默认
    (TMP / "persist.json").write_text("{bad json", encoding="utf-8")
    w3 = new_widget("persist.json", fresh=False)
    try:
        check("损坏配置回落默认全选/37 条", len(w3._model.checked_ids()) == 37 and w3._group_filter == ""
              and w3.search_edit.text() == "")
    finally:
        w3.cleanup()
        app_.processEvents()


def test_params_dialog():
    section("[7a] 参数对话框")
    app_ = app()
    dlg = NwParamsDialog(default_params(), False, False)
    params, auto_t, auto_r = dlg.values()
    check("对话框默认值完整", params["master_addr"] == "123456789012" and validate_params(params) == []
          and auto_t is False and auto_r is False)
    dlg._edits["master_addr"].setText("BAD")
    _WARNING_TEXT.clear()
    dlg.accept()
    check("非法地址阻止接受并警告", dlg.result() != dlg.DialogCode.Accepted and len(_WARNING_TEXT) == 1,
          str(dlg.result()))
    dlg._edits["master_addr"].setText("AABBCCDDEEFF")
    dlg._edits["request_timeout_ms"].setValue(6000)
    dlg.auto_time_check.setChecked(True)
    dlg.accept()
    check("修正后接受并回传值", dlg.result() == dlg.DialogCode.Accepted
          and dlg.values()[0]["master_addr"] == "AABBCCDDEEFF"
          and dlg.values()[0]["request_timeout_ms"] == 6000 and dlg.values()[1] is True)
    dlg._restore_defaults()
    check("恢复默认参数", dlg._edits["master_addr"].text() == "123456789012"
          and dlg._edits["request_timeout_ms"].value() == 5000)
    dlg.deleteLater()
    app_.processEvents()


def test_run_query_and_confirm():
    section("[4] 运行：查询 + 确认")
    app_ = app()
    fake = FakeSerial()
    w = new_widget("run.json", fake=fake, connected=True)
    try:
        _pick(w, ["CSG-LI-0301", "CSG-LI-0101"])
        signals = []
        w.frame_to_single_parse.connect(lambda s: signals.append(s))
        w._run_selected()
        check("启动后进入运行态、停止可用", w._testing and w.stop_btn.isEnabled() and not w.run_all_btn.isEnabled())
        ok = wait_until(app_, lambda: not w._testing)
        check("两条用例在 4 秒内跑完", ok, w.progress_label.text())
        r1 = w._results.get("CSG-LI-0301")
        r2 = w._results.get("CSG-LI-0101")
        check("查询版本通过", r1 is not None and r1.status == "通过", getattr(r1, "message", "None"))
        check("档案初始化通过", r2 is not None and r2.status == "通过", getattr(r2, "message", "None"))
        check("进度到 100、标签为本轮完成", w.progress_bar.value() == 100 and w.progress_label.text() == "本轮完成",
              f"{w.progress_bar.value()} {w.progress_label.text()}")
        check("统计显示通过 2", "通过 2" in w.stats_label.text() and "失败 0" in w.stats_label.text(),
              w.stats_label.text())
        check("两帧均经共享串口 write_raw 发出", len(fake.tx) == 2 and fake.tx[0].hex().upper().startswith("680C00400301010300E8"),
              [x.hex().upper() for x in fake.tx])
        # 表格状态
        row_ok = w._model.row_for_id("CSG-LI-0301")
        check("表格状态列显示通过", "通过" in str(w._model.data(w._model.index(row_ok, COL_STATUS))),
              str(w._model.data(w._model.index(row_ok, COL_STATUS))))
        # 选中查询用例查看详情
        _select(w, "CSG-LI-0301", app_)
        check("断言页展示逐条通过结果", "通过" in w.assert_view.toPlainText()
              and "帧结构/校验合法" in w.assert_view.toPlainText() and "厂商代码" in w.assert_view.toPlainText(),
              w.assert_view.toPlainText()[:200])
        check("证据表有 TX/RX 两行", w.evidence_view.rowCount() == 2, str(w.evidence_view.rowCount()))
        check("证据行含报文 HEX", bool(w.evidence_view.item(0, 3).text()) and len(w.evidence_view.item(0, 3).text()) > 20)
        w._on_evidence_double_clicked(0, 3)
        check("双击证据发 frame_to_single_parse（带空格 HEX）", len(signals) == 1
              and signals[0].startswith("68 ") and signals[0].endswith(" 16"), signals[:1])
        # 报告
        hp, jp = w._last_report_paths
        check("运行结束自动生成 HTML/JSON", hp.is_file() and jp.is_file(), f"{hp} {jp}")
        rep = __import__("json").loads(jp.read_text(encoding="utf-8"))
        check("报告元信息/统计/用例数正确", rep["meta"]["software_version"] == "widget-test"
              and rep["meta"]["suite_version"] == "1.0" and rep["summary"]["total"] == 2
              and rep["summary"]["通过"] == 2 and len(rep["cases"]) == 2, str(rep["summary"]))
        check("报告含串口参数与断言证据", rep["meta"]["serial"].get("port") == "COM9"
              and any(c.get("assertions") for c in rep["cases"])
              and any(c.get("evidence") for c in rep["cases"]))
        # 状态筛选 通过
        w.status_combo.setCurrentText("通过")
        app_.processEvents()
        check("状态筛选通过=2 行", w._proxy.rowCount() == 2, str(w._proxy.rowCount()))
        w.status_combo.setCurrentText("未测")
        app_.processEvents()
        check("状态筛选未测=剩余行", w._proxy.rowCount() == 35, str(w._proxy.rowCount()))
        w.status_combo.setCurrentText("全部状态")
        _select(w, "CSG-LI-0301", app_)
        app_.processEvents()
        # 日志
        log_text = w.log_view.toPlainText()
        check("运行日志含 TX/RX/断言/报告路径", "TX " in log_text and "RX " in log_text
              and "断言[" in log_text and "报告已生成" in log_text)
        n_before = len(w._log_lines)
        w.clear_log_btn.click()
        app_.processEvents()
        check("清空日志", len(w._log_lines) == 0 and w.log_view.toPlainText() == "")
        check("清空日志后仍保留用例结果", w._results["CSG-LI-0301"].status == "通过")
    finally:
        w.cleanup()
        app_.processEvents()


def test_stop_disconnect_timeout():
    section("[5][6] 停止 / 断线 / 超时 / 选配跳过 / 取消写操作")
    app_ = app()
    # 运行中停止
    fake = FakeSerial("silent")
    w = new_widget("stop.json", fake=fake, connected=True)
    try:
        _pick(w, ["CSG-LI-0301"])
        w._run_selected()
        t0 = time.time()
        while time.time() - t0 < 0.2:
            app_.processEvents()
            time.sleep(0.008)
        check("静默设备下仍在等待", w._testing and w._current_runner is not None)
        w.stop_btn.click()
        app_.processEvents()
        res = w._results.get("CSG-LI-0301")
        check("点击停止后立即结束（已停止）", not w._testing and res is not None and res.status == "已停止",
              f"testing={w._testing} status={getattr(res, 'status', None)}")
        check("停止后按钮/标签/进度", w.stop_btn.isEnabled() is False and w.run_all_btn.isEnabled()
              and "已停止" in w.progress_label.text(), w.progress_label.text())
        check("停止用例不产生失败断言", res is not None and not any(a.ok is False for a in res.assertions))
        check("停止本轮报告仍生成", w._last_report_paths[0].is_file())
    finally:
        w.cleanup()
        app_.processEvents()
    # 断线停止
    fake = FakeSerial("silent")
    w = new_widget("disconnect.json", fake=fake, connected=True)
    try:
        _pick(w, ["CSG-LI-0301"])
        w._run_selected()
        app_.processEvents()
        check("运行中", w._testing)
        fake.open = False
        fake.connection_changed.emit(False)
        app_.processEvents()
        res = w._results.get("CSG-LI-0301")
        check("断线后运行立即停止、按钮禁用", not w._testing and res is not None
              and res.status == "已停止" and not w.run_all_btn.isEnabled(),
              f"testing={w._testing} status={getattr(res, 'status', None)} conn={w._connected}")
    finally:
        w.cleanup()
        app_.processEvents()
    # 超时失败
    fake = FakeSerial("silent")
    w = new_widget("timeout.json", fake=fake, connected=True)
    try:
        w._params["request_timeout_ms"] = 150
        _pick(w, ["CSG-LI-0301"])
        w._run_selected()
        ok = wait_until(app_, lambda: not w._testing, 3.0)
        res = w._results.get("CSG-LI-0301")
        check("超时后自动结束为失败", ok and res is not None and res.status == "失败"
              and "超时" in res.message, f"{getattr(res, 'status', None)} {getattr(res, 'message', '')}")
        check("失败状态写入表格与统计", "失败" in w.stats_label.text()
              and "失败" in str(w._model.data(w._model.index(w._model.row_for_id("CSG-LI-0301"), COL_STATUS))))
        rep = __import__("json").loads(w._last_report_paths[1].read_text(encoding="utf-8"))
        check("报告的失败统计=1 且含超时断言", rep["summary"]["失败"] == 1
              and any(a.get("ok") is False for c in rep["cases"] for a in c.get("assertions", [])))
    finally:
        w.cleanup()
        app_.processEvents()
    # 选配否认 → 跳过
    fake = FakeSerial("deny")
    w = new_widget("skip.json", fake=fake, connected=True)
    try:
        _pick(w, ["CSG-LI-0207"])
        w._run_selected()
        ok = wait_until(app_, lambda: not w._testing)
        res = w._results.get("CSG-LI-0207")
        check("添加多播任务被否认 → 跳过", ok and res is not None and res.status == "跳过",
              f"{getattr(res, 'status', None)} {getattr(res, 'message', '')}")
        check("跳过不算失败", "失败 0" in w.stats_label.text() and "跳过 1" in w.stats_label.text(),
              w.stats_label.text())
    finally:
        w.cleanup()
        app_.processEvents()
    # 写操作确认取消 → 不启动
    fake = FakeSerial()
    w = new_widget("cancel.json", fake=fake, connected=True)
    try:
        _pick(w, ["CSG-LI-0101"])
        _QUESTION_ANSWER["value"] = QMessageBox.StandardButton.No
        w._run_selected()
        app_.processEvents()
        check("写操作确认选「否」不启动运行", not w._testing and not w._results and not fake.tx)
        _QUESTION_ANSWER["value"] = QMessageBox.StandardButton.Yes
    finally:
        _QUESTION_ANSWER["value"] = QMessageBox.StandardButton.Yes
        w.cleanup()
        app_.processEvents()
    # 未连接不启动
    w = new_widget("noconn.json", fake=None)
    try:
        _WARNING_TEXT.clear()
        w.run_all_btn.click()
        app_.processEvents()
        # 直接调用也会被阻止（按钮禁用，但走公开入口再验证）
        w._run_all()
        app_.processEvents()
        check("未连接时运行不启动并提示", not w._testing and len(_WARNING_TEXT) >= 1, str(_WARNING_TEXT))
        check("未连接时不发出任何报文", not w._results)
    finally:
        w.cleanup()
        app_.processEvents()


def test_cleanup_and_log_persist():
    section("[7b] 附加：配置保存/清理")
    app_ = app()
    fake = FakeSerial()
    w = new_widget("extra.json", fake=fake, connected=True)
    try:
        w._params["master_addr"] = "AABBCCDDEEFF"
        w._auto_reply_reports = True
        w._dirty_config = True
        w.cleanup()
        app_.processEvents()
        stored = __import__("json").loads((TMP / "extra.json").read_text(encoding="utf-8"))
        check("参数与自动应答开关持久化", stored["params"]["master_addr"] == "AABBCCDDEEFF"
              and stored["auto_reply_reports"] is True, str(stored.get("params", {}))[:120])
        # 新页读取
        w2 = NwLocalTestWidget(config_path=TMP / "extra.json", report_dir=TMP)
        try:
            check("新页加载持久化参数", w2._params["master_addr"] == "AABBCCDDEEFF"
                  and w2._auto_reply_reports is True)
        finally:
            w2.cleanup()
            app_.processEvents()
    finally:
        w.cleanup()
        app_.processEvents()


def test_hardware_init_race():
    section("[8] 现场时序：复位无确认、运行模式上报早到/晚到")
    app_ = app()
    for label, report_delay, expect_backtrack in (
        ("复位后 300ms 才上报（可选确认等待已超时）", 300, False),
        ("复位后 50ms 先上报（早于可选确认等待结束）", 50, True),
    ):
        fake = FakeSerial("init_report_only")
        fake.report_delay = report_delay
        w = new_widget("race_%d.json" % report_delay, fake=fake, connected=True)
        try:
            w._params["request_timeout_ms"] = 100
            w._params["mode_report_timeout_ms"] = 1500
            _pick(w, ["CSG-LI-0104"])
            w._run_selected()
            ok = wait_until(app_, lambda: not w._testing, 4.0)
            res = w._results.get("CSG-LI-0104")
            check(f"{label} → 硬件初始化通过", ok and res is not None and res.status == "通过",
                  f"{getattr(res, 'status', None)} {getattr(res, 'message', '')}")
            check(f"{label} → 无确认不判失败（可选断言只记未判定）",
                  res is not None and any(a.ok is None and not a.required for a in res.assertions)
                  and not any(a.ok is False and a.required for a in res.assertions))
            check(f"{label} → 运行模式上报被采纳为证据",
                  res is not None and any("E8000302" in e.parsed_summary or "等待模块主动上报" in e.note
                                          for e in res.evidence))
            if expect_backtrack:
                check(f"{label} → 记录回溯匹配证据", res is not None
                      and any("回溯匹配" in e.note for e in res.evidence),
                      str([e.note for e in res.evidence]))
            check(f"{label} → 报告写入通过统计", bool(w._last_report_paths[1].is_file())
                  and "\"通过\": 1" in w._last_report_paths[1].read_text(encoding="utf-8"))
        finally:
            w.cleanup()
            app_.processEvents()
    # —— 驱动层原始字节按片到达（用户日志中的真实上报帧，帧头分两片），业务层应重组并回溯匹配 ——
    fake = FakeSerial("init_report_chunks")
    fake.report_delay = 20
    w = new_widget("race_chunks.json", fake=fake, connected=True)
    try:
        w._params["request_timeout_ms"] = 120
        w._params["mode_report_timeout_ms"] = 1500
        _pick(w, ["CSG-LI-0104"])
        w._run_selected()
        ok = wait_until(app_, lambda: not w._testing, 4.0)
        res = w._results.get("CSG-LI-0104")
        check("真实日志上报帧按 1/1/… 字节分包进入 raw_data_received → 用例通过",
              ok and res is not None and res.status == "通过",
              f"{getattr(res, 'status', None)} {getattr(res, 'message', '')}")
        check("分包重组后的上报被回溯匹配（业务层未丢弃驱动层已收字节）",
              res is not None and any("回溯匹配" in e.note for e in res.evidence)
              and any("E8000302" in e.parsed_summary for e in res.evidence),
              str([(e.direction, e.note[:30]) for e in res.evidence]) if res is not None else "no result")
        check("分包上报的业务字段可解析（本地通信模式字）",
              res is not None and any(a.ok is True and "本地通信模式字" in a.name for a in res.assertions),
              str([(a.name, a.ok) for a in res.assertions]) if res is not None else "no result")
    finally:
        w.cleanup()
        app_.processEvents()


def main():
    _prep_tmp()
    tests = [
        ("[0] 串口分片重组", test_deframer_partial_headers),
        ("[1] 页面构建", test_build),
        ("[2] 串口接线与主题", test_serial_and_theme),
        ("[3] 筛选/分组/勾选/持久化", test_filters_and_persistence),
        ("[7a] 参数对话框", test_params_dialog),
        ("[4] 运行：查询+确认", test_run_query_and_confirm),
        ("[5][6] 停止/断线/超时/跳过", test_stop_disconnect_timeout),
        ("[7b] 配置/清理", test_cleanup_and_log_persist),
        ("[8] 复位确认缺失/上报早晚竞态", test_hardware_init_race),
    ]
    failures_before = len(FAILED)
    for name, fn in tests:
        before = len(FAILED)
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            import traceback
            FAILED.append(f"{name} 抛异常：{type(exc).__name__}: {exc}\n{traceback.format_exc()}")
        print(("OK   " if len(FAILED) == before else "FAIL ") + name)
    shutil.rmtree(TMP, ignore_errors=True)
    print()
    if FAILED:
        print(f"失败 {len(FAILED)} 项 / 共 {CHECKS[0]} 项检查")
        for item in FAILED:
            print(" - " + item)
        return 1
    print(f"全部通过：{CHECKS[0]} 项检查")
    return 0


if __name__ == "__main__":
    sys.exit(main())
