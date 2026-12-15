"""脚本引擎共用的串口帧桥接（Lua / Python 脚本的**唯一实现**）。

把 `SerialWorker.raw_data_received`（串口读线程，DirectConnection）投递进
线程安全队列，脚本线程用 :meth:`FrameBridge.wait_for_frame` **阻塞**取下一帧。

语义：
- `on_raw_data_received(data)`：保存「最新一帧」（后到覆盖先到）并唤醒等待者；
- `wait_for_frame(timeout_ms)`：**先查已到达的帧再阻塞**（旧实现在 wait 前 clear
  event，先到的帧会白等一个超时）；超时返回 None；
- `wake()`：唤醒等待者（停止脚本时用，避免 CPU 空转）；
- `flush()`：丢弃未取走的帧（项开始时清场）。
"""

import threading
import time
from typing import Optional


class FrameBridge:
    """串口原始字节 → 阻塞式取帧。"""

    def __init__(self):
        self._frame_event = threading.Event()
        self._last_frame: Optional[bytes] = None
        self._lock = threading.Lock()

    # ---- 生产者（串口线程）----
    def on_raw_data_received(self, data: bytes):
        """由 `SerialWorker.raw_data_received` 直接调用（DirectConnection）。"""
        with self._lock:
            self._last_frame = bytes(data)
        self._frame_event.set()

    # ---- 消费者（脚本线程）----
    def wait_for_frame(self, timeout_ms: int) -> Optional[bytes]:
        """阻塞等待一帧；超时返回 ``None``。"""
        timeout = max(0, int(timeout_ms)) / 1000.0
        deadline = time.monotonic() + timeout
        while True:
            with self._lock:
                if self._last_frame is not None:
                    frame = self._last_frame
                    self._last_frame = None
                    self._frame_event.clear()
                    return frame
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            self._frame_event.wait(remaining)

    def wake(self) -> None:
        """唤醒正在等待的脚本线程（停止时用）。"""
        self._frame_event.set()

    def flush(self) -> None:
        """丢弃未取走的帧并复位唤醒标志。"""
        with self._lock:
            self._last_frame = None
        self._frame_event.clear()
