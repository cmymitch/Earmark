"""Open Earmark in its own window."""

import argparse
import json
import socket
import sys
import threading
import time
import urllib.request
from pathlib import Path

PORT = 8756
ICON = Path(__file__).parent / "static" / "icon.ico"


def complain(message: str) -> None:
    """Show a problem even when there is no console to print it to."""
    print(message, file=sys.stderr)
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, message, "Earmark", 0x10)


def call(port: int, path: str, method: str = "GET"):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method)
    with opener.open(request, timeout=2) as reply:
        return json.load(reply)


def already_running(port: int) -> bool:
    """If Earmark is open already, bring its window forward."""
    try:
        return call(port, "/api/window", "POST") == {"app": "earmark"}
    except (OSError, ValueError):
        return False


def choose_port(wanted: int) -> int:
    # Keeping one address means the microphone permission is only asked for once.
    for port in (wanted, 0):
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", port))
                return probe.getsockname()[1]
            except OSError:
                continue
    raise OSError("no free port")


def main() -> None:
    parser = argparse.ArgumentParser(prog="earmark")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--browser", action="store_true", help="use a web browser instead of the Earmark window")
    parser.add_argument("--no-window", action="store_true", help="only run the server")
    args = parser.parse_args()

    from .app import create_app, data_folder

    data = data_folder()
    data.mkdir(parents=True, exist_ok=True)
    if sys.stdout is None or sys.stderr is None:  # started without a console
        sys.stdout = sys.stderr = open(data / "earmark.log", "w", encoding="utf-8", buffering=1)

    if already_running(args.port):
        return

    import uvicorn

    port = choose_port(args.port)
    url = f"http://127.0.0.1:{port}"
    app = create_app(data)
    # Always loopback: there is no login, so Earmark must not be reachable from the network.
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))

    if args.browser or args.no_window:
        if args.browser:
            import webbrowser

            threading.Timer(1.5, webbrowser.open, [url]).start()
        print(f"Earmark is running at {url}. Press Ctrl+C to stop.")
        server.run()
        return

    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        if not thread.is_alive():
            raise RuntimeError(f"Earmark's server didn't start. Details are in {data / 'earmark.log'}")
        time.sleep(0.05)
    show(app, url, data)
    server.should_exit = True
    thread.join(timeout=3)


def show(app, url: str, data: Path) -> None:
    """Run the window. Returns once it is closed."""
    import webview

    if sys.platform == "win32":
        import ctypes

        # Gives Earmark its own taskbar button instead of sharing Python's.
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Earmark")

        import webview.platforms.winforms as winforms

        if winforms.renderer != "edgechromium":
            raise RuntimeError(
                "Earmark needs Microsoft's WebView2 Runtime, which is missing from this computer.\n\n"
                "Install it from https://developer.microsoft.com/microsoft-edge/webview2 and start Earmark again."
            )

    webview.settings["ALLOW_DOWNLOADS"] = True  # for exporting notes
    window = webview.create_window(
        "Earmark", url, width=1360, height=860, min_size=(420, 560), text_select=True, background_color="#dfe7f5"
    )

    def closing():
        window.confirm_close = bool(app.state.live)

    def forward():
        window.restore()
        window.show()

    window.events.closing += closing
    app.state.show_window = forward
    webview.start(
        private_mode=False,  # remembers the microphone permission
        storage_path=str(data / "window"),
        icon=str(ICON),
        localization={
            "global.quitConfirmation": "A recording is still running. Close Earmark and stop recording? "
                                       "What you have so far is kept."
        },
    )
