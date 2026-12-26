PYTHON ?= .venv/bin/python

.PHONY: verify schemas
verify:
	$(PYTHON) scripts/verify.py

schemas:
	$(PYTHON) scripts/generate_schemas.py
