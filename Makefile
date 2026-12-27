PYTHON ?= python3
DATABASE_URL ?= postgresql://postgres:postgres@127.0.0.1:5432/order_recon
ADMIN_DATABASE_URL ?= postgresql://postgres:postgres@127.0.0.1:5432/postgres

.PHONY: help install test-initial test-reference test-alternative seed-initial seed-reference \
        bench-reference bench-alternative verify-reference verify-alternative verify-initial \
        discrimination package-check manifest

help:
	@echo "Targets: install test-initial test-reference test-alternative seed-initial seed-reference"
	@echo "         bench-reference bench-alternative verify-reference verify-alternative verify-initial"
	@echo "         discrimination package-check manifest"
	@echo "PostgreSQL 16 is required. Use docker compose up -d db or scripts/setup_native.*"

install:
	$(PYTHON) -m pip install -r requirements.txt

test-initial:
	cd initial && DATABASE_URL=$(DATABASE_URL) $(PYTHON) -m pytest -q

test-reference:
	cd reference && DATABASE_URL=$(DATABASE_URL) $(PYTHON) -m pytest -q

test-alternative:
	cd alternative && DATABASE_URL=$(DATABASE_URL) $(PYTHON) -m pytest -q

seed-initial:
	DATABASE_URL=$(DATABASE_URL) $(PYTHON) initial/manage.py migrate --noinput
	DATABASE_URL=$(DATABASE_URL) $(PYTHON) initial/manage.py seed_data --seed 20260317

seed-reference:
	DATABASE_URL=$(DATABASE_URL) $(PYTHON) reference/manage.py migrate --noinput
	DATABASE_URL=$(DATABASE_URL) $(PYTHON) reference/manage.py seed_data --seed 20260317

bench-reference:
	$(PYTHON) tools/bench.py --project-dir reference --database-url $(DATABASE_URL) --label reference --output verifier/evidence/bench_reference.json

bench-alternative:
	$(PYTHON) tools/bench.py --project-dir alternative --database-url $(DATABASE_URL) --label alternative --output verifier/evidence/bench_alternative.json

verify-reference:
	$(PYTHON) verifier/run_verifier.py --solution-dir reference --database-admin-url $(ADMIN_DATABASE_URL) --output-json verifier/evidence/verify_reference.json --log-dir verifier/evidence/logs

verify-alternative:
	$(PYTHON) verifier/run_verifier.py --solution-dir alternative --database-admin-url $(ADMIN_DATABASE_URL) --output-json verifier/evidence/verify_alternative.json --log-dir verifier/evidence/logs

verify-initial:
	$(PYTHON) verifier/run_verifier.py --solution-dir initial --database-admin-url $(ADMIN_DATABASE_URL) --output-json verifier/evidence/verify_initial.json --log-dir verifier/evidence/logs

discrimination:
	$(PYTHON) verifier/check_discrimination.py --database-admin-url $(ADMIN_DATABASE_URL)

package-check:
	$(PYTHON) tools/check_package.py

manifest:
	$(PYTHON) tools/make_manifest.py