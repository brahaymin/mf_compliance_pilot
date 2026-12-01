# Scripts

## Landing environment

`check_landing.py` / `check_landing.mjs` launch Chrome at
`/usr/bin/google-chrome-stable` (overridable with `LANDING_CHROME`).
That is the binary used by the graded #34 and #32 landing runs
(`LANDING_CHROME` unset). Path resolves to `/opt/google/chrome/google-chrome`.
Version recorded when this note was added: Google Chrome 156.0.8078.47.

Install the pinned driver with `npm ci` in this directory. `node_modules/`
stays gitignored and must not be committed.
