"""Python 脚本引擎 —— 测试方案「Python 脚本」测试项的执行核心。

设计要点（与 `lua_script_engine` 同构，便于共用页面接线）：

- 脚本在**子线程**里执行（阻塞式收发），日志/结果经 Qt Signal 回 GUI；
- 帧来自 `script_frame_bridge.FrameBridge`（与 Lua 共用同一实现）；
- 解析走注入回调（主窗口按当前协议 `parse`），脚本拿到的 dict 已做 **JSON 安全化**；
- 判决三态：``pass`` / ``fail`` / ``ignore``（脚本可用 API 或 ``return "PASS"/"FAIL"/"IGNORE"``）；
  既没调用判决 API、也没返回值 ⇒ 判失败（不冒充通过）；
- 超时/停止用 `PyThreadState_SetAsyncExc` **真正打断**（死循环与阻塞等待都能退出）；
- 沙箱只做「防误用」（无 `import` / `open` / `os` / `sys`），**不承诺抗恶意代码**
  （真隔离需子进程，本工具未采用；脚本应视为可信代码）。

脚本可见 API（完整清单见 `build_namespace()`）：

    send(frame) -> bool
    wait_for_frame(timeout_ms=2000) -> Frame | None
    wait(ms) / sleep(ms)
    log(msg) / print(...)
    parse(frame) -> dict            # JSON 安全（bytes → "AA BB"）
    parse_rows(frame) -> list[dict] # 摊平行：path/group/field/value/raw/comment
    last_frame() -> Frame | None
    pass_case(reason="") / fail_case(reason) / ignore_case(reason="")
    stop(reason="")                 # 主动中止（按失败处理）
    check(cond, reason)             # False ⇒ fail_case
    get_var(name, default=None) / set_var(name, value)
    模块：json / re / struct / math / time

`Frame`：``frame.hex``（大写空格分隔）、``frame.data``（bytes）、``frame.text``（同 hex）、``str(frame)``。
"""

from __future__ import annotations

import ctypes
import json
import math
import re
import struct
import threading
import time
import traceback
from datetime import datetime
from typing import Any, Callable, Optional

from PySide6.QtCore import QObject, Qt, Signal

from script_frame_bridge import FrameBridge

# 脚本文件名（traceback/行号显示用）
SCRIPT_FILENAME = "<test-plan-script>"

VERDICT_PASS = "pass"
VERDICT_FAIL = "fail"
VERDICT_IGNORE = "ignore"
VERDICT_ERROR = "error"

#: 返回值/字典结果 → 判定（大小写不敏感）
RETURN_VERDICTS = {
    "PASS": VERDICT_PASS,
    "OK": VERDICT_PASS,
    "FAIL": VERDICT_FAIL,
    "NG": VERDICT_FAIL,
    "IGNORE": VERDICT_IGNORE,
    "SKIP": VERDICT_IGNORE,
}

#: 沙箱白名单内建（**故意**不含 import/open/eval/exec/compile/getattr/vars/globals）
SAFE_BUILTINS: dict[str, Any] = {
    "abs": abs, "all": all, "any": any, "bool": bool, "bytearray": bytearray,
    "bytes": bytes, "chr": chr, "dict": dict, "divmod": divmod, "enumerate": enumerate,
    "filter": filter, "float": float, "format": format, "frozenset": frozenset,
    "hex": hex, "id": id, "int": int, "isinstance": isinstance,
    "issubclass": issubclass, "iter": iter, "len": len, "list": list, "map": map,
    "max": max, "min": min, "next": next, "ord": ord, "pow": pow, "range": range,
    "repr": repr, "reversed": reversed, "round": round, "set": set, "slice": slice,
    "sorted": sorted, "str": str, "sum": sum, "tuple": tuple, "type": type,
    "zip": zip,
    "Exception": Exception, "ArithmeticError": ArithmeticError, "AssertionError": AssertionError,
    "AttributeError": AttributeError, "IndexError": IndexError, "KeyError": KeyError,
    "NameError": NameError, "OverflowError": OverflowError, "RuntimeError": RuntimeError,
    "StopIteration": StopIteration, "TypeError": TypeError, "ValueError": ValueError,
    "ZeroDivisionError": ZeroDivisionError,
}


class ScriptError(Exception):
    """脚本可捕获的 API 错误（非法 hex/串口未开/解析不可用等）。"""


class ScriptStop(Exception):
    """停止标志（正常停止或超时打断）。"""


