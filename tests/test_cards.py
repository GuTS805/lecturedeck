import pytest

from agent import cards
from agent.cards import close_cloze_braces, normalize, select
from agent.transcript import Segment, Word
from conftest import raw


def reasons(items, segments):
    return [r for r, _ in select(items, segments)[1]]


def test_quote_and_time_come_from_the_transcript(segments):
    kept, _ = select([raw(quote="mutual exclusion MEANS only one proces can use a resource")], segments)
    first = segments[2].words[0]
    assert kept[0].quote == "Mutual exclusion means only one process can use a resource"
    assert kept[0].start == first.start and kept[0].end == segments[2].words[9].end


def test_hindi_quote_matches(segments):
    kept, _ = select([raw(quote="का मतलब है कि हर process अगले process")], segments)
    assert kept[0].segment == 3
    assert normalize("हिंदी") == "हिंदी"


@pytest.mark.parametrize("change, reason", [
    ({"quote": "Semaphores were invented by Dijkstra in the sixties"}, "quote not in transcript"),
    ({"quote": "only one process can"}, "quote too short"),
    ({"text": "Deadlock: {{c1::Deadlock}} is when every process waits."}, "question gives away the answer"),
    ({"text": "OS: what is {{c1::mutual exclusion}} in this lecture?"}, "needs the lecture to make sense"),
    ({"text": "No gap here at all."}, "cloze card without exactly one gap"),
    ({"text": "{{c1::Mutual}} and {{c2::exclusion}} are words."}, "cloze card without exactly one gap"),
    ({"text": "As mentioned, {{c1::mutual exclusion}} is needed."}, "needs the lecture to make sense"),
    ({"text": "{{c1::Yes}} " + "word " * 26}, "question too long"),
    ({"text": "OS: it is {{c1::" + "word " * 16 + "}}"}, "answer too long"),
    ({"text": "{{c1::Everything hidden}}"}, "empty question or answer"),
    ({"type": "essay"}, "wrong shape"),
])
def test_bad_cards_are_rejected(segments, change, reason):
    assert reasons([raw(**change)], segments) == [reason]


def test_a_lecture_about_video_keeps_its_cards(segments):
    kept, _ = select([raw(text="Codecs: {{c1::Keyframes}} let the video start anywhere in the recording.")], segments)
    assert len(kept) == 1


def test_answer_missing_from_the_quote_is_only_marked(segments):
    kept, _ = select([raw(), raw(text="OS: a {{c1::semaphore}} counts free resources.")], segments)
    assert [cards.answer_is_in_quote(c) for c in kept] == [True, False]


def test_non_dict_card_is_rejected(segments):
    assert reasons(["hello"], segments) == ["wrong shape"]


def test_duplicates_go_but_two_gaps_in_one_sentence_stay(segments):
    same = "OS: banker's algorithm keeps the {{c1::system}} in a safe state."
    other = "OS: banker's algorithm keeps the system in a {{c1::safe}} state."
    quote = segments[4].text
    kept, bad = select([raw(text=same, quote=quote), raw(text=same, quote=quote), raw(text=other, quote=quote)], segments)
    assert (len(kept), bad[0][0]) == (2, "duplicate")


def test_limit_keeps_the_most_important(segments):
    items = [raw(text=f"Topic {i}: the value is {{{{c1::{w}}}}}.", importance=i)
             for i, w in enumerate(["alpha", "bravo", "charlie", "delta"], 1)]
    kept, bad = select(items, segments)      # a very short part allows two cards
    assert [c.answer for c in kept] == ["charlie", "delta"]
    assert len(bad) == 2


def test_latex_braces_do_not_end_the_cloze_early():
    fixed = close_cloze_braces(r"Energy is {{c1::\( \frac{a}{b^{2}} \)}} here")
    assert cards.CLOZE.findall(fixed) == [("1", r"\( \frac{a}{b^{2} } \)")]
    assert "}}" not in close_cloze_braces(r"{{c1::x^{2}}} end").replace("}} end", "")


def test_chunks_cover_everything_and_join_a_short_tail():
    segs = [Segment([Word("w", m * 60.0, m * 60.0 + 59)], index=m) for m in range(20)]
    parts = cards.chunk(segs)
    assert [s.index for p in parts for s in p] == list(range(20))
    assert len(parts) == 2


def test_prompt_is_filled(segments):
    p = cards.build_prompt("OS: L07 {transcript}", segments)
    assert "{min_cards}" not in p and "{{c1::Circular wait}}" in p and "[00:01]" in p
    assert p.count("Banker's algorithm grants") == 1


def test_broken_json_is_asked_again(segments, monkeypatch):
    answers = [ValueError("bad"), {"cards": [1]}]

    def ask(*_):
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a
    monkeypatch.setattr(cards.llm, "ask_json", ask)
    assert cards.propose(None, "x", segments) == [1]


def test_cards_follow_the_lecture_order_without_repeats(segments):
    late = select([raw(text="OS: {{c1::Banker's algorithm}} avoids deadlock.", quote=segments[4].text)], segments)
    early = select([raw()], segments)
    kept, bad = cards.merge([late, early, early])
    assert [c.segment for c in kept] == [2, 4] and [r for r, _ in bad] == ["duplicate"]
