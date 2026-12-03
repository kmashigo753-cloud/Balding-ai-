# Conventions

## Guards (added after a mistake repeated)
- Every link added to the site must point to a page that exists in the build.
- Report a test, build or fix as passing only after running it in the same task; quote the command and its result, and write "Not verified:" otherwise.
- Before finishing, stop the servers and background commands you started; long-lived work goes in a job or the preview.

## Writes need a CSRF token
- `app.py` refuses every POST/PUT/PATCH/DELETE whose `X-CSRF-Token` header or `csrf_token` form field does not match `session["_csrf"]`, and any request whose `Origin`/`Referer` host is not ours.
- New HTML forms need `<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">`; JS writes send `X-CSRF-Token` from the `csrf-token` meta tag in `templates/base.html`.
- Scripts that talk to the app (e.g. `checks/e2e_check.py`) must fetch a page first and send the header.

## Database
- `db.create_all()` never alters an existing table: a new column goes into `_add_missing_columns()` in app.py, which ALTERs it once at boot.
- Scan outcomes (`tp` / `sl` / `cancelled`) in `Scan.outcome` are the only evidence of scanner accuracy; stats treat TP as the plan's RR and SL as -1R.

## Reading screenshots
- `image_reader.read_document()` is the entry point: it returns candles, header symbol/timeframe and `scale_source` (`ocr` or `estimated`). `read_chart()` stays as the OHLC-only wrapper used by the analysis tests.

## Untrusted input
- Validate enum-like form values against the config lists (`MARKETS`, `TIMEFRAMES`, journal results) before use; never echo a client string into HTML or JS.
- `Image.MAX_IMAGE_PIXELS` is capped at 40 MP in app.py so a crafted PNG cannot decode into gigabytes.
- Before calling UI work done, render it in the browser at 390px and 1280px and check overflow, clipped text, overlap and contrast.
