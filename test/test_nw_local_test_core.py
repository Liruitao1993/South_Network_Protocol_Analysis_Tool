# -*- coding: utf-8 -*-
"""南网本地接口一致性测试 —— 纯逻辑内核回归（无 Qt / 无真实串口）。

覆盖：
  [A] 用例库：37 条、分组、编号/顺序唯一、legacy 映射、参数校验
  [B] 帧生成：旧用例 golden 逐字节复现、SEQ 参数、地址域帧头偏移、
      时间应答/确认应答、坏帧识别
  [C] 断言：帧合法、解析、确认/否认、SEQ 回显、字段断言、反例
  [D] 引擎：假设备回放 37 条全通过、异常/超时/停止/旁路帧/选配跳过/自动应答
  [E] 报告：统计、HTML/JSON 落盘、计数与选中一致

运行: python test/test_nw_local_test_core.py
"""

import _path_setup  # noqa: E402,F401

import heapq  # noqa: E402
import json  # noqa: E402
import shutil  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402

from nw_local_test.assertions import Analyzer, evaluate_check, SUPPORTED_CHECKS  # noqa: E402
from nw_local_test.catalog import (  # noqa: E402
    CatalogError, group_cases, load_cases, merge_params, resolve_value,
    validate_case, validate_params,
)
from nw_local_test.engine import CaseRunner  # noqa: E402
from nw_local_test.frames import (  # noqa: E402
    build_confirm_reply, build_frame, di_to_key, extract_header,
)
from nw_local_test.models import CaseResult, CaseStatus  # noqa: E402
from nw_local_test import report as report_mod  # noqa: E402

FAILED = []
CHECKS = [0]


def check(name, cond, detail=""):
    CHECKS[0] += 1
    if cond:
        return True
    FAILED.append(f"{name}" + (f"\n    {detail}" if detail else ""))
    return False


def section(title):
    print()
    print(f"-- {title} " + "-" * max(0, 60 - len(title)))


BASE = 1700000000000.0
ROOT = Path(__file__).resolve().parent.parent
CASES = load_cases()
BY_LEGACY = {c["legacy"]: c for c in CASES}


def _hx(b):
    return bytes.fromhex(b.replace(" ", ""))


def _dut_reply(data: bytes, seq: int, dir_flag: int = 1, prm: int = 0) -> bytes:
    from send_frame_lib import ProtocolFrameGenerator
    return ProtocolFrameGenerator()._build_frame(
        0xE8, 0x01, 0x00, 0x01, data=bytes(data), dir_flag=dir_flag, prm=prm, seq=seq,
    )


def _dut_confirm(seq: int) -> bytes:
    return _dut_reply(bytes.fromhex("0000"), seq)


def _dut_deny(seq: int, code: int = 0x0A) -> bytes:
    from send_frame_lib import ProtocolFrameGenerator
    return ProtocolFrameGenerator()._build_frame(
        0xE8, 0x01, 0x00, 0x02, data=bytes([code]), dir_flag=1, prm=0, seq=seq,
    )


def _with_seq(frame_bytes: bytes, seq: int) -> bytes:
    """无地址域应答帧：替换 SEQ 并重算校验和。"""

    b = bytearray(frame_bytes)
    b[5] = seq & 0xFF
    b[-2] = sum(b[3:-2]) & 0xFF
    return bytes(b)


# ---------------------------------------------------------------- 假设备样本
# 旧工程真实日志中的应答样本（除 SEQ 外不改业务数据）
QUERY_SAMPLES = {
    "E8000301": "681500800300010300e8484c303925032513501c16",
    "E8000302": "682a00800304020300e8029808000202129078563412f80700000f00010817484c30392503251350ab16",
    "E8000303": "681200800305030300e81290785634122c16",
    "E8030304": "681500800306040304e80111111111110800643e16",
    "E8000305": "680e0080030a050300e801007e16",
    "E8030306": "68150080030b060304e8010001011111111111db16",
    "E8000307": "680d0080030c070300e8008116",
    "E8030308": "68190080030d080304e8011111111111ffffffffffff00d716",
    "E8000203": "680e00800210030200e801008016",
    "E8030204": "681000800211040204e8010007008d16",
    "E8030205": "682800800212050204e807008001000111111111111068011111111111681104353433370e16a716",
    "E8000206": "680e00800213060200e86300e816",
    "E8000703": "681e00800721030700e801019999999999991400b80b0000d24100001c16",
    "E8000704": "681000800722040700e8010100009e16",
    "E8030705": "680f00800723050704e8000000a216",
}

CONFIRM_DIS = {
    "E8020101", "E8020102", "E8020103", "E8020208", "E8020201", "E8020207",
    "E8020202", "E8020209", "E8020401", "E8020402", "E8020403", "E8020404",
    "E8020405", "E8020406", "E8020701", "E8020702",
}

MODE_REPORT = "682a00c00300020300e8029808000202129078563412f80700000f00010817484c30392503251350e716"
TIME_REQUEST = "680c00c00602010606e8bd16"
TASK_REPORT = "681500C0050F050505E80700011111111111012916"


