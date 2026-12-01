.PHONY: install dev run test lint fmt docker-build docker-up tunnel

install:
	pip install -e ".[dev]"

dev:
	uvicorn app.main:app --reload --port 8000 --no-access-log

run:
	uvicorn app.main:app --host 0.0.0.0 --port 8000 --no-access-log

test:
	pytest

lint:
	ruff check app tests

fmt:
	ruff format app tests
	ruff check --fix app tests

docker-build:
	docker compose build

docker-up:
	docker compose up

tunnel:
	python scripts/dev_tunnel.py --port 8000
