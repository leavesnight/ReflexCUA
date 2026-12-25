import itertools
import os
import wave
from importlib.util import find_spec
from pathlib import Path
from unittest import TestCase, skipUnless
from unittest.mock import Mock

from benchmarks.echo import compare, distance
from realtime.echo import FRAME, Echo, FilteredRecognizer, measure


class Alignment(TestCase):
    def test_transcript_change(self):
        self.assertEqual(distance("等一下", "等下"), 1)
        self.assertEqual(distance("我来", "你来"), 1)
        self.assertEqual(distance("暂停", ""), 2)
        self.assertEqual(distance("先不要点", "先不要点"), 0)


@skipUnless(find_spec("pywebrtc_audio"), "requires --extra echo")
class Cancellation(TestCase):
    def test_untrusted_blocks(self):
        self.assertRaises(ValueError, Echo, -1)
        self.assertRaises(ValueError, Echo, 501)
        aec = Echo(10)
        self.assertRaises(ValueError, aec.process, bytes(20), bytes(20))
        self.assertRaises(ValueError, aec.process, bytes(FRAME * 2), b"")
        silence = bytes(2 * FRAME)
        self.assertEqual(aec.process(silence, silence), silence)
        self.assertEqual(aec.stats()["bypassed_samples"], FRAME)
        self.assertIsNone(aec.stats()["attenuation_db"])

    @skipUnless(os.getenv("REFLEX_ASR"), "local test recordings")
    def test_reference_coverage(self):
        folder = Path(os.environ["REFLEX_ASR"]) / "test_wavs"
        with wave.open(str(folder / "0.wav")) as ref:
            recognizer = FilteredRecognizer(Mock(), ref)
            ref.setpos(ref.getnframes() - 5)
            recognizer.read(bytes(10))
            self.assertEqual(recognizer.stats()["unprocessed_tail_samples"], 5)
            self.assertRaises(ValueError, recognizer.read, bytes(2))
            self.assertRaises(
                ValueError, FilteredRecognizer(Mock(), ref).read, bytes(2)
            )
        result = measure(folder / "0.wav", folder / "0.wav")
        self.assertGreater(result["attenuation_db"], 25)
        with wave.open(str(folder / "1.wav")) as ref:
            blocks = [ref.readframes(FRAME) for _ in range(8)]
        delayed = Echo(10)
        for prior, current in itertools.pairwise(blocks):
            delayed.process(prior, current)
        self.assertEqual(delayed.stats()["bypassed_samples"], FRAME * 4)

    @skipUnless(os.getenv("REFLEX_ASR") and find_spec("sherpa_onnx"), "local ASR")
    def test_unrelated_reference_keeps_speech(self):
        model = Path(os.environ["REFLEX_ASR"])
        folder = model / "test_wavs"
        result = compare(model, folder / "0.wav", folder / "1.wav")
        self.assertGreater(result["original_chars"], 0)
        self.assertTrue(result["text_match"])
        self.assertEqual(result["edit_distance"], 0)
        self.assertEqual(result["processed_samples"], result["bypassed_samples"])
