"""Round-trip regressions for the local reducer and its shared harmony grid."""
import tempfile
import unittest
from pathlib import Path

from music21 import chord
from music21 import clef
from music21 import meter
from music21 import note
from music21 import stream
from music21 import tie

from src.piano_learning.commands import generate_analysis_of_musicxml as analysis
from src.piano_learning.commands import generate_simplified_musicxml_using_music21 as local
from src.piano_learning.utils import score_utils
from tests import fixtures


def _score(*bars):
    """Pair each bass bar with a held treble note of the same length."""
    score = stream.Score()
    rh, lh = stream.Part(), stream.Part()
    for number, (signature, events) in enumerate(bars, 1):
        upper, lower = stream.Measure(number=number), stream.Measure(number=number)
        if number == 1:
            upper.clef = clef.TrebleClef()
            lower.clef = clef.BassClef()
        if signature:
            for bar in (upper, lower):
                bar.timeSignature = meter.TimeSignature(signature)
        for event in events:
            lower.append(event)
        upper.append(note.Note("C5", quarterLength=lower.highestTime))
        rh.append(upper)
        lh.append(lower)
    score.insert(0, rh)
    score.insert(0, lh)
    return score


def _eighths(names):
    return [note.Note(name, quarterLength=0.5) for name in names]


class LeftHandTimingTests(unittest.TestCase):
    def export(self, score):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "timing.musicxml"
            score.write("musicxml", fp=str(path))
            source = score_utils.load_score(str(path))
            result = local.generate_simplified_musicxml_using_music21(str(path), tmp)
            output = score_utils.load_score(result)
        self.assertEqual(
            score_utils.sounding_events(source.parts[0]),
            score_utils.sounding_events(output.parts[0]),
        )
        return output.parts[1]

    def test_inherited_compound_meter_then_simple_meter(self):
        score = _score(
            ("6/8", _eighths(["C3"] * 6)),
            (None, _eighths(["C3"] * 6)),
            ("3/4", _eighths(["C3"] * 6)),
        )
        bass = self.export(score)
        for number, pulse in [(1, 1.5), (2, 1.5), (3, 1)]:
            bar = bass.measure(number)
            self.assertEqual(bar.highestTime, 3)
            self.assertEqual(
                [(n.offset, n.quarterLength) for n in bar.notes],
                [(i * pulse, pulse) for i in range(int(3 / pulse))],
            )

    def test_harmony_changes_on_the_same_inherited_beats(self):
        names = ["C3"] * 3 + ["F3"] * 3
        score = _score(("6/8", _eighths(names)), (None, _eighths(names)))
        harmonies = analysis.extract_harmonies(score)
        self.assertEqual(
            [(e.offset, e.qLen) for e in harmonies],
            [(0, 1.5), (1.5, 1.5), (3, 1.5), (4.5, 1.5)],
        )

    def test_pickup_and_whole_note_keep_their_sounding_lengths(self):
        score = fixtures.pickup_measure_score()
        bass = self.export(score)
        self.assertEqual([m.highestTime for m in bass.getElementsByClass(stream.Measure)], [1, 4])
        self.assertEqual(score_utils.sounding_events(bass), score_utils.sounding_events(score.parts[1]))

    def test_tied_bass_silent_beat_and_offbeat_chord(self):
        start, stop = note.Note("C3", quarterLength=4), note.Note("C3", quarterLength=1.5)
        start.tie, stop.tie = tie.Tie("start"), tie.Tie("stop")
        score = _score(
            ("4/4", [start]),
            (None, [stop, note.Rest(quarterLength=1), chord.Chord(["E3", "G3"], quarterLength=1.5)]),
        )
        bass = self.export(score)
        self.assertEqual(score_utils.sounding_events(bass), score_utils.sounding_events(score.parts[1]))
        self.assertEqual(
            [(r.offset, r.quarterLength) for r in bass.measure(2).notesAndRests if r.isRest],
            [(1.5, 1)],
        )

    def test_dense_offbeat_run_does_not_cover_rests(self):
        score = _score(("2/4", [
            note.Rest(quarterLength=0.5), note.Note("C3", quarterLength=0.25),
            note.Note("G3", quarterLength=0.25), note.Rest(quarterLength=1),
        ]))
        bass = self.export(score)
        self.assertEqual([(n.offset, n.quarterLength) for n in bass.measure(1).notes], [(0.5, 0.5)])
        self.assertEqual(bass.measure(1).highestTime, 2)

    def test_pickup_starts_partway_through_compound_beat(self):
        score = _score(
            ("6/8", _eighths(["D3", "F3", "F3", "F3"])),
            (None, [note.Note("C3", quarterLength=3)]),
        )
        for part in score.parts:
            part.measure(1).paddingLeft = 1
        bass = self.export(score)
        self.assertEqual([(n.offset, n.quarterLength) for n in bass.measure(1).notes], [(0, 0.5), (0.5, 1.5)])
        self.assertEqual(bass.measure(2).offset, 2)
        self.assertEqual(
            [(e.offset, e.qLen) for e in analysis.extract_harmonies(score)],
            [(0, 0.5), (0.5, 1.5), (2, 3)],
        )

    def test_overlapping_attacks_do_not_retrigger_the_held_bass(self):
        score = _score(("4/4", [note.Note("C3", quarterLength=4)]))
        lower = score.parts[1].measure(1)
        lower.insert(1, note.Note("E3", quarterLength=1))
        lower.makeVoices(inPlace=True)
        bass = self.export(score)
        self.assertEqual(score_utils.sounding_events(bass), [(1, 0, 4, 48), (1, 1, 1, 52)])

    def test_tied_wide_chord_is_compact_without_shortening_the_tie(self):
        first, second = (chord.Chord(["C2", "G2", "E3"], quarterLength=4) for _ in range(2))
        first.tie, second.tie = tie.Tie("start"), tie.Tie("stop")
        bass = self.export(_score(("4/4", [first]), (None, [second])))
        self.assertEqual(score_utils.sounding_events(bass), [(1, 0, 8, p) for p in (36, 40, 43)])

    def test_harmony_does_not_merge_across_a_silent_beat(self):
        score = _score(("3/4", [note.Note("C3"), note.Rest(), note.Note("C3")]))
        upper = score.parts[0].measure(1)
        upper.remove(upper.notes[0])
        upper.append([note.Note("C5"), note.Rest(), note.Note("C5")])
        self.assertEqual([(e.offset, e.qLen) for e in analysis.extract_harmonies(score)], [(0, 1), (2, 1)])

    def test_repeated_bar_labels_keep_their_own_events(self):
        score = _score(
            ("4/4", [note.Note("C3", quarterLength=4)]),
            (None, [note.Note("F3", quarterLength=4)]),
        )
        for part in score.parts:
            part.measure(2).number = 1
        bass = local.reduce_left_hand_in_score_to_chords(score).parts[1]
        self.assertEqual([n.nameWithOctave for n in bass.flatten().notes], ["C3", "F3"])
