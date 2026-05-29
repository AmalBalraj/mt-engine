.PHONY: install dev test lint run docker-up docker-down docker-build redis-cli clean

install:
	pip install -e .

dev:
	pip install -e ".[dev]"

test:
	python3 -m pytest tests/ -v

lint:
	ruff check src/ tests/

lint-fix:
	ruff check --fix src/ tests/

run:
	python3 -m src

docker-up:
	docker compose -f docker-compose.dev.yml up -d

docker-down:
	docker compose -f docker-compose.dev.yml down

docker-build:
	docker compose -f docker-compose.dev.yml build

redis-cli:
	docker exec -it mt-scraper-redis-1 redis-cli

clean:
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null; \
	find . -name "*.pyc" -delete; \
	find . -name ".coverage" -delete; \
	rm -rf .ruff_cache .pytest_cache dist build
