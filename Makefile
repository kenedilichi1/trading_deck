.PHONY: install check lint format typecheck test docker-build docker-check dashboard-install dashboard-build dashboard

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

dashboard-install:  ## install the dashboard dependencies
	pnpm --dir dashboard install --frozen-lockfile

dashboard-build: dashboard-install  ## build the dashboard into dashboard/dist
	pnpm --dir dashboard build

dashboard: dashboard-build  ## build, then serve the dashboard on http://127.0.0.1:8765
	uv run desk dashboard