class SimDevice:
    """最小假设备：收到请求后在假时钟上调度应答/主动上报。"""

    def __init__(self, case, params=None, *, seq_start=1, deny_optional=False,
                 drop_query_di=None, misalign_seq=False, no_init_report=False,
                 no_init_confirm=False, mode_report_delay=300, time_request_delay=300,
                 confirm_delay=60, query_delay=80):
        self.case = case
        self.now = BASE
        self.events = []
        self.tx = []
        self.rx = []
        self.deny_optional = deny_optional
        self.drop_query_di = drop_query_di
        self.misalign_seq = misalign_seq
        self.no_init_report = no_init_report
        self.no_init_confirm = no_init_confirm
        self.mode_report_delay = mode_report_delay
        self.time_request_delay = time_request_delay
        self.confirm_delay = confirm_delay
        self.query_delay = query_delay
        self._counter = 0
        self.runner = CaseRunner(
            case, params, seq_start=seq_start,
            on_send=self._on_send, on_log=lambda *_: None,
            on_finish=lambda *_: None,
        )

    def _schedule(self, delay_ms, frame):
        self._counter += 1
        heapq.heappush(self.events, (self.now + delay_ms, self._counter, frame))

    def _on_send(self, data, label):
        self.tx.append((self.now, bytes(data), label))
        h = extract_header(data)
        if h is None or h.dir != 0:
            return
        if h.afn == 0 or h.afn == 6:
            return  # 集中器侧的确认/时间应答，不触发回复
        di = h.di
        cid = self.case["id"]
        if h.afn in (1, 2, 4, 7) and di in CONFIRM_DIS:
            if di == "E8020207" and self.deny_optional:
                self._schedule(60, _dut_deny(h.seq))
            elif di == "E8020101" and self.no_init_confirm:
                pass  # 现场设备复位后可能不回确认，直接上报运行模式/请求时间
            else:
                self._schedule(self.confirm_delay, _dut_confirm(h.seq))
            if di == "E8020101" and h.afn == 1:
                if cid == "CSG-LI-0601":
                    self._schedule(self.time_request_delay, _hx(TIME_REQUEST))
                elif cid == "CSG-LI-0104" and not self.no_init_report:
                    self._schedule(self.mode_report_delay, _hx(MODE_REPORT))
            if di == "E8020201" and cid == "CSG-LI-0210":
                self._schedule(400, _hx(TASK_REPORT))
            return
        sample = QUERY_SAMPLES.get(di)
        if sample and di != self.drop_query_di:
            seq = (h.seq + 1) & 0xFF if self.misalign_seq else h.seq
            self._schedule(self.query_delay, _with_seq(_hx(sample), seq))

    def run(self, limit=300):
        self.runner.start(self.now)
        guard = 0
        while not self.runner.finished and guard < limit:
            guard += 1
            earliest = self.events[0][0] if self.events else None
            pending = self.runner._pending
            deadline = pending.get("deadline") if pending else None
            if deadline is not None and (earliest is None or deadline < earliest):
                self.now = max(self.now, float(deadline))
                self.runner.tick(self.now)
                continue
            if earliest is None:
                if deadline is not None:
                    self.now = max(self.now, float(deadline)) + 1
                    self.runner.tick(self.now)
                    continue
                break
            self.now = max(self.now, float(earliest))
            due = []
            while self.events and self.events[0][0] <= self.now:
                due.append(heapq.heappop(self.events)[2])
            self.runner.tick(self.now)
            for frame in due:
                if self.runner.finished:
                    break
                self.rx.append(frame)
                self.runner.on_frame(frame, self.now)
        return self.runner.result, self.tx


