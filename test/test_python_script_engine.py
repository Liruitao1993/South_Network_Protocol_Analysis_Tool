# -*- coding: utf-8 -*-
"""Python 脚本引擎 纯逻辑测试（假串口，无硬件、无 GUI 窗口）。

覆盖：沙箱（无 import/open）、send 校验收、wait_for_frame（先到帧/超时）、
parse → JSON 安全、parse_rows、判决四态与 return、异常行号、stop、看门狗打断死循环、
sleep 可打断、共享变量、print→日志、真实相位帧 + 模板脚本。
"""

import os
import sys
import threading
import time
from pathlib import Path

import _path_setup  # noqa: E402,F401

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtWidgets import QApplication  # noqa: E402

import python_script_engine as pse  # noqa: E402
from protocol_parser import ProtocolFrameParser  # noqa: E402

PASS = 0
FAIL = 0
APP = None


def check(name, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f"  -- {detail}" if detail else ""))


PHASE_FRAME = (
    "68 2F 00 80 03 00 0D 03 04 E8 04 00 04 33 86 10 20 10 00 02 42 21 00 00 00 00 00 47 82 "
    "43 09 99 11 21 04 87 82 32 00 00 00 00 00 C1 42 07 16"
)


# ------------------------------------------------------------------------------
# 假串口
# ------------------------------------------------------------------------------
class _Signal:
    def __init__(self):
        self._cbs = []

    def connect(self, cb, *_args, **_kwargs):
        self._cbs.append(cb)

    def emit(self, *args):
        for cb in list(self._cbs):
            cb(*args)


class FakeWorker:
    def __init__(self, is_open=True):
        self.raw_data_received = _Signal()
        self.sent = []
        self._open = is_open
        self.send_result = True

    def is_open(self):
        return self._open

    def send_hex_string(self, text):
        self.sent.append(str(text).replace(" ", "").upper())
        return self.send_result

    def push(self, hex_text):
        self.raw_data_received.emit(bytes.fromhex(hex_text.replace(" ", "")))


# ------------------------------------------------------------------------------
# 执行辅助
# ------------------------------------------------------------------------------
def run(script, worker=None, provider=None, variables=None, timeout=0.0,
        timeout_wait=12.0, pushes=()):
    """``pushes=((delay_s, hex), ...)``：脚本启动后按延时注入「收到帧」。"""
    eng = pse.PythonScriptEngine()
    logs = []
    results = []
    done = threading.Event()
    eng.log_signal.connect(lambda msg: logs.append(msg))
    eng.finished_signal.connect(lambda v, m: (results.append((v, m)), done.set()))
    if worker is not None:
        eng.set_serial_worker(worker)
    if provider is not None:
        eng.set_parse_provider(provider)
    if variables is not None:
        eng.set_test_vars(variables)
    eng.set_timeout(timeout)
    thread = threading.Thread(target=eng.run, args=(script,), daemon=True)
    started = time.monotonic()
    thread.start()
    if worker is not None and pushes:
        def _push_later():
            base = time.monotonic()
            for delay, hex_text in pushes:
                remaining = base + float(delay) - time.monotonic()
                if remaining > 0:
                    time.sleep(remaining)
                worker.push(hex_text)

        threading.Thread(target=_push_later, daemon=True).start()
    while not done.is_set() and time.monotonic() - started < timeout_wait:
        APP.processEvents()
        time.sleep(0.005)
    thread.join(2.0)
    APP.processEvents()
    verdict, message = results[0] if results else ("<无结果>", "")
    return eng, logs, verdict, message


def phase_provider(hex_text):
    return ProtocolFrameParser().parse(bytes.fromhex(hex_text))


# ------------------------------------------------------------------------------
# 1. 沙箱
# ------------------------------------------------------------------------------
def test_sandbox():
    _, logs, verdict, message = run('import os\npass_case("x")')
    check("import 被禁（不会 PASS）", verdict != "pass", verdict)
    check("import 失败原因可读",
          any(("import" in line.lower() or "ImportError" in line) for line in logs)
          or "import" in message.lower(), (message, logs[-2:]))

    _, logs, verdict, message = run('open("/tmp/x", "w")\npass_case("x")')
    check("open 不存在（NameError）", verdict != "pass" and "NameError" in message,
          (verdict, message))

    _, logs, verdict, message = run('__import__("os")\npass_case("x")')
    check("__import__ 不可用", verdict != "pass" and "NameError" in message,
          (verdict, message))

    _, logs, verdict, message = run(
        'log(str(bool(json and re and struct and math and time)))\npass_case("ok")'
    )
    check("注入模块可用（json/re/struct/math/time）", verdict == "pass", (verdict, logs[-2:]))

    _, logs, verdict, message = run('print("hello sandbox")\npass_case("ok")')
    check("print 进入日志",
          any("hello sandbox" in line for line in logs), logs[-3:])
    check("print 脚本仍 PASS", verdict == "pass", verdict)