class ScriptVerdict(Exception):
    """脚本主动判决（pass/fail/ignore），会立即结束脚本。"""

    def __init__(self, verdict: str, reason: str = ""):
        super().__init__(reason or verdict)
        self.verdict = verdict
        self.reason = str(reason or "")


class Frame:
    """一帧原始数据（脚本侧对象）。"""

    __slots__ = ("data",)

    def __init__(self, data: bytes):
        self.data = bytes(data)

    @property
    def hex(self) -> str:
        return " ".join(f"{b:02X}" for b in self.data)

    @property
    def text(self) -> str:
        return self.hex

    def __str__(self) -> str:
        return self.hex

    def __repr__(self) -> str:
        return f"Frame({self.hex})"

    def __len__(self) -> int:
        return len(self.data)


def to_hex_text(value: Any) -> str:
    """Frame / bytes / "68 0E …" → 无空格大写 hex；非法抛 :class:`ScriptError`。"""
    if isinstance(value, Frame):
        return value.hex.replace(" ", "")
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).hex().upper()
    text = str(value or "")
    cleaned = "".join(ch for ch in text if not ch.isspace())
    cleaned = cleaned.replace("0x", "").replace("0X", "")
    if not cleaned:
        raise ScriptError("空帧（不是有效的 HEX）")
    if len(cleaned) % 2:
        raise ScriptError(f"HEX 位数不成对（{len(cleaned)} 位）：{text[:60]}")
    try:
        bytes.fromhex(cleaned)
    except ValueError:
        raise ScriptError(f"不是有效的 HEX：{text[:60]}") from None
    return cleaned.upper()