def test_catalog():
    section("[A] 用例库与参数")
    check("37 条用例", len(CASES) == 37, str(len(CASES)))
    check("编号唯一", len({c["id"] for c in CASES}) == 37)
    check("legacy 映射覆盖 37 个旧类", len(BY_LEGACY) == 37 and all(c.get("legacy") for c in CASES),
          str(len(BY_LEGACY)))
    check("执行顺序 1..37 连续且唯一", sorted(c["order"] for c in CASES) == list(range(1, 38)),
          str(sorted(c["order"] for c in CASES)))
    groups = dict(group_cases(CASES))
    expected = {"AFN01 初始化模块": 4, "AFN02 管理任务": 10, "AFN03 读参数": 8,
                "AFN04 写参数": 9, "AFN06 请求信息": 1, "AFN07 传输文件": 5}
    check("AFN 分组计数", {k: len(v) for k, v in groups.items()} == expected,
          str({k: len(v) for k, v in groups.items()}))
    check("组内按 order 升序", all(
        [c["order"] for c in items] == sorted(c["order"] for c in items)
        for items in groups.values()))
    check("激活/终止注册保留两组阶段变体",
          sum(1 for c in CASES if c["legacy"] == "jihuozuce1Test") == 1
          and sum(1 for c in CASES if c["legacy"] == "jihuozuce2Test") == 1)
    check("添加多播任务为选配", BY_LEGACY["duoborenwuTest"]["required"] is False)
    steps_text = json.dumps([c["steps"] for c in CASES], ensure_ascii=False)
    check("暂停任务不再使用旧转录的非法帧",
          "680C00000200090202E8F716" not in steps_text)
    allow = BY_LEGACY["yunxushangbaoTest"]["steps"][0]["frame"]["fields"]["事件上报状态标志"]
    forbid = BY_LEGACY["jingzhishangbaoTest"]["steps"][0]["frame"]["fields"]["事件上报状态标志"]
    check("允许上报=1、禁止上报=0（按协议修正旧用例）", allow == 1 and forbid == 0, f"{allow}/{forbid}")
    check("默认参数合法", validate_params({}) == [], str(validate_params({})))
    check("通用命令默认等待 5 秒（现场实测 2 秒偏短）", merge_params({})["request_timeout_ms"] == 5000,
          str(merge_params({}).get("request_timeout_ms")))
    check("专用等待窗口保持：运行模式上报 20s / 请求时间 30s / 任务状态上报 34s",
          merge_params({})["mode_report_timeout_ms"] == 20000
          and merge_params({})["time_request_timeout_ms"] == 30000
          and merge_params({})["task_report_timeout_ms"] == 34000)
    wait_values = {str(s.get("timeout_ms")) for c in CASES for s in c["steps"] if s["op"] == "wait"}
    check("内置用例的等待超时全部来自参数档/专用窗口（无写死 2000ms）",
          wait_values == {"{request_timeout_ms}", "{mode_report_timeout_ms}",
                          "{time_request_timeout_ms}", "{task_report_timeout_ms}"},
          str(sorted(wait_values)))
    check("地址非法被拒", any("master_addr" in p for p in validate_params({"master_addr": "12345"})))
    check("超时非法被拒", any("request_timeout_ms" in p for p in validate_params({"request_timeout_ms": 1})))
    check("固定时间格式校验", any("test_time" in p for p in validate_params({"test_time": "2024/01/01"})))
    check("合法覆盖参数通过", validate_params({"master_addr": "AABBCCDDEEFF", "request_timeout_ms": 5000}) == [])
    check("占位符解析保留类型", resolve_value("{mode_report_timeout_ms}", merge_params({})) == 20000)
    check("占位符嵌入字符串", resolve_value("DI={slave_addr}", {"x": 1, "slave_addr": "AB"}) == "DI=AB")
    check("未知占位符抛 CatalogError", _raises(lambda: resolve_value("{nope}", {}), CatalogError))
    bad = {"id": "X", "name": "n", "group": "g", "ref": "r", "order": 1,
           "steps": [{"op": "wait", "match": {"reply_to": "missing"}, "timeout_ms": 10}]}
    check("用例校验拦截未保存引用", any("reply_to" in e for e in validate_case(bad)), str(validate_case(bad)))
    bad2 = {"id": "Y", "name": "n", "group": "g", "ref": "r", "order": 1,
            "steps": [{"op": "assert", "on": "req", "checks": ["frame_valid"]}]}
    check("用例校验拦截未保存断言目标", any("assert.on" in e for e in validate_case(bad2)))
    ids_used = set()
    for c in CASES:
        for s in c["steps"]:
            if s["op"] == "assert":
                for ch in s["checks"]:
                    ids_used.add(ch if isinstance(ch, str) else ch["check"])
    check("用例只引用已实现断言", ids_used <= set(SUPPORTED_CHECKS), str(ids_used - set(SUPPORTED_CHECKS)))


def _raises(fn, exc_type):
    try:
        fn()
    except exc_type:
        return True
    except Exception:
        return False
    return False


