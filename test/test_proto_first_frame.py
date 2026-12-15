"""启动首帧：协议下拉必须有初始协议 + 协议组首帧就摆好（1.26.45 回归）。

现场（用户 2026-12-15，1.26.44 exe）：软件启动后顶部「协议选项」是一个白框/空白，
重新选择一次具体协议立刻恢复。根因：构造期信号连接在 addItem 之后，索引没变化
（上次就是 0）时 `currentIndexChanged` 不发信号 ⇒ `_on_protocol_changed` 一次都不跑，
下拉宽度/占位符/协议专属 tab/协议组换行停在构造态。

本测试钉住四条：
1) 启动时 `_on_protocol_changed` **恰跑一次**（不同 saved 协议路径一致）；
2) `protocol_combo` 有有效协议（索引/文字）；
3) `show()` 之后**不跑事件循环**，下拉几何必须落在协议组内、不是默认 270x480；
4) 最大化启动同样成立。
"""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, '.')
sys.path.insert(0, 'test')
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import _path_setup  # noqa: E402,F401
import _config_sandbox  # noqa: E402,F401

_config_sandbox.install()
import app_paths  # noqa: E402

from PySide6.QtWidgets import QApplication  # noqa: E402

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"[OK] {name}")
    else:
        FAIL += 1
        print(f"[NG] {name}: {detail}")


def write_config(protocol) -> Path:
    path = Path(tempfile.mkdtemp()) / "config.json"
    path.write_text(
        json.dumps(
            {
                "serial": {"port": "COM16", "baudrate": 9600, "parity": "E", "stopbits": 1},
                "ui": {"theme": "default", "font_size": 10},
                "parse": {"protocol": protocol},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return path


def build_window(app, path: Path, maximize=False):
    import main_gui as G

    orig = app_paths.data_path
    app_paths.data_path = lambda name: (path if name == "config.json" else orig(name))
    G.data_path = lambda name: (path if name == "config.json" else orig(name))

    calls = []
    orig_slot = G.MainWindow._on_protocol_changed

    def spy(self, index):
        calls.append(int(index))
        return orig_slot(self, index)

    G.MainWindow._on_protocol_changed = spy
    fit_calls = []
    try:
        win = G.MainWindow()
        orig_fit = win._fit_combo_to_current

        def fit_spy(combo, *a, **k):
            if combo is win.protocol_combo:
                fit_calls.append(1)
            return orig_fit(combo, *a, **k)

        win._fit_combo_to_current = fit_spy
        if maximize:
            win.showMaximized()
        else:
            win.show()
    finally:
        G.MainWindow._on_protocol_changed = orig_slot
    return win, calls, fit_calls


def assert_first_frame(win, calls, fit_calls, expect_index, tag):
    combo = win.protocol_combo
    group = win.proto_group
    check(f"[{tag}] 启动时协议初始化恰跑一次", calls == [expect_index], calls)
    check(f"[{tag}] 协议索引有效", combo.currentIndex() == expect_index,
          combo.currentIndex())
    check(f"[{tag}] 协议文字非空", bool(combo.currentText()), repr(combo.currentText()))
    geo = combo.geometry()
    check(f"[{tag}] 下拉不是默认几何（首帧已排版）",
          (geo.x(), geo.y(), geo.width(), geo.height()) != (0, 0, 270, 480),
          geo.getRect())
    check(f"[{tag}] 下拉首帧可见", combo.isVisible())
    check(f"[{tag}] 首帧重排已执行", bool(getattr(win, "_proto_first_reflowed", False)))
    check(f"[{tag}] 首帧前按最终字体重新拟合下拉宽度", bool(fit_calls), len(fit_calls))
    lay = group.layout()
    inside = True
    detail = []
    for i in range(lay.count()):
        item = lay.itemAt(i)
        wid = item.widget()
        if wid is None or not wid.isVisible():
            continue
        rect = item.geometry()
        detail.append((wid.objectName() or type(wid).__name__, rect.getRect()))
        if rect.left() < 0 or rect.top() < 0 or \
                rect.right() > group.width() or rect.bottom() > group.height():
            inside = False
    check(f"[{tag}] 首帧所有可见子项都落在协议组内", inside, detail[:4])


def main():
    app = QApplication.instance() or QApplication([])

    for proto, expect in ((0, 0), (7, 7), (3, 3), (99, 0)):
        win, calls, fit_calls = build_window(app, write_config(proto))
        assert_first_frame(win, calls, fit_calls, expect, f"proto={proto}")
        win.close()
        app.processEvents()

    win, calls, fit_calls = build_window(app, write_config(0), maximize=True)
    assert_first_frame(win, calls, fit_calls, 0, "maximized")
    win.close()
    app.processEvents()

    print(f"结果: PASS={PASS} FAIL={FAIL}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    os._exit(code)
