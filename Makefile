.PHONY: up up-onprem up-host-ollama down logs eval test lint

up:
	docker compose up -d --build

up-onprem:
	LLM_PROVIDER=local LOCAL_LLM_BASE_URL=http://ollama:11434/v1 docker compose --profile onprem up -d --build

up-host-ollama:
	LLM_PROVIDER=local LOCAL_LLM_BASE_URL=http://host.docker.internal:11434/v1 docker compose up -d --build

down:
	docker compose --profile onprem down

logs:
	docker compose logs -f api

eval:
	docker compose exec -T api uv run --no-sync python -m app.eval

test:
	docker compose exec -T api uv run --no-sync pytest -v

lint:
	uv run ruff check app tests