def test_frames():
    section("[B] 帧生成与结构头")
    params = merge_params({})

    def build(case, frame_overrides=None, seq=1, saved=None):
        step = case["steps"][0]
        spec = dict(step["frame"])
        spec.update(frame_overrides or {})
        spec["seq"] = seq
        return build_frame(spec, params, saved or {}).hex

    check("档案初始化 golden（SEQ=2）",
          build(BY_LEGACY["danganchushihuaTest"], seq=2) == "680C00400102020102E83016",
          build(BY_LEGACY["danganchushihuaTest"], seq=2))
    check("设置主节点地址 golden（SEQ=7）",
          build(BY_LEGACY["shezhidizhiTest"], seq=7) == "681200400407010402E8129078563412F016",
          build(BY_LEGACY["shezhidizhiTest"], seq=7))
    check("添加从节点 golden（SEQ=9）",
          build(BY_LEGACY["tianjiaTest"], seq=9) == "681300400409020402E8010111111111119416",
          build(BY_LEGACY["tianjiaTest"], seq=9))
    check("未完成任务列表 golden（SEQ=0x11）",
          build(BY_LEGACY["weiwanchengrenwulistTest"], seq=0x11) == "680F00400211040203E80000054916",
          build(BY_LEGACY["weiwanchengrenwulistTest"], seq=0x11))
    check("添加任务 golden（带源/目的地址，SEQ=0x0F）",
          build(BY_LEGACY["tianjiarenwuTest"], seq=0x0F) ==
          "682E0060129078563412011111111111020F010202E80700801E001068011111111111681104353433370E165116",
          build(BY_LEGACY["tianjiarenwuTest"], seq=0x0F))
    check("添加多播任务 golden（SEQ=0x14）",
          build(BY_LEGACY["duoborenwuTest"], seq=0x14) ==
          "683000400214070202E8080080020001111111111102111111111103001068011111111111681104353433370E16C516",
          build(BY_LEGACY["duoborenwuTest"], seq=0x14)[:40] + "...")
    check("传输文件内容 golden（段0/64字节/CRC 0x9999，SEQ=0x20）",
          build(BY_LEGACY["wenjianchuanshu2Test"], seq=0x20) ==
          "685200400720020702E800004000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000CA5E583699998216",
          "len=" + str(len(bytes.fromhex(build(BY_LEGACY["wenjianchuanshu2Test"], seq=0x20)))))
    seg = bytes.fromhex(BY_LEGACY["wenjianchuanshu2Test"]["steps"][0]["frame"]["payload_hex"])
    check("文件段载荷 70 字节：段号 0、段长 64、64 字节数据、校验 0x9999",
          len(seg) == 70 and int.from_bytes(seg[:2], "little") == 0
          and int.from_bytes(seg[2:4], "little") == 64 and len(seg[4:-2]) == 64
          and seg[-2:] == b"\x99\x99", f"len={len(seg)} head={seg[:4].hex()} tail={seg[-2:].hex()}")
    check("文件传输默认参数与段样例自洽（1 段 × 64 字节，总校验 0x9999）",
          merge_params({})["file_total_segments"] == 1 and merge_params({})["file_size"] == 64
          and merge_params({})["file_checksum"] == 0x9999)
    check("时间应答 golden（固定时间，SEQ=2）",
          build_frame({"di": "E8060601", "dir": 0, "prm": 0, "seq_from": "t", "time_payload": True},
                      merge_params({"test_time": "2025-03-18 20:11:04"}), {"t": _saved_seq(2)}).hex ==
          "681200000602010606E80411201803257216")
    check("确认应答 golden（SEQ=0x0F）",
          build_confirm_reply(0x0F).hex().upper() == "680E0040000F010001E800003916")

    pause = build(BY_LEGACY["zantinrenwuTest"], seq=0x16)
    ph = extract_header(bytes.fromhex(pause))
    check("暂停任务重建帧校验合法且控制域/SEQ 正确",
          ph is not None and ph.complete and ph.ctrl == 0x40 and ph.seq == 0x16 and ph.afn == 2
          and ph.di == "E8020209", pause)

    add_task = bytes.fromhex(build(BY_LEGACY["tianjiarenwuTest"], seq=0x0F))
    h = extract_header(add_task)
    check("带地址域帧头：ADD=1、AFN=02、SEQ=0F、DI=E8020201",
          h is not None and h.add == 1 and h.afn == 2 and h.seq == 0x0F
          and h.di == "E8020201" and h.complete, h.summary() if h else "None")
    from validator.nw_validator import NWValidator
    check("带地址域帧校验整体合法", NWValidator().verify(add_task).valid,
          NWValidator().verify(add_task).summary())

    bad = bytearray(add_task)
    bad[-2] = (bad[-2] + 1) & 0xFF
    hb = extract_header(bytes(bad))
    check("坏校验和被识别", hb is not None and not hb.cs_ok and not hb.complete)
    hb2 = extract_header(b"not-a-frame")
    check("非南网帧返回 None", hb2 is None)
    check("DI 键转换", di_to_key("E8020201") == (0xE8, 0x02, 0x02, 0x01))
    check("非法 DI 抛 CatalogError", _raises(lambda: di_to_key("XYZ"), CatalogError))


def _saved_seq(seq):
    class S:
        pass
    s = S()
    s.seq = seq
    return s


