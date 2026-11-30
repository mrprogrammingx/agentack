# Settings come from the environment, optionally loaded from .env.
-include .env
export

AGENTACK_API_HOST ?= $(or $(AGENTPAGES_API_HOST),127.0.0.1)
AGENTACK_API_PORT ?= $(or $(AGENTPAGES_API_PORT),8000)
AGENTACK_SITES_HOST ?= $(or $(AGENTPAGES_SITES_HOST),127.0.0.1)
AGENTACK_SITES_PORT ?= $(or $(AGENTPAGES_SITES_PORT),8001)

.PHONY: api sites test smoke

api:
	uv run python -m app.api.serve --host $(AGENTACK_API_HOST) --port $(AGENTACK_API_PORT)

sites:
	uv run uvicorn --factory app.sites.main:create_app --host $(AGENTACK_SITES_HOST) --port $(AGENTACK_SITES_PORT)

test:
	uv run pytest -q

# Read-only check of a running AgenTack at the URLs in .env (deploy/smoke.sh).
smoke:
	bash deploy/smoke.sh