# ------------------------------------------------------------------------------
# 2. 发送
# ------------------------------------------------------------------------------
def test_send():
    worker = FakeWorker()
    _, logs, verdict, message = run(
        'send("68 12 00 00 00 00 68 11 04 33 33 33 33 33 16")\npass_case("ok")',
        worker=worker,
    )
    expect = bytes.fromhex(
        "68 12 00 00 00 00 68 11 04 33 33 33 33 33 16".replace(" ", "")
    ).hex().upper()
    check("send 走 send_hex_string 且去空格大写", worker.sent == [expect], worker.sent)
    check("send 日志", any("[Python发送]" in line for line in logs), logs[-3:])
    check("send 后脚本 PASS", verdict == "pass", verdict)

    worker = FakeWorker()
    _, logs, verdict, message = run(
        'try:\n    send("68 0")\nexcept ScriptError as e:\n    fail_case(str(e))\n',
        worker=worker,
    )
    check("非法 hex 抛 ScriptError（位数为奇数）",
          verdict == "fail" and ("位数" in message or "HEX" in message), (verdict, message))
    check("非法 hex 不发送", worker.sent == [], worker.sent)

    worker = FakeWorker(is_open=False)
    _, logs, verdict, message = run(
        'try:\n    send("68 16")\nexcept ScriptError as e:\n    fail_case(str(e))\n',
        worker=worker,
    )
    check("串口未开 → ScriptError", verdict == "fail" and "串口未打开" in message,
          (verdict, message))

    worker = FakeWorker()
    worker.send_result = False
    _, logs, verdict, message = run(
        'try:\n    send("68 16")\nexcept ScriptError as e:\n    fail_case(str(e))\n',
        worker=worker,
    )
    check("发送返回 False → ScriptError", verdict == "fail" and "发送失败" in message,
          (verdict, message))


# ------------------------------------------------------------------------------
# 3. 接收
# ------------------------------------------------------------------------------
def test_wait_frame():
    worker = FakeWorker()
    # 帧在脚本「还没进入 wait_for_frame」时就到（旧实现 wait 前 clear event 会白等）
    _, logs, verdict, message = run(
        'wait(250)\n'
        'resp = wait_for_frame(400)\n'
        'check(resp is not None, "没收到")\n'
        'check(resp.data == b"\\x68\\x16", "字节不对")\n'
        'check(resp.hex == "68 16", "hex 不对")\n'
        'pass_case("ok")\n',
        worker=worker, pushes=((0.05, "68 16"),),
    )
    check("先到帧再 wait 也能立即返回", verdict == "pass", (verdict, message))
    check("接收日志打 hex", any("[Python接收] 68 16" in line for line in logs), logs[-3:])

    worker = FakeWorker()
    _, logs, verdict, message = run(
        'check(wait_for_frame(200) is None, "不应收到帧")\npass_case("ok")\n',
        worker=worker,
    )
    check("超时返回 None", verdict == "pass", (verdict, message))
    check("超时日志", any("等待超时" in line for line in logs), logs[-3:])

    _, logs, verdict, message = run(
        'check(wait_for_frame(100) is None, "x")\npass_case("ok")\n', worker=None)
    check("未设置串口 → ScriptError（不冒充）",
          verdict != "pass" and "未设置串口" in message, (verdict, message))


