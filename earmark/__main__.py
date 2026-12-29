import argparse
import threading
import webbrowser

import uvicorn


def main() -> None:
    parser = argparse.ArgumentParser(prog="earmark")
    parser.add_argument("--port", type=int, default=8756)
    parser.add_argument("--no-browser", action="store_true", help="don't open a browser window")
    args = parser.parse_args()

    # Always loopback: there is no login, so Earmark must not be reachable from the network.
    url = f"http://127.0.0.1:{args.port}"
    if not args.no_browser:
        threading.Timer(1.5, webbrowser.open, [url]).start()
    print(f"Earmark is running at {url}. Press Ctrl+C to stop.")
    uvicorn.run("earmark.app:create_app", factory=True, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