def json_safe(value: Any, depth: int = 0) -> Any:
    """解析结果 → JSON 安全（bytes → "AA BB"；嵌套 dict/list 递归；其它转 str）。"""
    if depth > 12:
        return str(value)
    if isinstance(value, (bytes, bytearray)):
        return " ".join(f"{b:02X}" for b in bytes(value))
    if isinstance(value, dict):
        return {str(key): json_safe(val, depth + 1) for key, val in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(item, depth + 1) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


class PythonScriptEngine(QObject):
    """Python 脚本执行引擎（`run()` 应在子线程调用）。"""

    log_signal = Signal(str)              # 日志（GUI 线程接收）
    finished_signal = Signal(str, str)    # (verdict: pass/fail/ignore/error, message)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._serial_worker = None
        self._bridge: Optional[FrameBridge] = None
        self._test_vars: dict[str, Any] = {}
        self._parse_provider: Optional[Callable[[str], Any]] = None
        self._send_log_callback: Optional[Callable[[str], None]] = None

        self._stop_requested = False
        self._stop_reason = ""
        self._thread: Optional[threading.Thread] = None
        self._timeout_s = 0.0
        self._watchdog: Optional[threading.Timer] = None
        self._last_frame: Optional[Frame] = None

        self._verdict: Optional[str] = None
        self._message = ""

    # ------------------------------------------------------------------
    # 外部注入
    # ------------------------------------------------------------------
    def set_serial_worker(self, worker):
        self._serial_worker = worker
        if worker is not None and self._bridge is None:
            self._bridge = FrameBridge()
            worker.raw_data_received.connect(
                self._bridge.on_raw_data_received,
                Qt.ConnectionType.DirectConnection,
            )

    def set_test_vars(self, variables: dict):
        """共享测试变量（与 Lua/其它步骤共用同一 dict）。"""
        self._test_vars = variables if variables is not None else {}

    def set_parse_provider(self, fn):
        """``fn(frame_hex: str) -> dict|None``（主窗口按当前协议解析）。"""
        self._parse_provider = fn

    def set_send_log_callback(self, callback):
        self._send_log_callback = callback

    def set_timeout(self, seconds: float):
        """脚本最长执行时间（秒，0=不限）；到点打断。"""
        try:
            self._timeout_s = max(0.0, float(seconds or 0))
        except (TypeError, ValueError):
            self._timeout_s = 0.0

    # ------------------------------------------------------------------
    # 停止
    # ------------------------------------------------------------------
    def request_stop(self, reason: str = ""):
        """请求停止：置标志 + 唤醒阻塞 + 异步异常打断（含死循环）。"""
        self._stop_requested = True
        if reason:
            self._stop_reason = str(reason)
        if self._bridge is not None:
            self._bridge.wake()
        thread = self._thread
        if thread is None or not thread.is_alive():
            return
        if threading.current_thread() is thread:
            return  # 脚本自己调用 stop() 走异常，不做异步注入
        try:
            ident = thread.ident
            if ident:
                ctypes.pythonapi.PyThreadState_SetAsyncExc(
                    ctypes.c_ulong(ident), ctypes.py_object(ScriptStop)
                )
        except Exception:  # noqa: BLE001 —— 打断失败只影响响应速度，不算致命
            pass

    def is_stopped(self) -> bool:
        return self._stop_requested

    # ------------------------------------------------------------------
    # 日志
    # ------------------------------------------------------------------
    def _emit_log(self, msg: str):
        ts = datetime.now().strftime("%H:%M:%S")
        self.log_signal.emit(f"[{ts}] {msg}")

    # ------------------------------------------------------------------
    # API 实现
    # ------------------------------------------------------------------
    def _api_log(self, msg: Any = ""):
        self._emit_log(f"[Python] {msg}")

    def _api_print(self, *args, **_kwargs):
        text = " ".join(str(arg) for arg in args)
        self._emit_log(f"[Python] {text}")

    def _api_send(self, frame: Any) -> bool:
        if self._stop_requested:
            raise ScriptStop(self._stop_reason)
        if self._serial_worker is None or not self._serial_worker.is_open():
            raise ScriptError("串口未打开")
        hex_text = to_hex_text(frame)
        spaced = " ".join(hex_text[i:i + 2] for i in range(0, len(hex_text), 2))
        try:
            ok = self._serial_worker.send_hex_string(spaced)
        except Exception as exc:  # noqa: BLE001
            raise ScriptError(f"发送失败：{type(exc).__name__}: {exc}") from None
        if ok is False:
            raise ScriptError(f"发送失败：{spaced[:60]}")
        self._emit_log(f"[Python发送] {spaced}")
        if self._send_log_callback:
            try:
                self._send_log_callback(f"[Python发送] {spaced}")
            except Exception:  # noqa: BLE001
                pass
        return True

    def _api_wait(self, ms: Any = 1000):
        """等待毫秒（可被停止打断）。"""
        try:
            total = max(0, int(ms))
        except (TypeError, ValueError):
            raise ScriptError(f"等待时间不合法：{ms!r}") from None
        deadline = time.monotonic() + total / 1000.0
        while True:
            if self._stop_requested:
                raise ScriptStop(self._stop_reason)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            time.sleep(min(0.1, remaining))

    def _api_wait_for_frame(self, timeout_ms: Any = 2000):
        if self._bridge is None:
            raise ScriptError("未设置串口（无法等待响应）")
        try:
            total = max(0, int(timeout_ms))
        except (TypeError, ValueError):
            raise ScriptError(f"超时时间不合法：{timeout_ms!r}") from None
        deadline = time.monotonic() + total / 1000.0
        while True:
            if self._stop_requested:
                raise ScriptStop(self._stop_reason)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self._emit_log(f"[Python等待超时] {total}ms 无数据")
                return None
            chunk = self._bridge.wait_for_frame(int(min(remaining, 0.2) * 1000) or 1)
            if chunk is not None:
                frame = Frame(chunk)
                self._last_frame = frame
                self._emit_log(f"[Python接收] {frame.hex}")
                return frame

    def _api_last_frame(self):
        return self._last_frame

    def _api_parse(self, frame: Any):
        if self._parse_provider is None:
            raise ScriptError("无法解析：主窗口未提供解析器")
        hex_text = to_hex_text(frame)
        try:
            result = self._parse_provider(hex_text)
        except Exception as exc:  # noqa: BLE001 —— 脚本侧要能拿到原因
            raise ScriptError(f"解析异常：{type(exc).__name__}: {exc}") from None
        if not isinstance(result, dict) or not result:
            raise ScriptError("解析失败：解析器没有返回结构化结果")
        return json_safe(result)

    def _api_parse_rows(self, frame: Any):
        """摊平行（复用 verdict_engine，与判决条件同一套行语义）。"""
        import verdict_engine as vengine

        result = self._api_parse(frame)
        rows = vengine.flatten_parse_result(result)
        return [
            {
                "path": row.path,
                "field": row.field,
                "value": row.value,
                "raw": row.raw,
                "comment": row.comment,
                "group": row.group,
                "group_index": row.group_index,
            }
            for row in rows
        ]

    def _api_pass(self, reason: Any = ""):
        raise ScriptVerdict(VERDICT_PASS, str(reason or ""))

    def _api_fail(self, reason: Any = ""):
        raise ScriptVerdict(VERDICT_FAIL, str(reason or "脚本判定失败"))

    def _api_ignore(self, reason: Any = ""):
        raise ScriptVerdict(VERDICT_IGNORE, str(reason or ""))

    def _api_stop(self, reason: Any = ""):
        self._stop_requested = True
        self._stop_reason = str(reason or "脚本主动停止")
        raise ScriptStop(self._stop_reason)

    def _api_check(self, condition: Any, reason: Any = ""):
        if not condition:
            raise ScriptVerdict(VERDICT_FAIL, str(reason or "检查未通过"))
        return True

    def _api_get_var(self, name: Any, default: Any = None):
        return self._test_vars.get(str(name), default)

    def _api_set_var(self, name: Any, value: Any):
        self._test_vars[str(name)] = value
        return value

    # ------------------------------------------------------------------
    # 命名空间
    # ------------------------------------------------------------------
    def build_namespace(self) -> dict:
        ns: dict[str, Any] = {
            "__builtins__": dict(SAFE_BUILTINS),
            "__name__": "__test_plan_script__",
        }
        ns.update(
            {
                "send": self._api_send,
                "wait_for_frame": self._api_wait_for_frame,
                "wait": self._api_wait,
                "sleep": self._api_wait,
                "log": self._api_log,
                "print": self._api_print,
                "parse": self._api_parse,
                "parse_rows": self._api_parse_rows,
                "last_frame": self._api_last_frame,
                "pass_case": self._api_pass,
                "fail_case": self._api_fail,
                "ignore_case": self._api_ignore,
                "stop": self._api_stop,
                "check": self._api_check,
                "get_var": self._api_get_var,
                "set_var": self._api_set_var,
                "Frame": Frame,
                "ScriptError": ScriptError,
                "json": json,
                "re": re,
                "struct": struct,
                "math": math,
                "time": time,
            }
        )
        return ns

    # ------------------------------------------------------------------
    # 执行
    # ------------------------------------------------------------------
    def _compile(self, script: str):
        """包成函数执行（支持顶层 ``return``）；语法失败回落原样 exec。"""
        indented = "\n".join("    " + line for line in script.splitlines()) or "    pass"
        wrapped = f"def __test_plan_script__():\n{indented}\n"
        try:
            return compile(wrapped, SCRIPT_FILENAME, "exec"), True
        except SyntaxError:
            return compile(script, SCRIPT_FILENAME, "exec"), False

    def _apply_return(self, result: Any):
        if result is None:
            return
        if isinstance(result, dict):
            key = str(result.get("result") or result.get("verdict") or "").strip().upper()
            reason = str(result.get("reason") or result.get("message") or "")
        else:
            key = str(result).strip().upper()
            reason = ""
        verdict = RETURN_VERDICTS.get(key)
        if verdict is None:
            raise ScriptError(
                f"未识别的判决返回值：{result!r}（应为 PASS / FAIL / IGNORE）"
            )
        self._verdict = verdict
        self._message = reason or str(result)

    def _exception_where(self, exc: BaseException) -> str:
        """异常位置（只取本脚本文件的行号；包函数多 1 行，减回去）。"""
        frames = traceback.extract_tb(exc.__traceback__)
        for frame in reversed(frames):
            if frame.filename == SCRIPT_FILENAME:
                line = frame.lineno - 1 if frame.lineno > 1 else frame.lineno
                return f"第 {line} 行"
        return "未知位置"

    def run(self, script: str):
        """执行脚本（**在子线程调用**）；结束发 ``finished_signal(verdict, message)``。"""
        self._stop_requested = False
        self._stop_reason = ""
        self._verdict = None
        self._message = ""
        self._thread = threading.current_thread()
        self._last_frame = None
        if self._bridge is not None:
            self._bridge.flush()
        started = time.monotonic()
        self._start_watchdog()
        try:
            text = script if isinstance(script, str) else str(script or "")
            if not text.strip():
                raise ScriptError("脚本内容为空")
            code, wrapped = self._compile(text)
            self._emit_log("[Python] 脚本开始执行...")
            ns = self.build_namespace()
            exec(code, ns)  # noqa: S102 —— 自用脚本引擎，沙箱为「防误用」
            if wrapped:
                self._apply_return(ns["__test_plan_script__"]())
            if self._verdict is None:
                raise ScriptError(
                    "脚本未给出判决结果：请调用 pass_case()/fail_case()/ignore_case()，"
                    "或 return \"PASS\"/\"FAIL\"/\"IGNORE\""
                )
        except ScriptVerdict as verdict_exc:
            self._verdict = verdict_exc.verdict
            self._message = verdict_exc.reason
            self._emit_log(
                f"[Python判决] {verdict_exc.verdict}"
                + (f"：{verdict_exc.reason}" if verdict_exc.reason else "")
            )
        except ScriptStop as stop_exc:
            self._verdict = VERDICT_FAIL
            self._message = self._stop_reason or str(stop_exc) or "脚本被停止"
            self._emit_log(f"[Python停止] {self._message}")
        except ScriptError as api_exc:
            self._verdict = VERDICT_FAIL
            self._message = f"脚本错误：{api_exc}"
            self._emit_log(f"[Python错误] {api_exc}")
        except SyntaxError as syntax_exc:
            self._verdict = VERDICT_ERROR
            self._message = f"语法错误（第 {syntax_exc.lineno} 行）：{syntax_exc.msg}"
            self._emit_log(f"[Python语法错误] {syntax_exc.msg}（第 {syntax_exc.lineno} 行）")
        except Exception as exc:  # noqa: BLE001 —— 脚本异常一律转成可读结果
            where = self._exception_where(exc)
            self._verdict = VERDICT_ERROR
            self._message = f"{type(exc).__name__}: {exc} ({where})"
            self._emit_log(f"[Python异常] {self._message}")
        finally:
            self._stop_watchdog()
            elapsed = time.monotonic() - started
            final_verdict = self._verdict or VERDICT_FAIL
            final_message = self._message or "脚本结束（无判决）"
            self._emit_log(
                f"[Python] 脚本结束：{final_verdict}"
                + (f"（{final_message}）" if final_message else "")
                + f"，耗时 {elapsed:.1f}s"
            )
            self._thread = None
            self.finished_signal.emit(final_verdict, final_message)

    # ------------------------------------------------------------------
    # 看门狗
    # ------------------------------------------------------------------
    def _start_watchdog(self):
        self._stop_watchdog()
        if self._timeout_s <= 0:
            return
        self._watchdog = threading.Timer(
            self._timeout_s,
            lambda: self.request_stop(f"脚本执行超时（{self._timeout_s:g}s）"),
        )
        self._watchdog.daemon = True
        self._watchdog.start()

    def _stop_watchdog(self):
        if self._watchdog is not None:
            self._watchdog.cancel()
            self._watchdog = None

    @staticmethod
    def is_available() -> bool:
        return True


# --------------------------------------------------------------------------
# Python 脚本模板（编辑器「插入模板」用）
# --------------------------------------------------------------------------
PY_TEMPLATES = {
    "空脚本": '''# Python 脚本模板（测试方案页）
# 可用: send / wait_for_frame / wait / log / print / parse / parse_rows
#       last_frame / pass_case / fail_case / ignore_case / stop / check
#       get_var / set_var
# 模块: json / re / struct / math / time（没有 import）

log("脚本开始")
send("68 0E 00 00 00 00 68 11 04 33 33 33 33 16")
resp = wait_for_frame(3000)
if resp is None:
    fail_case("3 秒内没有收到应答")
log("收到：" + resp.hex)
pass_case("脚本完成")
''',
    "完整流程：发送→重试→解析→判决": '''# 完整流程演示：发送 → 等应答（带重试）→ 解析 → 结构化判决
# 用法：把 SEND_FRAME 换成要发的帧；EXPECT_FIELD / EXPECT_VALUE 按需填（留空=只判结构）
SEND_FRAME = "68 0E 00 00 00 00 68 11 04 33 33 33 33 16"   # ← 待发送的帧
TIMEOUT_MS = 3000     # 每次等应答的超时（ms）
RETRIES = 3           # 无应答时重发次数
EXPECT_FIELD = ""     # 要判的字段名（如 "相序类型"；留空跳过字段判决）
EXPECT_VALUE = ""     # 期望的解析值（如 "三相表ABC(正常相序)"）
ALLOW_IGNORE = False  # True=字段不符时记「忽略」（不算失败、继续下一项）

log("=== 1/4 发送 ===")
resp = None
for attempt in range(1, RETRIES + 1):
    send(SEND_FRAME)
    log(f"第 {attempt}/{RETRIES} 次已发送，等待 {TIMEOUT_MS}ms ...")
    resp = wait_for_frame(TIMEOUT_MS)
    if resp is not None:
        break
if resp is None:
    fail_case(f"{RETRIES} 次重发都没有应答")

log(f"=== 2/4 收到应答（{len(resp.data)} 字节）: {resp.hex}")

log("=== 3/4 解析 ===")
data = parse(resp)                       # 当前协议解析器（JSON 安全，可 json.dumps）
rows = parse_rows(resp)                  # 摊平行：path/field/value/raw/comment/group
log(f"解析顶层键: {list(data.keys())}")
log(f"摊平行 {len(rows)} 行，样例: {rows[0] if rows else '（空）'}")
if not data or not rows:
    fail_case("解析结果为空（检查协议选择 / 帧结构）")

log("=== 4/4 判决 ===")
# 4.1 结构判决：容错解析会用 ⚠/❌ 标注结构性错误，出现即判失败
bad = [f'{r["field"]}: {r["value"]}' for r in rows
       if "❌" in str(r["value"]) + str(r["comment"])]
if bad:
    fail_case("解析器报告错误: " + "; ".join(bad[:3]))
# 4.2 字段判决（EXPECT_FIELD 留空则跳过）
if EXPECT_FIELD:
    hits = [r for r in rows if r["field"] == EXPECT_FIELD]
    if not hits:
        fail_case(f"解析结果里没有字段「{EXPECT_FIELD}」")
    got = hits[0]["value"]
    if got != EXPECT_VALUE:
        msg = f"{EXPECT_FIELD}: 期望 {EXPECT_VALUE} 实际 {got}"
        if ALLOW_IGNORE:
            ignore_case(msg)             # 记「忽略」：不算失败，继续下一项
        fail_case(msg)
    log(f"字段「{EXPECT_FIELD}」= {got} ✔")

pass_case(f"收发+解析+判决通过：应答 {len(resp.data)} 字节，解析 {len(rows)} 行")
''',
    "发送-等待-解析-判决": '''# 发送 → 等待 → 解析 → 判定
send("68 0E 00 00 00 00 68 11 04 33 33 33 33 16")
resp = wait_for_frame(3000)
if resp is None:
    fail_case("无应答")
data = parse(resp)                # 解析器结构化结果（JSON 安全）
log(json.dumps(data, ensure_ascii=False)[:200])

# 按摊平行判（path/field/value/group 与「判决条件」语义一致）
rows = parse_rows(resp)
ok_rows = [r for r in rows if r["field"] == "相序类型"]
if not ok_rows:
    fail_case("解析结果里没有「相序类型」字段")
check(ok_rows[0]["value"] == "三相表ABC(正常相序)",
      "相序类型不符：期望 三相表ABC(正常相序)，实际 " + ok_rows[0]["value"])
pass_case("判定通过")
''',
    "相位识别四节点判定": '''# 相位识别：对 4 个从节点各判 相序类型 / 相线标识 / 模块类型
EXPECT = {
    "001020108633": ("三相表ABC(正常相序)", "B相", "单相表"),
    "000000000021": ("三相表BAC(逆相序)", "A相,B相,C相", "三相表"),
    "042111990943": ("三相表CAB(逆相序)", "A相,B相,C相", "三相表"),
    "000000000032": ("零火反接", "A相", "单相表"),
}
FIELDS = ("相序类型", "相线标识", "模块类型")

resp = wait_for_frame(3000)
if resp is None:
    fail_case("3 秒内没有收到相位识别应答")
rows = parse_rows(resp)
nodes = [r for r in rows if r["field"] == "从节点地址"]
if not nodes:
    fail_case("解析结果里没有从节点地址")

bad = []
for node in nodes:
    addr = node["value"]
    want = EXPECT.get(addr)
    if not want:
        bad.append(f"{addr}: 未配置期望值")
        continue
    for field, expected in zip(FIELDS, want):
        hit = [r for r in rows
               if r["group"] == addr and r["field"] == field]
        got = hit[0]["value"] if hit else "<缺失>"
        if got != expected:
            bad.append(f"{addr} {field}: 期望 {expected} 实际 {got}")

if bad:
    fail_case("; ".join(bad))
pass_case(f"{len(nodes)} 个节点相位判定通过")
''',
}