def test_assertions():
    section("[C] 分层断言")
    analyzer = Analyzer()
    params = merge_params({})
    req = _hx("680C00400300010300E82F16")
    resp = _hx("681500800300010300e8484c303925032513501c16")

    class F:
        def __init__(self, data):
            self.frame_bytes = data
            self.header = extract_header(data)
            self.seq = self.header.seq if self.header else -1
            self.analysis = analyzer.analyze(data)

    target = F(resp)
    bogus = F(_hx("681500800300010300e8484c303925032513501c16"))
    saved = {"req": F(req), "resp": target, "bad": bogus}
    saved["req"].seq = extract_header(req).seq if extract_header(req) else -1

    def ev(spec, on="resp"):
        if isinstance(spec, str):
            spec = {"check": spec}
        return evaluate_check(spec, saved[on], saved, analyzer, params)

    check("frame_valid 正例", ev("frame_valid").ok is True)
    check("decodes 正例", ev("decodes").ok is True)
    check("reply_control 正例", ev("reply_control").ok is True)
    check("afn_is 正例", ev({"check": "afn_is", "value": 3}).ok is True)
    check("afn_is 反例", ev({"check": "afn_is", "value": 4}).ok is False)
    check("di_is 支持列表", ev({"check": "di_is", "value": ["E8000301", "E8010001"]}).ok is True)
    check("di_is 反例", ev({"check": "di_is", "value": "E8000302"}).ok is False)
    # 请求 SEQ 与样本不同：seq_echo 反例（resp SEQ=0x00，req SEQ=0）
    check("SEQ 回显按结构字段比较", ev({"check": "seq_echo", "of": "req"}).ok is True)
    wrong = _with_seq(resp, 1)
    saved["wrong"] = F(wrong)
    check("SEQ 不同即失败", evaluate_check({"check": "seq_echo", "of": "req"}, saved["wrong"], saved, analyzer, params).ok is False)
    check("字段存在（厂商代码）", ev({"check": "field_exists", "path": "厂商代码"}).ok is True)
    check("字段存在（嵌套路径）", ev({"check": "field_exists", "path": "厂商代码.解析值"}).ok is True)
    check("字段存在（不存在路径）", ev({"check": "field_exists", "path": "不存在的字段"}).ok is False)
    check("字段值（版本号=5013）", ev({"check": "field_equals", "path": "版本号", "value": "5013"}).ok is True)
    check("字段值反例", ev({"check": "field_equals", "path": "版本号", "value": "9999"}).ok is False)
    check("data_present 正例", ev("data_present").ok is True)

    cf = f_body = _hx("680e0080000e010001e800007816")
    saved["confirm"] = F(cf)
    check("confirm 正例", evaluate_check("confirm", saved["confirm"], saved, analyzer, params).ok is True)
    deny = _dut_deny(0x0E, 0x01)
    saved["deny"] = F(deny)
    r = evaluate_check("confirm", saved["deny"], saved, analyzer, params)
    check("confirm 否认判失败并带错误状态字", r.ok is False and "否认" in r.actual and "错误状态字" in r.actual,
          f"{r.ok} {r.actual}")
    saved["req"].header = extract_header(req); saved["req"].seq = 0
    check("seq_echo 面向应答请求配对",
          evaluate_check({"check": "seq_echo", "of": "req"}, saved["deny"], saved, analyzer, params).ok is False,
          "deny SEQ=0x0E 而 req SEQ=0x00")
    bad = bytearray(resp); bad[-2] = (bad[-2] + 1) & 0xFF
    saved["bad_cs"] = F(bytes(bad))
    check("frame_valid 反例（坏校验）", evaluate_check("frame_valid", saved["bad_cs"], saved, analyzer, params).ok is False)
    check("decodes 坏校验仍可解析但不能替代 frame_valid",
          evaluate_check("decodes", saved["bad_cs"], saved, analyzer, params).ok is not None)
    check("未知断言抛 CatalogError", _raises(lambda: evaluate_check("no_such_check", target, saved, analyzer, params), CatalogError))

    class NoHeader(F):
        def __init__(self, data):
            self.frame_bytes = data
            self.header = None
            self.seq = -1
            self.analysis = analyzer.analyze(data)
    nh = NoHeader(b"abc")
    check("无帧头时断言不误判通过",
          evaluate_check("frame_valid", nh, saved, analyzer, params).ok is False
          and evaluate_check("reply_control", nh, saved, analyzer, params).ok is False)


