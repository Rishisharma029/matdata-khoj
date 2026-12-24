"""Launch script for Smart Hindi Electoral Roll Finder."""

import os
import threading
import webbrowser

import uvicorn


def _open_browser(url: str) -> None:
    try:
        webbrowser.open(url)
    except Exception:
        pass


if __name__ == "__main__":
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8765"))
    url = f"http://{host}:{port}"
    print("=" * 60)
    print("  Matdata Khoj / Electoral Roll Finder (Hindi & English)")
    print(f"  Open in browser: {url}")
    print("  Supports up to 30 PDFs | Active + DELETED detection")
    print("=" * 60)
    if os.environ.get("NO_BROWSER") != "1":
        threading.Timer(1.2, _open_browser, args=(url,)).start()
    uvicorn.run("app.main:app", host=host, port=port, reload=False, log_level="info")
