**What changes for the user:**

**How it was tested** (the fast suite, new tests, a run of the app or of a command line):

- [ ] The fast suite passes (`pytest -m "not slow" --skip-medium`) and `ruff check .` is clean.
- [ ] New displayed text is in `locales/ro.json` and `locales/en.json`, not in the code.
- [ ] No figure of an analysis changes, or the change is explained (and `simulation.MODEL_VERSION` is incremented if
      the simulated distributions change).
- [ ] No personal data in the code, the tests, the fixtures or the screenshots.
