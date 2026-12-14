# WS6 data targets. WS0 may fold `test` into the full suite.
PYTHON ?= python3
export PYTHONPATH := $(CURDIR)$(if $(PYTHONPATH),:$(PYTHONPATH),)

.PHONY: test migrate export vacuum

test:
	$(PYTHON) -m pytest tests -q

migrate:
	$(PYTHON) -m arena db migrate

export:
	$(PYTHON) -m arena export --duckdb

vacuum:
	sh db/vacuum.sh
