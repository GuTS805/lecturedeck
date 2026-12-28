import threading
from types import SimpleNamespace

import requests

from agent.main import SITE, server


def test_demo_page_is_served_and_nothing_else():
    web = server(SimpleNamespace(), 0)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{web.server_port}"
    try:
        assert "LectureDeck" in requests.get(base + "/").text
        cards = requests.get(base + "/cards.json").json()
        assert all((SITE / "clips" / c["clip"]).is_file() for c in cards)
        assert requests.get(f"{base}/clips/{cards[0]['clip']}").headers["Content-Type"] == "audio/mpeg"
        for path in ("/nope", "/clips", "/%2e%2e/README.md"):
            assert requests.get(base + path).status_code == 404
        raw = requests.Session()
        request = requests.Request("GET", base).prepare()
        request.url = base + "/../agent/main.py"
        assert raw.send(request).status_code == 404
    finally:
        web.shutdown()