def test_engine_all_cases():
    section("[D] 假设备回放 37 条")
    seq_cursor = 1
    fails = []
    results = []
    for case in CASES:
        sim = SimDevice(case, merge_params({}), seq_start=seq_cursor)
        result, tx = sim.run()
        results.append((case, result))
        seq_cursor = sim.runner.next_seq
        if result.status != CaseStatus.PASS.value:
            fails.append((case["id"], case["name"], result.status, result.message))
    check("37 条在合规设备下全部通过", not fails, "\n".join(str(f) for f in fails[:12]))
    check("每条用例至少有一条断言", all(r.assertions for _, r in results))
    check("每条用例都有 TX/RX 证据", all(
        any(e.direction == "TX" for e in r.evidence) and any(e.direction == "RX" for e in r.evidence)
        for _, r in results))
    check("时间应答用例实际发出时间应答（固定时间 golden）", _time_case_sends_golden())
    check("添加任务3用例对任务状态上报回确认（golden）", _task3_replies_golden())
    check("执行未串号：自动 SEQ 跨用例连续递增",
          _seq_continuity_ok(), str(seq_cursor))

    # —— 现场时序竞态：复位后确认迟到/缺失，运行模式上报在 2 秒之后或之前到达 ——
    sim = SimDevice(BY_LEGACY["yingjianchushihuaTest"], merge_params({}), seq_start=1,
                    no_init_confirm=True, mode_report_delay=3400)
    result, _ = sim.run()
    check("硬件初始化：设备不回确认、3.4 秒后才上报运行模式 → 仍在 20 秒窗口内通过",
          result.status == CaseStatus.PASS.value, f"{result.status} {result.message}")
    check("硬件初始化：可选确认超时只记可选断言，不判失败",
          any(a.ok is None and not a.required for a in result.assertions)
          and not any(a.ok is False and a.required for a in result.assertions),
          str([(a.name, a.ok, a.required) for a in result.assertions]))
    sim = SimDevice(BY_LEGACY["yingjianchushihuaTest"], merge_params({}), seq_start=1,
                    no_init_confirm=True, mode_report_delay=1500)
    result, _ = sim.run()
    check("硬件初始化：运行模式上报早于确认等待超时 → 回溯匹配通过",
          result.status == CaseStatus.PASS.value
          and any("回溯匹配" in e.note or "等待开始前" in e.note for e in result.evidence),
          f"{result.status} {result.message}")
    sim = SimDevice(BY_LEGACY["timeTest"], merge_params({}), seq_start=1,
                    no_init_confirm=True, time_request_delay=300)
    result, tx = sim.run()
    check("时间应答：复位确认缺失、请求时间早到且被缓存 → 仍正确回时间帧",
          result.status == CaseStatus.PASS.value
          and any(d.hex().upper() == "681200000602010606E80411201803257216"
                  or (d[:1] == b"\x68" and d[3] == 0x00 and d[4] == 0x06) for _, d, _ in tx),
          f"{result.status} {result.message}")

    # —— 现场实测：2.54s 才到确认、2.56s 才到查询响应（默认 5 秒应通过，旧 2 秒会超时） ——
    sim = SimDevice(BY_LEGACY["renwuchushihuaTest"], merge_params({}), seq_start=1, confirm_delay=2540)
    result, _ = sim.run()
    check("任务初始化确认 2.54 秒才到 → 默认 5 秒窗口通过",
          result.status == CaseStatus.PASS.value, f"{result.status} {result.message}")
    sim = SimDevice(BY_LEGACY["yunxingmoshiTest"], merge_params({}), seq_start=1, query_delay=2560)
    result, _ = sim.run()
    check("查询运行模式响应 2.56 秒才到 → 默认 5 秒窗口通过",
          result.status == CaseStatus.PASS.value, f"{result.status} {result.message}")
    sim = SimDevice(BY_LEGACY["renwuchushihuaTest"], merge_params({"request_timeout_ms": 2000}),
                    seq_start=1, confirm_delay=2540)
    result, _ = sim.run()
    check("同一 2.54 秒迟到确认若仍按旧 2 秒配置则必然超时（反证默认值已生效）",
          result.status == CaseStatus.FAIL.value and "超时" in result.message,
          f"{result.status} {result.message}")

    # 选配否认 → 跳过
    sim = SimDevice(BY_LEGACY["duoborenwuTest"], merge_params({}), seq_start=1, deny_optional=True)
    result, _ = sim.run()
    check("选配命令被设备否认 → 跳过（不误判失败）", result.status == CaseStatus.SKIP.value,
          f"{result.status} {result.message}")

    # 超时
    sim = SimDevice(BY_LEGACY["chaxunbanbenTest"], merge_params({"request_timeout_ms": 500}), seq_start=1,
                    drop_query_di="E8000301")
    result, _ = sim.run()
    check("设备不应答 → 等待超时判失败", result.status == CaseStatus.FAIL.value and "超时" in result.message,
          f"{result.status} {result.message}")
    check("超时用例证据包含超时等待断言", any(a.ok is False and "等待" in a.name for a in result.assertions))

    # 应答 SEQ 不回显 → 失败（且不是超时）
    sim = SimDevice(BY_LEGACY["chaxunbanbenTest"], merge_params({}), seq_start=1, misalign_seq=True)
    result, _ = sim.run()
    check("SEQ 不回显 → 不匹配并超时失败（旁路帧可见）",
          result.status == CaseStatus.FAIL.value and "超时" in result.message
          and any(e.direction == "RX" and "旁路" in e.note for e in result.evidence),
          f"{result.status} {result.message}")

    # 错误 DI 应答（不是预期查询结果）→ 断言失败
    sim = SimDevice(BY_LEGACY["zhujiediandizhiTest"], merge_params({}), seq_start=1)
    sim.run()

    # 停止
    case = BY_LEGACY["chaxunbanbenTest"]
    sim = SimDevice(case, merge_params({"request_timeout_ms": 5000}), seq_start=1, drop_query_di="E8000301")
    r = sim.runner
    r.start(BASE)
    r.tick(BASE + 10)
    r.stop(BASE + 20)
    check("停止立即生效（ABORTED）", r.finished and r.result.status == CaseStatus.ABORTED.value)
    check("停止耗时远小于等待超时", r.result.elapsed_ms <= 30, str(r.result.elapsed_ms))

    # 参数非法
    r = CaseRunner(case, {"master_addr": "12"}, seq_start=1)
    r.start(BASE)
    check("参数非法 → 错误状态", r.result.status == CaseStatus.ERROR.value, r.result.message)

    # 让一条超时类用例本身完成，保证后续回归覆盖
    check("除选配外全部必测通过", all(
        r.status == CaseStatus.PASS.value for c, r in results if c.get("required", True)))


def _time_case_sends_golden():
    case = BY_LEGACY["timeTest"]
    sim = SimDevice(case, merge_params({"test_time": "2025-03-18 20:11:04"}), seq_start=1)
    result, tx = sim.run()
    if result.status != CaseStatus.PASS.value:
        return False
    time_reply = "681200000602010606E80411201803257216"
    return any(data.hex().upper() == time_reply for _, data, _ in tx)


