# Settings come from the environment, optionally loaded from .env.
-include .env
export

AGENTPAGES_API_HOST ?= 127.0.0.1
AGENTPAGES_API_PORT ?= 8000
AGENTPAGES_SITES_HOST ?= 127.0.0.1
AGENTPAGES_SITES_PORT ?= 8001

.PHONY: api sites test

api:
	uv run uvicorn --factory app.api.main:create_app --host $(AGENTPAGES_API_HOST) --port $(AGENTPAGES_API_PORT)

sites:
	uv run uvicorn --factory app.sites.main:create_app --host $(AGENTPAGES_SITES_HOST) --port $(AGENTPAGES_SITES_PORT)

test:
	uv run pytest -q
