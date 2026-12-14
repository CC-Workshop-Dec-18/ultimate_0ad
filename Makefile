# Arena developer entry points. Requires uv: https://docs.astral.sh/uv/
UV ?= uv

.PHONY: test dev schemas migrate

test:
	$(UV) sync --frozen
	$(UV) run pytest -q

dev:
	$(UV) sync --frozen
	$(UV) run python -m runner.dev

schemas:
	$(UV) sync --frozen
	$(UV) run arena schemas

migrate:
	$(UV) sync --frozen
	$(UV) run arena db migrate
