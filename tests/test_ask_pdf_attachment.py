"""A PDF attached to /ask reaches the model as text (audit run 15).

On 2026-11-30 three answers to a member's attached thesis failed with
Gemini's 400 "The mime type: application/pdf is not supported for code
execution": the PDF went in as a file part while code execution was a
declared tool.
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import fitz  # noqa: E402

from discord_bot import bot  # noqa: E402


def _pdf(text: str | None) -> bytes:
    doc = fitz.open()
    page = doc.new_page()
    if text:
        page.insert_text((72, 72), text)
    else:
        page.draw_rect(fitz.Rect(50, 50, 200, 200), color=(0, 0, 0), fill=(0, 0, 0))
    data = doc.tobytes()
    doc.close()
    return data


def test_a_pdf_becomes_its_text():
    parts = bot._attachment_parts(_pdf("Thesis: the turnaround case"), "application/pdf")
    assert len(parts) == 1 and parts[0].inline_data is None
    assert "Thesis: the turnaround case" in parts[0].text
    assert parts[0].text.startswith("[ATTACHED PDF, 1 pages")


def test_a_pdf_with_no_text_becomes_page_images():
    parts = bot._attachment_parts(_pdf(None), "application/pdf")
    assert len(parts) == 1 and parts[0].inline_data.mime_type == "image/png"


def test_an_image_is_passed_as_itself_and_a_broken_pdf_is_dropped():
    (img,) = bot._attachment_parts(b"\x89PNG fake", "image/png")
    assert img.inline_data.mime_type == "image/png"
    assert bot._attachment_parts(b"not a pdf", "application/pdf") == []
