# Contributor checks

Install dependencies from the generated, hash-pinned runtime, test, and development lockfiles.

```sh
python -m pip install -r requirements.txt -r requirements-test.txt -r requirements-dev.txt
ruff check app scripts tests
mypy
coverage run -m unittest discover -s tests -v
coverage report
python -m scripts.benchmark_table --check
```

Install the local pre-commit hooks with `pre-commit install` from a Git checkout. Run `python scripts/verify_release.py` for the isolated Docker build, restart, and recovery check.

The GitHub Actions workflow uses Ubuntu x86-64 and runs the benchmark and Docker image scan on tags. It also scans Git history. Turn on workflow status in a published repository by adding a badge for that repository’s `actions/workflows/ci.yml/badge.svg` URL after the first run. This project folder currently has no GitHub repository attached.

## Refresh dependencies

Edit the corresponding `.in` files, then regenerate the lockfiles with pip-tools in dependency order.

```sh
pip-compile --generate-hashes --strip-extras requirements.in
pip-compile --generate-hashes --strip-extras requirements-test.in
pip-compile --generate-hashes --strip-extras requirements-dev.in
pip-compile --generate-hashes --strip-extras requirements-benchmark.in
```

To update the checked-in synthetic report, run `python -m app evaluate --output docs/benchmark-report.json` and then `python -m scripts.benchmark_table`. CI compares the README against both the checked-in result and a fresh tagged run.
