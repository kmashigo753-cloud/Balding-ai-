# Decisions

## Design system: "Obsidian Desk"
- One stylesheet, `static/css/style.css`, holds every design token in `:root`: surfaces, `--text`, `--muted`, `--accent` (single gold `#e0a85c`), `--buy`/`--sell`, the 8px spacing scale (`--s1`–`--s6`), two radii (2px/4px), two shadows and the type scale. New screens use those variables; no one-off hex values or font sizes.
- Type: self-hosted **Instrument Serif** (headings, verdicts, prices) and **Instrument Sans** (body/UI) in `static/fonts/` with their OFL licences; labels and numerals use the system mono stack with `font-variant-numeric: tabular-nums`.
- Fonts are preloaded from `templates/base.html`; `html` has `scroll-padding-top: 88px` so in-page jumps clear the sticky masthead.
- Layout rhythm on marketing pages: hero split → hairline stat band → three numbered feature rows → gold-ruled quote band → closing CTA. App screens use `.panel`, `.workspace` (380px rail + reading pane) and the `.result-card` ticket (verdict, `.ladder` rungs, confidence meter, reasoning, outcome buttons).
- `.panel` typography rules must stay scoped to direct children (`.panel > p`): a descendant selector there once shrank the verdict and summary inside `.result-card`.
- Nav links are never hidden horizontally: under 720px `#nav` wraps instead of scrolling, so every route stays reachable.

## Two price-action models: SMC and ICT
- `analysis.analyze(candles, model)` takes `"smc"` or `"ict"`; `plan_smc()` / `plan_ict()` are the named entry points. Detectors (swings, BOS/CHoCH, order blocks, FVGs, liquidity, dealing range) are shared; only entry/stop/target assembly differs.
- SMC (default for `analyze()` itself): nearest OB/FVG/swing inside the pullback, structural target, 1R floor.
- ICT (`config.SCANNER_MODEL` default, per-scan toggle on the scanner): requires a displacement break, places the entry in the 62–79% OTE where a PD array overlaps the band, stops beyond the leg origin, targets the next draw on liquidity. Kill zones are only reported when the candles carry timestamps (image and Yahoo candles do not).
- Measured 2026-12-01 with `checks/winrate_check.py --compare` (108 market/timeframe cells, fill-aware): ICT 34.0% vs SMC 30.6%; ICT best-timeframe beats SMC best-timeframe on 15 of 18 markets. `SUGGESTED_TIMEFRAMES` in `config.py` is still the SMC measurement.
- `checks/backtest_sweep.py --model ict` runs the sweep for either model.
- `Scan.model` stores which model produced a plan; the column is added by `_add_missing_columns()`.

## PO3 / AMD read
- `po3.py` is a separate reading of the same candles; it never changes the SMC/ICT verdict. `read()` returns `{phase, sweep, displacement, setup, failedRule, confluences, session, rules, sizing}` and a rule failure names the rule plus the value it saw and needed — no setup is invented.
- Rules are named functions (`session_range`, `sweep`, `displacement`, `retracement_entry`, `invalidation`, `target`, `risk_size`), also exposed as camelCase aliases. Every threshold lives in `config.PO3_DEFAULTS` and is a field on the scanner form (`templates/dashboard.html`, `#po3Rules`).
- Defaults: **London** session, opening range 07:00–10:00 UTC (New York is 13:30–16:00 UTC); **50% retracement** entry (structure-break level is the other option); 3-bar sweep window; 1.0× ATR displacement floor; 2-pip minimum entry distance; 2-pip stop buffer; 2R target.
- Screenshots carry no clock, so PO3 needs either candle timestamps or the manual `po3_range_high` / `po3_range_low` form fields; without them `read()` returns phase `none` and a `session_range:` failedRule.
- Tests: `tests/test_po3.py` holds the four required fixtures (distribution, no displacement, no retracement yet, never swept) with exact entry/stop/target assertions and rule-unit maths.
