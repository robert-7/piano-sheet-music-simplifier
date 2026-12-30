import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.piano_learning.commands import convert_pdf_to_musicxml
from src.piano_learning.utils.audiveris import ConversionResult
from src.piano_learning.utils.source_validation import SourceValidationError
from tests import fixtures
from tests.source_fixtures import BASS
from tests.source_fixtures import METER
from tests.source_fixtures import score
from tests.source_fixtures import TREBLE


class ConvertPdfToMusicxmlTests(unittest.TestCase):
    """Command-level tests for the Audiveris-backed PDF -> MusicXML step.

    Audiveris itself (a Java process) is out of scope here; these tests only
    verify the command wrapper's contract with ``audiveris.convert_pdf_to_musicxml``.
    """

    @mock.patch.object(convert_pdf_to_musicxml.metadata_utils, "read_pdf_metadata", return_value=("Song", None))
    def test_returns_single_output_on_success(self, _metadata):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            outputs = [out_dir / "Song.xml"]
            outputs[0].write_text(fixtures.single_rest_xml(), encoding="utf-8")
            result = ConversionResult(outputs=outputs, log_path=out_dir / "audiveris.log", workspace=out_dir)

            with mock.patch.object(
                convert_pdf_to_musicxml.audiveris,
                "convert_pdf_to_musicxml",
                return_value=result,
            ) as mocked:
                returned = convert_pdf_to_musicxml.convert_pdf_to_musicxml(
                    pdf_path=Path("Song.pdf"),
                    out_dir=out_dir,
                    prefer_rasterize=False,
                    dpi=400,
                )

            self.assertEqual(returned, outputs[0])
            self.assertEqual((out_dir / "Song.xml.raw").read_bytes(), fixtures.single_rest_xml().encode())
            self.assertIn("Song", returned.read_text())
            self.assertNotEqual(returned.read_bytes(), (out_dir / "Song.xml.raw").read_bytes())
            mocked.assert_called_once_with(
                pdf_path=Path("Song.pdf"),
                out_dir=out_dir,
                prefer_rasterize=False,
                dpi=400,
            )

    def convert_export(self, out_dir, content, simplifier=None):
        export = out_dir / "Song.xml"
        export.write_text(content, encoding="utf-8")
        result = ConversionResult(outputs=[export], log_path=out_dir / "audiveris.log", workspace=out_dir)
        with (
            mock.patch.object(convert_pdf_to_musicxml.audiveris, "convert_pdf_to_musicxml", return_value=result),
            mock.patch.object(convert_pdf_to_musicxml.metadata_utils, "read_pdf_metadata", return_value=("Song", None)),
        ):
            return convert_pdf_to_musicxml.convert_pdf_to_musicxml(
                pdf_path=Path("Song.pdf"), out_dir=out_dir, prefer_rasterize=False, dpi=400, simplifier=simplifier
            )

    def test_standalone_conversion_warns_without_repair_suggestion(self):
        """Standalone conversion has no simplification run to resume, so it never suggests a repair."""
        blocked = score(f'<measure number="1">{METER}{TREBLE + TREBLE + BASS}</measure>')
        with tempfile.TemporaryDirectory() as tmp, self.assertLogs(level="WARNING") as logs:
            returned = self.convert_export(Path(tmp), blocked)
            self.assertEqual(returned, Path(tmp) / "Song.xml")
        message = "\n".join(logs.output)
        self.assertIn("overfull_measure", message)
        self.assertNotIn("repair_musicxml", message)

    def test_standalone_conversion_with_unreadable_export_raises_without_repair_suggestion(self):
        with tempfile.TemporaryDirectory() as tmp, self.assertLogs(level="WARNING") as logs:
            with self.assertRaises(SourceValidationError):
                self.convert_export(Path(tmp), "not musicxml")
        self.assertNotIn("repair_musicxml", "\n".join(logs.output))

    def test_raises_on_multiple_outputs(self):
        """A multi-page/multi-book Audiveris result must not silently use only the first page."""
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            outputs = [out_dir / "page-001.xml", out_dir / "page-002.xml"]
            result = ConversionResult(outputs=outputs, log_path=out_dir / "audiveris.log", workspace=out_dir)

            with mock.patch.object(
                convert_pdf_to_musicxml.audiveris,
                "convert_pdf_to_musicxml",
                return_value=result,
            ):
                with self.assertRaisesRegex(RuntimeError, "page-001.xml"):
                    convert_pdf_to_musicxml.convert_pdf_to_musicxml(
                        pdf_path=Path("Song.pdf"),
                        out_dir=out_dir,
                        prefer_rasterize=False,
                        dpi=400,
                    )

    def test_propagates_audiveris_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)

            with mock.patch.object(
                convert_pdf_to_musicxml.audiveris,
                "convert_pdf_to_musicxml",
                side_effect=RuntimeError("Audiveris failed (code 1)."),
            ):
                with self.assertRaisesRegex(RuntimeError, "Audiveris failed"):
                    convert_pdf_to_musicxml.convert_pdf_to_musicxml(
                        pdf_path=Path("Song.pdf"),
                        out_dir=out_dir,
                        prefer_rasterize=True,
                        dpi=400,
                    )


if __name__ == "__main__":
    unittest.main()
