import io
import unittest

import pypdf

from app.pdf_extractor import PDFValidationError, validate_pdf_bytes


def make_pdf(pages: int = 1, password: str | None = None) -> bytes:
    writer = pypdf.PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(100, 100)
    if password:
        writer.encrypt(password)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


class TestPDFValidation(unittest.TestCase):
    def test_accepts_valid_pdf(self):
        validate_pdf_bytes(make_pdf(), "application/pdf")

    def test_accepts_missing_or_generic_mime(self):
        data = make_pdf()
        validate_pdf_bytes(data, None)
        validate_pdf_bytes(data, "application/octet-stream")
        validate_pdf_bytes(data, "application/pdf; charset=binary")

    def test_rejects_non_pdf_mime(self):
        with self.assertRaises(PDFValidationError) as ctx:
            validate_pdf_bytes(make_pdf(), "text/plain")
        self.assertEqual(ctx.exception.status_code, 415)

    def test_rejects_bad_magic(self):
        with self.assertRaisesRegex(PDFValidationError, "Invalid PDF"):
            validate_pdf_bytes(b"not a pdf at all", "application/pdf")

    def test_rejects_encrypted_pdf(self):
        with self.assertRaisesRegex(PDFValidationError, "Password-protected"):
            validate_pdf_bytes(make_pdf(password="secret"), "application/pdf")

    def test_rejects_pdf_without_pages(self):
        with self.assertRaisesRegex(PDFValidationError, "no pages"):
            validate_pdf_bytes(make_pdf(pages=0), "application/pdf")

    def test_rejects_corrupted_pdf(self):
        with self.assertRaisesRegex(PDFValidationError, "corrupted"):
            validate_pdf_bytes(b"%PDF-1.7\nnot really a pdf", "application/pdf")


if __name__ == "__main__":
    unittest.main()
