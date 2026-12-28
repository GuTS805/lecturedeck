import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def reply():
    return json.loads((FIXTURES / "deepgram_sample.json").read_text(encoding="utf-8"))


@pytest.fixture
def segments(reply):
    from agent.transcribe import parse
    from agent.transcript import number
    return number(parse(reply))


def raw(**kw):
    card = {"type": "cloze", "front": "", "back": "", "extra": "", "topic": "deadlocks", "kind": "definition",
            "text": "OS, deadlocks: {{c1::Mutual exclusion}} means one process uses a resource at a time.",
            "quote": "Mutual exclusion means only one process can use a resource", "importance": 5}
    return card | kw
