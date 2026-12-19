.PHONY: install check lint format typecheck test docker-build docker-check

install:        ## install dependencies
	uv sync

check: lint typecheck test  ## everything CI runs

lint:
	uv run ruff check
	uv run ruff format --check
	uv run lint-imports

format:
	uv run ruff check --fix
	uv run ruff format

typecheck:
	uv run mypy

test:
	uv run pytest

docker-build:
	docker compose build

docker-check: docker-build  ## validate config and init the database inside the container
	docker compose run --rm desk desk check
	docker compose run --rm desk desk init-db
