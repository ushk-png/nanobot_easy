from nanobot.agent.repetition_guard import RepeatedSentenceGuard, trim_repeated_sentences

SENTENCE = "기존 사용자 홈 설정은 변경하지 않습니다."


def test_keeps_three_copies_and_drops_the_run() -> None:
    text = " ".join([SENTENCE] * 12)
    trimmed = trim_repeated_sentences(text)
    assert trimmed.count(SENTENCE) == 3


def test_stream_stops_feeding_after_the_limit() -> None:
    guard = RepeatedSentenceGuard()
    shown = "".join(guard.feed(SENTENCE + " ") for _ in range(8))
    assert shown.count(SENTENCE) == 3
    assert guard.feed(SENTENCE) == ""
    assert guard.stopped


def test_short_and_varied_text_is_unchanged() -> None:
    text = "키는 교체했습니다. 래퍼를 추가합니다. 홈 설정은 그대로 둡니다."
    assert trim_repeated_sentences(text) == text


# --- P1-37: only consecutive repeats are a loop -------------------------------

OTHER = "첫 번째 파일은 정상적으로 읽혔습니다."
CONCLUSION = "결론: 네 파일 모두 문제가 없습니다."


def test_consecutive_fourth_repeat_is_trimmed() -> None:
    text = " ".join([SENTENCE] * 4) + " " + CONCLUSION
    trimmed = trim_repeated_sentences(text)
    assert trimmed.count(SENTENCE) == 3
    assert CONCLUSION not in trimmed


def test_non_consecutive_repeats_keep_the_whole_answer() -> None:
    text = " ".join(
        part
        for i in range(1, 5)
        for part in (SENTENCE, f"{i}번째 파일은 정상적으로 읽혔습니다.")
    ) + " " + CONCLUSION
    assert text.count(SENTENCE) == 4
    assert trim_repeated_sentences(text) == text


def test_repeats_separated_by_other_sentences_keep_the_whole_answer() -> None:
    text = " ".join([SENTENCE, OTHER] * 5) + " " + CONCLUSION
    assert text.count(SENTENCE) == 5
    assert trim_repeated_sentences(text) == text


def test_consecutive_run_after_earlier_repeats_is_still_trimmed() -> None:
    text = SENTENCE + " " + OTHER + " " + " ".join([SENTENCE] * 4) + " " + CONCLUSION
    trimmed = trim_repeated_sentences(text)
    assert trimmed.count(SENTENCE) == 4  # one earlier copy + three in the run
    assert CONCLUSION not in trimmed


def test_short_sentences_are_not_affected() -> None:
    short = "네 알겠습니다."
    assert len(" ".join(short.split())) < 12
    text = " ".join([short] * 8) + " " + CONCLUSION
    assert trim_repeated_sentences(text) == text
    guard = RepeatedSentenceGuard()
    shown = "".join(guard.feed(short + " ") for _ in range(8))
    assert shown == (short + " ") * 8
    assert not guard.stopped


def test_stream_non_consecutive_repeats_are_all_shown() -> None:
    guard = RepeatedSentenceGuard()
    deltas = []
    for i in range(1, 6):
        deltas.append(SENTENCE + " ")
        deltas.append(f"{i}번째 파일은 정상적으로 읽혔습니다. ")
    shown = "".join(guard.feed(delta) for delta in deltas)
    assert shown == "".join(deltas)
    assert not guard.stopped


def test_stream_consecutive_repeats_still_stop() -> None:
    guard = RepeatedSentenceGuard()
    shown = "".join(guard.feed(SENTENCE + " ") for _ in range(6))
    assert shown.count(SENTENCE) == 3
    assert guard.stopped
