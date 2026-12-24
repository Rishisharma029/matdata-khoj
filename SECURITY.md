# Security & Privacy Policy

## Privacy-First Design

**Matdata Khoj (मतदाता खोज)** is built to keep electoral roll data **100% local and offline**:

- **Zero External Uploads:** Uploaded PDFs, OCR text, voter searches, and Excel/CSV exports stay strictly inside `data/` on your own machine (`127.0.0.1`). No data is transmitted to any cloud API or third-party server.
- **No Trackers or Telemetry:** The application contains no analytics, external error reporting, or tracking pixels.
- **Strict Git Hygiene:** `.gitignore` blocks `data/`, `*.db`, `*.db-wal`, `*.db-shm`, uploaded PDFs, cached card renders, and exports from ever being committed.
- **Upload Safety:** The server validates file extensions (`.pdf`), magic PDF headers (`%PDF-`), maximum file sizes, and stores files under randomized UUID filenames to prevent path traversal attacks.
- **Localhost Binding:** By default `run.py` binds to `127.0.0.1` (loopback only) so other devices on your network cannot access your indexed rolls unless you explicitly override `HOST`.

## Supported Versions

| Version | Supported |
| ------- | --------- |
| `1.x`   | :white_check_mark: Yes |

## Reporting a Vulnerability

If you discover a security vulnerability, data-exposure risk, or accidental PII leak in this repository, **please do NOT open a public GitHub issue**.

Instead, please email **i.rishisharma2007@gmail.com** with:

1. A clear description of the issue and steps to reproduce it
2. The affected file(s) or endpoint(s)
3. Any suggested fix or mitigation (optional)

You can expect an acknowledgment within **72 hours**, followed by a status update and fix timeline once verified.

## Safe Usage Checklist

- Never commit `data/electoral_roll.db`, `data/uploads/`, or real citizen screenshots to any public repository.
- Use the synthetic fixture generator (`python tests/generate_sample_pdfs.py`) when filing bug reports or creating documentation screenshots.
- Always treat visual watermark flags (`bw_diagonal_watermark`, `red_stamp`) as verification aids and confirm final status using **Zoom Card** / **View Page** against the official PDF.
