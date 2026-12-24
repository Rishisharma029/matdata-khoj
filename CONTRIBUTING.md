# Contributing to Matdata Khoj (मतदाता खोज)

Thank you for helping make Hindi & English electoral roll verification faster, smarter, and more accurate!

## Development Setup

```bash
git clone https://github.com/Rishisharma029/matdata-khoj.git
cd matdata-khoj
pip install -r requirements.txt
pytest -v
python run.py
```

## Privacy Rule for Contributors

**Never** upload real electoral roll PDFs, real voter names/EPICs, or `data/electoral_roll.db` in issues, screenshots, or PRs.
Always reproduce issues using our synthetic generator:

```bash
python tests/generate_sample_pdfs.py
```

## Running Tests

```bash
pytest -v
```

All PRs should pass existing tests covering Hindi transliteration, EPIC normalization, KrutiDev conversion, PDF card parsing, all 6 deletion signals, duplicate detection, bulk search, and Excel/CSV exports.