# ------------------------------------------------------------------------------
# 4. 解析
# ------------------------------------------------------------------------------
def test_parse():
    provider = lambda hexs: {  # noqa: E731
        "a": {"原始值": b"\x01", "解析值": "x"},
        "b": [1, b"\x02"],
        "c": 3.5,
        "d": None,
    }
    _, logs, verdict, message = run(
        'data = parse("68 16")\n'
        'log(json.dumps(data, ensure_ascii=False))\n'
        'check(data["a"]["原始值"] == "01", "bytes 未转 hex")\n'
        'check(data["b"][1] == "02", "嵌套 list bytes 未转")\n'
        'pass_case("ok")\n',
        provider=provider,
    )
    check("parse 结果 JSON 安全（bytes→hex 串）", verdict == "pass", (verdict, message))
    check("json.dumps 成功", any('"a"' in line and '"原始值"' in line for line in logs),
          logs[-3:])

    _, logs, verdict, message = run(
        'try:\n    parse("68 16")\nexcept ScriptError as e:\n    fail_case(str(e))\n',
        provider=None,
    )
    check("无 provider → 可读 ScriptError",
          verdict == "fail" and "未提供解析器" in message, (verdict, message))

    _, logs, verdict, message = run(
        'try:\n    parse("68 16")\nexcept ScriptError as e:\n    fail_case(str(e))\n',
        provider=lambda hexs: None,
    )
    check("provider 返回 None → 解析失败", verdict == "fail" and "解析失败" in message,
          (verdict, message))

    # 真实相位帧：parse_rows 的字段/分组与判决条件同一语义
    worker = FakeWorker()
    worker.push(PHASE_FRAME)
    _, logs, verdict, message = run(
        'resp = wait_for_frame(500)\n'
        'rows = parse_rows(resp)\n'
        'seq = [r for r in rows if r["field"] == "相序类型"]\n'
        'check(len(seq) == 4, "节点数")\n'
        'check(seq[0]["group"] == "001020108633", "分组")\n'
        'check(seq[0]["value"] == "三相表ABC(正常相序)", "值")\n'
        'pass_case("ok")\n',
        worker=worker, provider=phase_provider, pushes=((0.05, PHASE_FRAME),),
    )
    check("parse_rows 摊平（4 节点 + 分组 + 解析值）", verdict == "pass",
          (verdict, message))

    # 内置模板「相位识别四节点判定」直接跑通
    worker = FakeWorker()
    _, logs, verdict, message = run(
        pse.PY_TEMPLATES["相位识别四节点判定"], worker=worker, provider=phase_provider,
        pushes=((0.05, PHASE_FRAME),),
    )
    check("模板：相位识别四节点判定 → PASS", verdict == "pass" and message, message)


# ------------------------------------------------------------------------------
# 4b. 完整流程模板（发送→重试→解析→判决）
# ------------------------------------------------------------------------------
def test_full_flow_template():
    worker = FakeWorker()
    _, logs, verdict, message = run(
        pse.PY_TEMPLATES["完整流程：发送→重试→解析→判决"],
        worker=worker, provider=phase_provider, pushes=((0.05, PHASE_FRAME),),
    )
    joined = "\n".join(logs)
    check("模板：完整流程 → PASS", verdict == "pass", (verdict, message))
    check("模板：四阶段日志齐全",
          all(tag in joined for tag in ("1/4 发送", "2/4 收到应答", "3/4 解析", "4/4 判决")),
          logs[-6:])
    check("模板：首答命中即不重试（发送 1 次）", len(worker.sent) == 1, worker.sent)
    check("模板：判决原因含应答字节与解析行数",
          "应答" in message and "解析" in message and "行" in message, message)
    check("模板：结构判决未误报错误", "解析器报告错误" not in joined, logs[-4:])


# ------------------------------------------------------------------------------
# 5. 判决
# ------------------------------------------------------------------------------
def test_verdicts():
    _, _, verdict, message = run('pass_case("ok")')
    check("pass_case → pass/原因", verdict == "pass" and message == "ok", (verdict, message))
    _, _, verdict, message = run('fail_case("bad")')
    check("fail_case → fail/原因", verdict == "fail" and message == "bad", (verdict, message))
    _, _, verdict, message = run('ignore_case("skip")')
    check("ignore_case → ignore", verdict == "ignore", (verdict, message))

    _, _, verdict, message = run('return "PASS"')
    check("return PASS", verdict == "pass", (verdict, message))
    _, _, verdict, message = run('return "ignore"')
    check("return ignore（大小写不敏感）", verdict == "ignore", (verdict, message))
    _, _, verdict, message = run('return {"result": "FAIL", "reason": "r"}')
    check("return dict → fail + 原因", verdict == "fail" and message == "r",
          (verdict, message))

    _, _, verdict, message = run('x = 1')
    check("无 API 无返回 → 失败（不冒充通过）",
          verdict == "fail" and "未给出判决结果" in message, (verdict, message))
    _, _, verdict, message = run('return "MAYBE"')
    check("未识别返回 → 失败", verdict == "fail" and "未识别" in message,
          (verdict, message))

    _, _, verdict, message = run('check(True, "ok")\ncheck(False, "x 不等于 y")\npass_case()')
    check("check(False) 直接 fail", verdict == "fail" and "x 不等于 y" in message,
          (verdict, message))


