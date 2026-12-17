Sample receipts for the scanner tests. They're made up (no real shops or people) and photographed
by `make_receipts.py`: tilted, unevenly lit and blurred like a phone photo, one taken sideways,
plus an emailed-style PDF. The `.txt` files are what Tesseract read from each, used by
`tests/test_receipt.py` so the parser tests don't need Tesseract installed.

Regenerate with:  python3 tests/receipts/make_receipts.py tests/receipts