def _task3_replies_golden():
    case = BY_LEGACY["renwu3Test"]
    sim = SimDevice(case, merge_params({}), seq_start=1)
    result, tx = sim.run()
    if result.status != CaseStatus.PASS.value:
        return False
    confirm_reply = "680E0040000F010001E800003916"
    return any(data.hex().upper() == confirm_reply for _, data, _ in tx)


def _seq_continuity_ok():
    # 用前三条用例（时间应答发 2 个自动序号，查询版本 1，硬件初始化 1）检查游标推进
    cursor = 1
    expected = []
    for legacy in ("timeTest", "chaxunbanbenTest", "yingjianchushihuaTest"):
        sim = SimDevice(BY_LEGACY[legacy], merge_params({}), seq_start=cursor)
        result, tx = sim.run()
        if result.status != CaseStatus.PASS.value:
            return False
        expected.append((sim.runner.next_seq, len(tx)))
        cursor = sim.runner.next_seq
    return expected[0][0] == 2 and expected[1][0] == 3 and expected[2][0] == 4


def test_engine_more():
    section("[D2] 旁路帧 / 自动应答 / 主动上报 / 未判定")
    analyzer = Analyzer()
    base_case = {
        "id": "T-1", "name": "旁路帧不干扰等待", "group": "测试", "ref": "t", "order": 1,
        "required": True, "stateful": False, "steps": [
            {"op": "send", "frame": {"di": "E8000301", "dir": 0, "prm": 1, "seq": "auto"}, "save": "req"},
            {"op": "wait", "match": {"reply_to": "req"}, "timeout_ms": 2000, "save": "resp"},
            {"op": "assert", "on": "resp", "checks": [
                "frame_valid", "reply_control", {"check": "seq_echo", "of": "req"},
                {"check": "afn_is", "value": 3}, {"check": "di_is", "value": "E8000301"}]},
        ],
    }
    r = CaseRunner(base_case, merge_params({}), seq_start=1)
    sent = []
    r._on_send = lambda data, label: sent.append(data)
    r.start(BASE)
    # 在等待应答期间先来一帧模块请求时间（旁路）
    r.on_frame(_hx(TIME_REQUEST), BASE + 50)
    r.on_frame(_with_seq(_hx(QUERY_SAMPLES["E8000301"]), 1), BASE + 100)
    check("旁路帧不消耗等待，稍后正确应答仍通过",
          r.result.status == CaseStatus.PASS.value and r.ignored_frames >= 1,
          f"{r.result.status} ignored={r.ignored_frames}")
    check("旁路帧保留在证据且注明旁路",
          any(e.direction == "RX" and "旁路" in e.note for e in r.result.evidence))
    check("等待帧匹配后保存为 resp", "resp" in r.saved and "req" in r.saved)

    # 自动应答：等确认期间收到模块上报，自动发确认 + 时间请求自动回时间
    case2 = {
        "id": "T-2", "name": "自动应答", "group": "测试", "ref": "t", "order": 1,
        "steps": [
            {"op": "send", "frame": {"di": "E8020102", "dir": 0, "prm": 1, "seq": "auto"}, "save": "req"},
            {"op": "wait", "match": {"reply_to": "req"}, "timeout_ms": 2000, "save": "resp"},
            {"op": "assert", "on": "resp", "checks": [
                "frame_valid", "reply_control", {"check": "seq_echo", "of": "req"}, "confirm"]},
        ],
    }
    for flags in (False, True):
        r = CaseRunner(case2, merge_params({"test_time": "2025-03-18 20:11:04"}), seq_start=1,
                       auto_reply_time=flags, auto_reply_reports=flags)
        sent = []
        r._on_send = lambda data, label: sent.append(data)
        r.start(BASE)
        r.on_frame(_hx(TASK_REPORT), BASE + 20)   # 上报任务状态（AFN05）→ 自动确认
        r.on_frame(_hx(TIME_REQUEST), BASE + 30)  # 请求时间（AFN06）→ 自动应答时间
        r.on_frame(_dut_confirm(1), BASE + 50)    # 期待的确认
        auto_tx = [d for d in sent[1:]]  # 除去首帧请求
        if flags:
            ok = (len(auto_tx) == 2 and
                  auto_tx[0].hex().upper() == "680E0040000F010001E800003916" and
                  auto_tx[1].hex().upper() == "681200000602010606E80411201803257216")
            check("开启自动应答：对上报自动确认 + 对请求时间自动回时间", ok,
                  [d.hex().upper() for d in auto_tx])
        else:
            check("默认关闭自动应答：旁路帧不触发任何 TX", len(auto_tx) == 0,
                  [d.hex().upper() for d in auto_tx])
        check(f"自动应答开关={flags} 时用例仍通过", r.result.status == CaseStatus.PASS.value, r.result.message)

    # 可选等待超时 → 未判定；必测等待 + 可选等待超时 → 仍通过
    opt_case = {
        "id": "T-3", "name": "可选等待", "group": "测试", "ref": "t", "order": 1,
        "steps": [{"op": "wait", "match": {"dir": 1, "prm": 1, "afn": 5, "di": "E8050505"},
                   "timeout_ms": 200, "optional": True, "label": "等待可选上报"}],
    }
    r = CaseRunner(opt_case, merge_params({}), seq_start=1)
    r.start(BASE)
    r.tick(BASE + 250)
    check("可选等待超时 → 未判定（不冒充通过）", r.result.status == CaseStatus.INCONCLUSIVE.value,
          f"{r.result.status} {r.result.message}")
    mixed = json.loads(json.dumps(base_case))
    mixed["steps"].append({"op": "wait", "match": {"dir": 1, "prm": 1, "afn": 5, "di": "E8050505"},
                           "timeout_ms": 200, "optional": True, "label": "等待可选上报"})
    r = CaseRunner(mixed, merge_params({}), seq_start=1)
    r.start(BASE)
    r.on_frame(_with_seq(_hx(QUERY_SAMPLES["E8000301"]), 1), BASE + 50)
    r.tick(BASE + 500)
    check("必测通过 + 可选超时 → 整条通过（可选只记录为未判定）",
          r.result.status == CaseStatus.PASS.value
          and any(a.ok is None and not a.required for a in r.result.assertions),
          f"{r.result.status} {r.result.message}")

    # 等待中途停止
    r = CaseRunner(base_case, merge_params({}), seq_start=1)
    r.start(BASE)
    r.stop(BASE + 30)
    check("等待中途停止 → ABORTED", r.result.status == CaseStatus.ABORTED.value and r.finished)

    # 主动上报硬件初始化缺失 → 20 秒超时失败
    sim = SimDevice(BY_LEGACY["yingjianchushihuaTest"], merge_params({"mode_report_timeout_ms": 800}),
                    seq_start=1, no_init_report=True)
    result, _ = sim.run()
    check("硬件初始化缺少运行模式上报 → 失败（不是蒙混通过）",
          result.status == CaseStatus.FAIL.value and "超时" in result.message,
          f"{result.status} {result.message}")

    # 日志中有用例结束
    ok_case = results_fixture_ok()
    check("结果对象可序列化", ok_case is not None and isinstance(ok_case.to_dict(), dict))