# ------------------------------------------------------------------------------
# 6. 异常 / stop / 看门狗
# ------------------------------------------------------------------------------
def test_error_and_stop():
    _, logs, verdict, message = run('raise ValueError("boom")')
    check("脚本异常 → error", verdict == "error", verdict)
    check("异常消息含类型与消息", "ValueError" in message and "boom" in message, message)
    check("异常消息含行号", "行" in message, message)
    check("异常日志含 Python异常", any("[Python异常]" in line for line in logs), logs[-3:])

    _, logs, verdict, message = run('stop("手动停止")')
    check("stop() → 失败 + 原因", verdict == "fail" and "手动停止" in message,
          (verdict, message))

    # 语法错误
    _, logs, verdict, message = run('def f(:\n    pass')
    check("语法错误 → error 且给行号", verdict == "error" and "语法错误" in message, message)

    # 看门狗：死循环必须被真正打断
    started = time.monotonic()
    _, logs, verdict, message = run('while True:\n    pass', timeout=0.5)
    elapsed = time.monotonic() - started
    check("死循环被看门狗打断", verdict == "fail" and "超时" in message, (verdict, message))
    check("打断耗时 < 5s", elapsed < 5.0, round(elapsed, 2))

    # 阻塞 sleep 也要能被打断（不用等 60s）
    started = time.monotonic()
    _, logs, verdict, message = run('wait(60000)', timeout=0.5)
    elapsed = time.monotonic() - started
    check("wait(60s) 被超时打断", verdict == "fail" and "超时" in message,
          (verdict, message))
    check("打断后未耗尽 60s", elapsed < 5.0, round(elapsed, 2))

    # 外部 request_stop 打断阻塞等待（用一个短看门狗代替：0.5s 超时打断）
    worker = FakeWorker()
    _, logs, verdict, message = run('wait_for_frame(60000)', worker=worker, timeout=0.5)
    check("wait_for_frame 阻塞也能被超时打断",
          verdict == "fail" and "超时" in message, (verdict, message))


# ------------------------------------------------------------------------------
# 7. 变量 / Frame
# ------------------------------------------------------------------------------
def test_vars_and_frame():
    shared = {}
    _, _, verdict, message = run('set_var("k", 42)\npass_case("ok")', variables=shared)
    check("set_var 写入共享 dict", shared.get("k") == 42 and verdict == "pass",
          (shared, verdict))
    _, _, verdict, message = run('check(get_var("k") == 42, "读不到")\npass_case("ok")',
                                variables=shared)
    check("get_var 跨脚本读取", verdict == "pass", (verdict, message))

    worker = FakeWorker()
    _, _, verdict, message = run(
        'f = Frame(bytes.fromhex("6816"))\n'
        'send(f)\n'
        'check(str(f) == "68 16" and f.data == b"\\x68\\x16", "Frame 语义")\n'
        'pass_case("ok")\n',
        worker=worker,
    )
    check("Frame 可发送且 hex/data/str 自洽", verdict == "pass", (verdict, message))
    check("Frame 发送内容", worker.sent == ["6816"], worker.sent)


def run_all():
    global APP
    APP = QApplication.instance() or QApplication([])
    for fn in [test_sandbox, test_send, test_wait_frame, test_parse,
               test_full_flow_template, test_verdicts, test_error_and_stop,
               test_vars_and_frame]:
        print(f"[{fn.__name__}]")
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            global FAIL
            FAIL += 1
            import traceback

            traceback.print_exc()
            print(f"  [ERR] {type(exc).__name__}: {exc}")
    print(f"\n结果: PASS={PASS} FAIL={FAIL}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    code = run_all()
    sys.stdout.flush()
    os._exit(code)
