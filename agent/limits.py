"""What one person, one connection and one day may cost."""
import os

MAX_LECTURE_HOURS = float(os.environ.get("MAX_LECTURE_HOURS", "3"))
# Speech recognition and AI cost money. A browser's limit ends with its cookie, so the connection has one too.
# It is higher, because people in one hostel or library can share an address.
VISITOR_HOURS = float(os.environ.get("VISITOR_HOURS_PER_DAY", "4"))
ADDRESS_HOURS = float(os.environ.get("ADDRESS_HOURS_PER_DAY", "8"))
TOTAL_HOURS = float(os.environ.get("TOTAL_HOURS_PER_DAY", "12"))

NOTES_LEAST = 600                           # notes count as at least ten minutes of audio
WORDS_PER_SECOND, LETTERS_PER_WORD = 140 / 60, 6


def notes_seconds(segments):
    """Notes as seconds of speech. Letters count too, for text written without spaces."""
    words = sum(len(s.words) for s in segments)
    letters = sum(len(w.text) for s in segments for w in s.words)
    return max(NOTES_LEAST, max(words, letters / LETTERS_PER_WORD) / WORDS_PER_SECOND)


def refusal(state, owner, address, seconds):
    """Why this much more is not possible today, or an empty string."""
    if (state.used_today(owner=owner) + seconds > VISITOR_HOURS * 3600
            or address and state.used_today(address=address) + seconds > ADDRESS_HOURS * 3600):
        return "We cannot take more from you today. Please come back tomorrow."
    if state.used_today() + seconds > TOTAL_HOURS * 3600:
        return "We are full for today. Please come back tomorrow."
    return ""
