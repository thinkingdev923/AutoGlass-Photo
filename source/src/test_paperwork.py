import tempfile
import unittest
from pathlib import Path
from PIL import Image
from paperwork import (Line, ClaimForm, clean, combine, is_claim_form, labelled,
                       read_claim, read_packet, vin_check_digit_ok)

# Public example VIN with check digit X, not a customer vehicle.
VIN = "1M8GDM9AXKP042788"


def form_lines(claim="TEST123-4", insured="SAMPLE, JANE", plate="ABC123",
               vin=VIN, odometer="57891"):
    """A claim form page as OCR returns it: some values share the label's line."""
    return [
        Line("Glass Claim Information", .06, .177, .2, .01, .98),
        Line("Claim Number:", .654, .158, .1, .012, 1),
        Line(claim, .781, .160, .1, .012, 1),
        Line(f"Insured: {insured}", .118, .200, .2, .012, .99),
        Line("Plate:", .094, .311, .04, .012, .98),
        Line(plate, .145, .314, .06, .012, .95),
        Line("Year:", .372, .314, .03, .012, .99),
        Line(f"Odometer:{odometer}", .635, .329, .1, .012, .99),
        Line("VIN:", .104, .342, .03, .012, .95),
        Line(vin, .143, .342, .15, .012, .99),
        Line("Insured's Statement", .055, .745, .15, .012, .97),
        Line("Glass Claim Report and Payment Requisition", .229, .947, .3, .012, .97),
    ]


class FieldTests(unittest.TestCase):
    def test_reads_every_field(self):
        claim = read_claim([[Line("Sales Order", .1, .1, .2, .02, 1)], form_lines()])
        self.assertEqual((claim.claim, claim.last_name, claim.plate, claim.vin, claim.odometer),
                         ("TEST123-4", "Sample", "ABC123", VIN, "57891"))
        self.assertEqual(claim.pages, [2])
        self.assertEqual(claim.problems, [])

    def test_label_value_on_same_line_or_to_the_right(self):
        lines = form_lines()
        self.assertEqual(labelled(lines, "INSURED"), "SAMPLE, JANE")
        self.assertEqual(labelled(lines, "PLATE"), "ABC123")
        self.assertEqual(labelled(lines, "CLAIMNUMBER"), "TEST123-4")
        self.assertEqual(labelled(lines, "REGISTRATION"), "")

    def test_only_claim_forms_are_read(self):
        self.assertTrue(is_claim_form(form_lines()))
        self.assertFalse(is_claim_form([Line("Claim Number", .1, .1, .1, .01, 1),
                                        Line("Appendix A", .1, .2, .1, .01, 1)]))
        claim = read_claim([[Line("Packing Slip", .1, .1, .2, .02, 1)]])
        self.assertEqual(claim.problems, ["No ICBC claim form found in this PDF."])

    def test_cleaning(self):
        self.assertEqual(clean("vin", "1M8GDM9AXKP O42788"), VIN)
        self.assertEqual(clean("vin", "1M8GDM9AXKP04278"), "")
        self.assertEqual(clean("odometer", "57,891 km"), "57891")
        self.assertEqual(clean("odometer", "57891.7"), "57891.7")
        self.assertEqual(clean("odometer", "Colour: Red"), "")
        self.assertEqual(clean("insured", "SAMPLE ,JANE"), "SAMPLE, JANE")
        self.assertEqual(clean("insured", "Date of Loss:15Oct2026"), "")
        self.assertEqual(clean("plate", "abc 123"), "ABC123")
        self.assertEqual(clean("claim", "Year:"), "")

    def test_vin_check_digit(self):
        self.assertTrue(vin_check_digit_ok(VIN))
        self.assertTrue(vin_check_digit_ok("11111111111111111"))
        self.assertFalse(vin_check_digit_ok("1M8GDM9A1KP042788"))
        self.assertFalse(vin_check_digit_ok("1M8GDM9AXKP04278"))


class CombineTests(unittest.TestCase):
    def test_matching_pages_agree(self):
        claim = combine([ClaimForm(1, "TEST123-4", "SAMPLE, JANE", "ABC123", VIN, "57891"),
                         ClaimForm(9, "TEST123-4", "SAMPLE, JANE", "ABC123", VIN, "57891")])
        self.assertEqual(claim.pages, [1, 9])
        self.assertEqual(claim.problems, [])

    def test_disagreement_is_flagged_not_hidden(self):
        claim = combine([ClaimForm(1, "TEST123-4", "SAMPLE, JANE", "ABC123", VIN, "57891"),
                         ClaimForm(9, "TEST123-4", "SAMPLE, JANE", "A8C123", VIN, "57891")])
        self.assertEqual(claim.plate, "ABC123")
        self.assertEqual(claim.problems, ["Claim form pages disagree on the plate: "
                                          "ABC123 (page 1), A8C123 (page 9)."])

    def test_two_claim_numbers_flag_a_shared_pdf(self):
        claim = combine([ClaimForm(1, "TEST123-4"), ClaimForm(3, "TEST999-1")])
        self.assertIn("This PDF may hold more than one claim: TEST123-4 (page 1), "
                      "TEST999-1 (page 3).", claim.problems)

    def test_vin_with_valid_check_digit_wins(self):
        misread = "1M8GDM9AXKP042783"
        claim = combine([ClaimForm(1, vin=misread), ClaimForm(2, vin=VIN)])
        self.assertEqual(claim.vin, VIN)
        claim = combine([ClaimForm(1, vin=misread)])
        self.assertEqual(claim.vin, misread)
        self.assertIn(f"VIN {misread} fails its check digit. Compare it with the form.",
                      claim.problems)

    def test_missing_fields_and_business_names(self):
        claim = combine([ClaimForm(1, "TEST123-4", "SAMPLE LOGGING LTD")])
        self.assertEqual(claim.last_name, "Sample Logging Ltd")
        self.assertIn("Could not read the plate on the claim form.", claim.problems)
        self.assertIn("Insured name 'SAMPLE LOGGING LTD' has no comma. Check the last name.",
                      claim.problems)


class PacketTests(unittest.TestCase):
    def test_every_page_is_rendered_and_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"packet.pdf"
            first = Image.new("RGB", (850, 1100), "white")
            first.save(path, save_all=True, append_images=[Image.new("RGB", (1100, 850), "white")],
                       resolution=100)
            shapes, steps = [], []

            def ocr(frame):
                shapes.append(frame.shape)
                return [([[255, 330], [510, 330], [510, 363], [255, 363]], "Packing Slip", .99)], 0

            pages = read_packet(path, lambda *a: steps.append(a), ocr)
        # 8.5 x 11 inches at 150 dpi, portrait then landscape. PDFium may round up a pixel.
        for shape, expected in zip(shapes, [(1650, 1275), (1275, 1650)], strict=True):
            self.assertLessEqual(abs(shape[0]-expected[0]) + abs(shape[1]-expected[1]), 1)
        self.assertEqual(steps, [(1, 2, "packet.pdf page 1"), (2, 2, "packet.pdf page 2")])
        line = pages[0][0]
        self.assertEqual(line.text, "Packing Slip")
        self.assertEqual([round(v, 3) for v in (line.x, line.y, line.w, line.h)],
                         [.2, .2, .2, .02])


if __name__ == "__main__":
    unittest.main()
