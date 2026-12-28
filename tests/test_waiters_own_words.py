"""bin/heard-first: a turn that holds the mouth's own words. They are cut out and the user's are
kept; a turn that is only the mouth's wakes nobody. Made-up sentences in the shapes of a day on
laptop speakers, where a seat named in its own opening ("Ada here. ...") woke itself."""
import json

import pytest

from tests.test_waiters import DAY, at, heard, run

LINE = ("Ada here. Result: bookview does not run on this tablet as it is. The sidebar needs a "
        "print-only layout module. It would need porting, which I can do on a copy. Shall I?")
SECOND = "Ada here. Okay, I'll leave the tablet alone. The new shelf list waits for you to open the drawer."


def fire(tmp, turn, lines=((0, 12, LINE),), end=13.2, span=12, rules=("reply:ada", r"turn:^\W*ada\b"),
         extra=()):
    """What heard-first prints for TURN, (row or None, exit code)."""
    recs = []
    for i, (a, b, text) in enumerate(lines):
        recs.append({"ts": at(a), "kind": "saying", "utt": f"u{i}", "agent": "ada", "source": "mouth",
                     "device": "Speakers", "text": text})
        recs.append({"ts": at(b), "kind": "said", "utt": f"u{i}", "agent": "ada", "source": "mouth",
                     "device": "Speakers", "played_s": b - a - 0.5})
    recs.append({"ts": at(end), "seq": 7, "kind": "turn", "source": "mic", "text": turn,
                 "t0": 100.0, "t1": 100.0 + span})
    logs = heard(tmp, sorted(recs, key=lambda r: r["ts"]))
    state = tmp / "heard.state"
    state.write_text(json.dumps({"offsets": {str(logs / DAY): 0}}))
    p = run("heard-first", tmp, *(x for r in rules for x in ("--rule", r)), "--state", str(state),
            "--timeout", "1", "--speaker-wait", "0", *extra)
    assert p.returncode in (0, 124), p.stderr
    return (json.loads(p.stdout) if p.returncode == 0 else None), p.returncode


RETYPED = ("Ada here, result. Book view does not run on this tablet as it is. The side bar needs a "
           "print only lay out module. It would need porting, which I can do on a copy, shall I?")


def test_its_own_line_retyped_wakes_nobody(tmp_path):
    assert fire(tmp_path, RETYPED) == (None, 124)


def test_echo_flag_still_gives_it_whole(tmp_path):
    rec, _ = fire(tmp_path, RETYPED, extra=("--echo",))
    assert rec["text"] == RETYPED and "echo_words" not in rec


def test_two_lines_of_its_own_in_one_turn_wake_nobody(tmp_path):
    rec, code = fire(tmp_path, RETYPED + " Ada here, okay, I'll leave the tablet alone. The new shelf "
                     "list waits for you to open the drawer.", lines=((0, 12, LINE), (12.5, 20, SECOND)),
                     end=21, span=20)
    assert (rec, code) == (None, 124)


@pytest.mark.parametrize("his", ["Yes, please do that.", "Okay, then let's plan that separate job.",
                                 "No.", "Stop!", "Yes"])
def test_the_answer_after_the_line_is_kept_without_the_line(tmp_path, his):
    rec, _ = fire(tmp_path, f"{RETYPED} {his}", end=16, span=15)
    assert rec["text"] == his and rec["heard_text"].startswith("Ada here, result.")
    assert rec["echo_words"] > 30 and rec["rule"] == "reply:ada"


@pytest.mark.parametrize("his", ["Now what about the kitchen lamp, is it on?", "Stop.", "No, wait."])
def test_words_before_the_line_are_kept(tmp_path, his):
    rec, _ = fire(tmp_path, f"{his} {RETYPED}", end=13.2, span=17, rules=("turn",))
    assert rec["text"] == his


@pytest.mark.parametrize("opening", ["Headless", "Not less", "Without list"])
def test_the_lines_own_opening_misheard_is_not_the_user(tmp_path, opening):
    assert fire(tmp_path, RETYPED.replace("Ada", opening, 1), rules=("turn",)) == (None, 124)


@pytest.mark.parametrize("his", ["Do it", "Go ahead", "Thanks", "Not now", "Louder", "Ja", "Nein, warte", "Nochmal"])
def test_a_short_answer_over_the_lines_opening_is_kept(tmp_path, his):
    rec, _ = fire(tmp_path, RETYPED.replace("Ada", his, 1), rules=("turn",))
    assert rec["text"] == his


def test_a_line_long_over_eats_nothing(tmp_path):
    again = "The side bar needs a print only layout module. It would need porting, which I can do on a copy."
    rec, _ = fire(tmp_path, again, end=60, span=8)
    assert rec["text"] == again and "echo_words" not in rec


def test_a_turn_over_the_line_that_cannot_be_split_is_given_whole_and_marked(tmp_path):
    said = "Good, but the lamp in the hall still flickers and nobody has looked at it."
    rec, _ = fire(tmp_path, said, end=9, span=5, rules=("turn",))
    assert rec["text"] == said and rec["near_mouth"] is True and "echo_words" not in rec


def test_a_turn_with_none_of_its_words_is_untouched(tmp_path):
    rec, _ = fire(tmp_path, "What is on the shelf today?", end=20, span=2)
    assert rec["text"] == "What is on the shelf today?" and not {"heard_text", "near_mouth"} & set(rec)