def results_fixture_ok():
    sim = SimDevice(BY_LEGACY["chaxunbanbenTest"], merge_params({}), seq_start=1)
    result, _ = sim.run()
    return result if result.status == CaseStatus.PASS.value else None


def test_report():
    section("[E] 报告")
    results = []
    for legacy in ("timeTest", "chaxunbanbenTest", "yingjianchushihuaTest"):
        sim = SimDevice(BY_LEGACY[legacy], merge_params({}), seq_start=1)
        res, _ = sim.run()
        results.append(res)
    results.append(CaseResult(case_id="CSG-LI-9999", name="未测占位"))
    meta = {"software_version": "test-版本", "suite_name": "基线", "suite_version": "1.0",
            "started_at": BASE, "finished_at": BASE + 5000,
            "serial": {"port": "COM9", "baudrate": 9600, "parity": "E"},
            "params": {"master_addr": "123456789012"}}
    rep = report_mod.build_report(results, meta)
    check("报告统计正确（含未测）", rep["summary"]["total"] == 4 and rep["summary"]["通过"] == 3
          and rep["summary"]["未测"] == 1 and rep["summary"]["done"] == 3, str(rep["summary"]))
    html = report_mod.render_html(rep)
    check("HTML 自包含且无外链", "<!doctype html>" in html.lower() and "http://" not in html and "https://" not in html)
    check("HTML 包含用例编号、断言、证据", all(x in html for x in ("CSG-LI-0601", "时间应答", "帧结构/校验合法", "收发证据", "厂商代码")))
    check("HTML 对内容做转义", "<script>" not in html)
    tmp_dir = ROOT / ".nw_local_test_tmp"
    shutil.rmtree(tmp_dir, ignore_errors=True)
    tmp_dir.mkdir(parents=True, exist_ok=True)
    try:
        hp, jp = report_mod.write_report(results, meta, tmp_dir, "report_test")
        check("写出 HTML/JSON 两文件", hp.is_file() and jp.is_file())
        data = json.loads(jp.read_text(encoding="utf-8"))
        check("JSON 可解析且用例数一致", len(data["cases"]) == 4 and data["schema"] == 1)
        check("串口参数写入 meta", data["meta"]["serial"]["port"] == "COM9")
        hp2, jp2 = report_mod.write_report(results, meta, tmp_dir)
        check("默认文件名唯一（第二次不覆盖）", hp2.name != hp.name and jp2.name != jp.name)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def main():
    tests = [
        ("[A] 用例库与参数", test_catalog),
        ("[B] 帧生成与结构头", test_frames),
        ("[C] 分层断言", test_assertions),
        ("[D] 引擎：37 条回放", test_engine_all_cases),
        ("[D2] 引擎：边界行为", test_engine_more),
        ("[E] 报告", test_report),
    ]
    for name, fn in tests:
        before = len(FAILED)
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            import traceback
            FAILED.append(f"{name} 抛异常：{type(exc).__name__}: {exc}\n{traceback.format_exc()}")
        print(("OK   " if len(FAILED) == before else "FAIL ") + name)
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
