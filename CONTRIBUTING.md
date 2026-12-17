# Contributing

Keep the dependency-free lab runnable on Python 3.12 and 3.13. Put optional service imports behind the appropriate entry point. Start a branch and describe the user-visible failure or new behavior. Add a regression test before changing state transitions.

Run the following from the project root in a virtual environment.

```sh
python -m unittest discover -v
python integration.py
python -m pip install -r requirements.txt httpx playwright
python -m unittest deploy.test_api -v
python -m playwright install chromium
python browser_check.py
```

Include the environment, commands and results in your pull request. If the schema changes, add a numbered migration, test upgrade from existing data and describe recovery. Update the API guide and dashboard together. Never include credentials, private logs or real order data. Avoid performance claims without a reproducible benchmark.

The disposable Compose job uses a fresh database and interrupts Redis during testing. Never point its scripts at an existing installation.
