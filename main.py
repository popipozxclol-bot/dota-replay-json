"""Android / Kivy APK entry point for Dota 2 Replay -> Detailed JSON."""

from __future__ import annotations

import os
import traceback
from pathlib import Path

# Force pure-Python protobuf backend on Android when native _upb wheel is absent
os.environ.setdefault("PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION", "python")


def _show_startup_error(err_text: str) -> None:
    """Persist startup traceback and display it in a minimal Kivy screen on Android."""
    traceback.print_exc()
    for base in (
        Path(os.environ.get("ANDROID_PRIVATE") or Path.home()),
        Path("/storage/emulated/0/Download/DotaReplayJSON"),
    ):
        try:
            base.mkdir(parents=True, exist_ok=True)
            (base / "crash_log.txt").write_text(err_text, encoding="utf-8")
        except OSError:
            pass

    try:
        from kivy.app import App
        from kivy.core.clipboard import Clipboard
        from kivy.core.window import Window
        from kivy.metrics import dp, sp
        from kivy.uix.boxlayout import BoxLayout
        from kivy.uix.button import Button
        from kivy.uix.label import Label
        from kivy.uix.scrollview import ScrollView

        Window.clearcolor = (0.12, 0.04, 0.04, 1)

        class _CrashApp(App):
            def build(self) -> BoxLayout:
                box = BoxLayout(orientation="vertical", padding=dp(14), spacing=dp(10))
                hdr = Label(
                    text="Ошибка запуска Dota Replay JSON:",
                    size_hint_y=None,
                    height=dp(36),
                    font_size=sp(17),
                    color=(1, 0.92, 0.92, 1),
                    bold=True,
                    halign="left",
                    valign="middle",
                )
                hdr.bind(size=lambda inst, val: setattr(inst, "text_size", (val[0], None)))
                box.add_widget(hdr)

                scroll = ScrollView(do_scroll_x=False, bar_width=dp(6))
                err_lbl = Label(
                    text=err_text or "(пустой traceback)",
                    font_size=sp(13),
                    color=(1, 0.95, 0.95, 1),
                    halign="left",
                    valign="top",
                    size_hint_y=None,
                )
                err_lbl.bind(
                    width=lambda inst, w: setattr(inst, "text_size", (max(w, dp(200)), None)),
                    texture_size=lambda inst, ts: setattr(inst, "height", max(ts[1] + dp(16), dp(100))),
                )
                scroll.add_widget(err_lbl)
                box.add_widget(scroll)

                copy_btn = Button(
                    text="Скопировать текст ошибки",
                    size_hint_y=None,
                    height=dp(44),
                    font_size=sp(14),
                    background_normal="",
                    background_color=(0.75, 0.22, 0.22, 1),
                )

                def _copy(*_a: object) -> None:
                    try:
                        Clipboard.copy(err_text)
                        copy_btn.text = "Скопировано в буфер обмена"
                    except Exception:
                        pass

                copy_btn.bind(on_release=_copy)
                box.add_widget(copy_btn)
                return box

        _CrashApp().run()
    except Exception:
        pass


def main() -> None:
    try:
        from dota_json.mobile_compat import install_mobile_compat

        install_mobile_compat()
        from dota_json.mobile_gui import launch_mobile_app

        launch_mobile_app()
    except Exception:
        _show_startup_error(traceback.format_exc())


if __name__ == "__main__":
    main()
