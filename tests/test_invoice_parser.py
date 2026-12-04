import os
import tempfile
import unittest
from unittest import mock

from agente_arca.models.invoice import ReceiptType, SiRADIGCategory
from agente_arca.parser.invoice_parser import (
    OCR_AVAILABLE,
    _rasterize_pdf_pages,
    detect_suggested_category,
    extract_text_via_ocr_fallback,
    ocr_languages,
    parse_amount,
    parse_invoice_text,
    process_pdf_invoice,
)


class TestInvoiceParser(unittest.TestCase):
    def test_parse_afip_factura_b_text(self):
        sample_text = """
        ORIGINAL
        COLEGIO SAN MARTIN DE TOURS
        Razón Social: ASOCIACION EDUCATIVA ARGENTINA
        CUIT: 30-71123456-6
        FACTURA B
        Punto de Venta: 0004 Comp. Nro: 00012890
        Fecha de Emisión: 15/03/2026
        Concepto: Cuota escolar Marzo 2026 y Materiales
        CUIT del Comprador: 20-12345678-9
        TOTAL: $ 145.250,50
        CAE: 74123456789012
        Fecha de Vto. de CAE: 25/03/2026
        """
        inv = parse_invoice_text(sample_text)
        self.assertEqual(inv.vendor_cuit, "30711234566")
        self.assertEqual(inv.receipt_type, ReceiptType.FACTURA_B)
        self.assertEqual(inv.point_of_sale, 4)
        self.assertEqual(inv.receipt_number, 12890)
        self.assertEqual(inv.issue_date, "2026-03-15")
        self.assertEqual(inv.total_amount, 145250.50)
        self.assertEqual(inv.cae, "74123456789012")
        self.assertEqual(inv.cae_due_date, "2026-03-25")
        self.assertEqual(inv.suggested_category, SiRADIGCategory.GASTOS_EDUCACION)
        self.assertEqual(inv.customer_cuit, "20123456789")
        self.assertEqual(inv.beneficiary_cuil, "")

    def test_total_is_not_taken_from_subtotal(self):
        inv = parse_invoice_text("CUIT: 30-71123456-6\nSubtotal: $ 41.322,31\nImporte Total: $ 50.000,00\n")
        self.assertEqual(inv.total_amount, 50000.00)

    def test_amount_notations(self):
        cases = {"1.500": 1500.0, "1.500,50": 1500.5, "1,500.50": 1500.5, "1500,5": 1500.5, "12.5": 12.5, "250": 250.0}
        for text, expected in cases.items():
            self.assertEqual(parse_amount(text), expected, text)

    def test_credit_note_is_not_read_as_invoice(self):
        inv = parse_invoice_text("NOTA DE CREDITO B\nCUIT: 30-71123456-6\nFactura B asociada 0004-00012890")
        self.assertEqual(inv.receipt_type, ReceiptType.NOTA_DE_CREDITO_B)

    def test_existing_json_is_kept_unless_forced(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = os.path.join(tmp_dir, "factura.pdf")
            json_path = os.path.join(tmp_dir, "factura.json")
            open(pdf_path, "wb").close()
            with open(json_path, "w", encoding="utf-8") as f:
                f.write('{"vendor_cuit": "30711234566", "total_amount": 10, "suggested_category": "DONACIONES"}')

            kept = process_pdf_invoice(pdf_path)
            self.assertEqual(kept.invoice.suggested_category, SiRADIGCategory.DONACIONES)

            process_pdf_invoice(pdf_path, overwrite=True)
            with open(json_path, encoding="utf-8") as f:
                self.assertNotIn("DONACIONES", f.read())

    def test_category_detection_keywords(self):
        self.assertEqual(
            detect_suggested_category("Honorarios Medico Consulta Odontologia"), SiRADIGCategory.MEDICO_PARAMEDICO
        )
        self.assertEqual(
            detect_suggested_category("Pago Plan Mensual OSDE Medicina Prepaga"), SiRADIGCategory.CUOTA_MEDICO_ASSIST
        )
        self.assertEqual(
            detect_suggested_category("Alquiler departamento habitacion contrato"), SiRADIGCategory.ALQUILER_HABITACION
        )
        self.assertEqual(
            detect_suggested_category("Personal Casas Particulares VEP Afip"), SiRADIGCategory.CASAS_PARTICULARES
        )

    def test_category_detection_unknown_fallback(self):
        # Unrecognized text must map to UNKNOWN, NOT silently default to education.
        self.assertEqual(detect_suggested_category("Compra de articulos de ferreteria"), SiRADIGCategory.UNKNOWN)
        self.assertEqual(detect_suggested_category(""), SiRADIGCategory.UNKNOWN)
        self.assertEqual(detect_suggested_category("1234567890 sin contenido util"), SiRADIGCategory.UNKNOWN)

    def test_category_detection_uses_the_strongest_match(self):
        self.assertEqual(
            detect_suggested_category("Colegio Medico - consulta clinica"), SiRADIGCategory.MEDICO_PARAMEDICO
        )
        self.assertEqual(detect_suggested_category("Honorarios profesionales abogado"), SiRADIGCategory.UNKNOWN)


class TestOcrFallback(unittest.TestCase):
    """OCR fallback must rasterize PDFs to images before calling Tesseract."""

    def _make_pdf_with_text(self, path: str) -> None:
        import pymupdf

        doc = pymupdf.open()
        page = doc.new_page()
        page.insert_text((72, 72), "FACTURA B", fontsize=20)
        page.insert_text((72, 120), "CUIT: 30-71123456-6", fontsize=12)
        doc.save(path)
        doc.close()

    @unittest.skipUnless(OCR_AVAILABLE, "pytesseract/Pillow not installed")
    def test_pdf_is_rasterized_before_ocr(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = os.path.join(tmp_dir, "scan.pdf")
            self._make_pdf_with_text(pdf_path)

            # Tesseract receives PIL images, never the raw PDF path.
            received = []

            def fake_image_to_string(img, **kwargs):
                received.append(img)
                return "FACTURA B"

            module = "agente_arca.parser.invoice_parser"
            with (
                mock.patch(f"{module}.ocr_languages", return_value="spa+eng"),
                mock.patch(f"{module}.pytesseract.image_to_string", side_effect=fake_image_to_string),
            ):
                out = extract_text_via_ocr_fallback(pdf_path)

            self.assertEqual(out, "FACTURA B")
            self.assertEqual(len(received), 1)
            self.assertTrue(hasattr(received[0], "load"), "expected a PIL image, got non-image input")

    @unittest.skipUnless(OCR_AVAILABLE, "pytesseract/Pillow not installed")
    def test_rasterize_pdf_pages_returns_images(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = os.path.join(tmp_dir, "pages.pdf")
            import pymupdf

            doc = pymupdf.open()
            doc.new_page()
            doc.new_page()
            doc.save(pdf_path)
            doc.close()

            images = _rasterize_pdf_pages(pdf_path)
            self.assertEqual(len(images), 2)
            self.assertEqual(images[0].mode, "RGB")

    @unittest.skipUnless(OCR_AVAILABLE, "pytesseract/Pillow not installed")
    def test_unsupported_file_type_returns_empty(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            doc_path = os.path.join(tmp_dir, "not_an_image.doc")
            with open(doc_path, "w", encoding="utf-8") as f:
                f.write("plain text")
            out = extract_text_via_ocr_fallback(doc_path)
            self.assertEqual(out, "")


INVOICE_LINES = [
    "FACTURA B",
    "Razon Social: CENTRO MEDICO INTEGRAL SRL",
    "CUIT: 30-20079890-9",
    "Punto de Venta: 00002 Comp. Nro: 00045120",
    "Fecha de Emision: 15/03/2026",
    "CUIT: 20-78000918-8",
    "Detalle: Consulta kinesiologia",
    "Subtotal: $ 41.322,31",
    "Importe Total: $ 50.000,00",
    "CAE N: 74987654321098",
    "Fecha de Vto. de CAE: 25/03/2026",
]


def write_invoice_pdf(path: str, scanned: bool = False) -> None:
    """Writes a sample invoice as a text PDF, or as a PDF holding only its image."""
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    for row, line in enumerate(INVOICE_LINES):
        page.insert_text((72, 90 + row * 32), line, fontsize=16)
    if scanned:
        pix = page.get_pixmap(dpi=200)
        doc.close()
        doc = pymupdf.open()
        page = doc.new_page()
        page.insert_image(page.rect, pixmap=pix)
    doc.save(path)
    doc.close()


@unittest.skipUnless(OCR_AVAILABLE, "pytesseract/Pillow not installed")
class TestRealInvoiceFiles(unittest.TestCase):
    def _assert_invoice(self, invoice):
        self.assertEqual(invoice.vendor_cuit, "30200798909")
        self.assertEqual(invoice.customer_cuit, "20780009188")
        self.assertEqual((invoice.point_of_sale, invoice.receipt_number), (2, 45120))
        self.assertEqual(invoice.issue_date, "2026-03-15")
        self.assertEqual(invoice.total_amount, 50000.00)
        self.assertEqual(invoice.cae, "74987654321098")
        self.assertEqual(invoice.suggested_category, SiRADIGCategory.MEDICO_PARAMEDICO)

    def test_text_pdf(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = os.path.join(tmp_dir, "factura.pdf")
            write_invoice_pdf(pdf_path)
            res = process_pdf_invoice(pdf_path)
            self.assertEqual(res.invoice.extraction_method, "pypdf")
            self._assert_invoice(res.invoice)
            self.assertTrue(os.path.exists(os.path.join(tmp_dir, "factura.json")))

    @unittest.skipUnless(ocr_languages(), "Tesseract is not installed")
    def test_scanned_pdf_goes_through_ocr(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = os.path.join(tmp_dir, "escaneada.pdf")
            write_invoice_pdf(pdf_path, scanned=True)
            res = process_pdf_invoice(pdf_path, write_json=False)
            self.assertEqual(res.invoice.extraction_method, "ocr")
            self._assert_invoice(res.invoice)


SCHOOL_RECEIPT = """86062672338499C.A.E. N° 15/02/2026Fecha Vto. CAE:
Sr.(s):
20-78000918-8
Juan Perez
05/02/2026Fecha:
12:10Hora:
Se imputó el pago con fecha: 26/01/2026 A cuenta $100,00
Descripción
PEREZ, MATEO JOSÉ - Cuota EP 1 - febrero/2026
Importe
498.389,00
01/02/2026 28/02/2026Período Facturado
498.389,00Total:
28/02/2026Fecha de Vencimiento de Pago:
Original
CUIT/CUIL:
Comprobante Autorizado
CUIT 30-11736854-4
Recibo
Colegio Ejemplo
C
0006-00054995COD.15
"""


class TestValueBeforeLabelLayout(unittest.TestCase):
    def test_fields(self):
        invoice = parse_invoice_text(SCHOOL_RECEIPT)
        self.assertEqual(invoice.vendor_cuit, "30117368544")
        self.assertEqual(invoice.customer_cuit, "20780009188")
        self.assertEqual((invoice.point_of_sale, invoice.receipt_number), (6, 54995))
        self.assertEqual(invoice.issue_date, "2026-02-05")
        self.assertEqual(invoice.total_amount, 498389.0)
        self.assertEqual(invoice.receipt_type.value, "RECIBO_C")
        self.assertEqual(invoice.cae, "86062672338499")
        self.assertEqual(invoice.suggested_category.value, "GASTOS_EDUCACION")

    def test_beneficiary_is_found_by_name(self):
        from agente_arca.models.f572 import DependentModel
        from agente_arca.parser.invoice_parser import detect_beneficiary

        mateo = DependentModel(cuit="20517462706", first_name="MATEO JOSE", last_name="PEREZ", relationship="Hijo/a")
        lucia = DependentModel(cuit="27042489943", first_name="LUCIA", last_name="PEREZ", relationship="Hijo/a")
        self.assertEqual(detect_beneficiary(SCHOOL_RECEIPT, [mateo, lucia]), "20517462706")
        self.assertEqual(detect_beneficiary(SCHOOL_RECEIPT, [lucia]), "")
        both = SCHOOL_RECEIPT + "PEREZ, LUCIA - Cuota"
        self.assertEqual(detect_beneficiary(both, [mateo, lucia]), "")


if __name__ == "__main__":
    unittest.main()
