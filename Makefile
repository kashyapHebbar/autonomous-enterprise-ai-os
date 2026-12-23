PYTHON ?= $(shell if [ -x .venv/bin/python ]; then echo .venv/bin/python; else echo python3.11; fi)

.PHONY: install install-connectors test test-connectors test-all lint format smoke demo k8s-validate cloud-validate production-validate release-package db-upgrade db-validate dev up down

install:
	$(PYTHON) -m pip install -e ".[dev]"

install-connectors:
	$(PYTHON) -m pip install -e ".[dev,all-connectors]"

test:
	PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 $(PYTHON) -m pytest -m "not connector_sdks"

test-connectors:
	AEAI_REQUIRE_CONNECTOR_SDKS=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 $(PYTHON) -m pytest -m connector_sdks

test-all:
	AEAI_REQUIRE_CONNECTOR_SDKS=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 $(PYTHON) -m pytest

lint:
	$(PYTHON) -m ruff check src tests scripts

format:
	$(PYTHON) -m ruff format src tests scripts

smoke:
	$(PYTHON) scripts/smoke_check.py

demo:
	PYTHONPATH=src $(PYTHON) scripts/run_procurement_demo.py

k8s-validate:
	$(PYTHON) scripts/validate_kubernetes_manifests.py deploy/kubernetes
	$(PYTHON) scripts/validate_kubernetes_manifests.py deploy/kubernetes/overlays/local
	$(PYTHON) scripts/validate_kubernetes_manifests.py deploy/kubernetes/overlays/staging
	$(PYTHON) scripts/validate_kubernetes_manifests.py deploy/kubernetes/overlays/production

cloud-validate:
	$(PYTHON) scripts/validate_cloud_deployment.py --target aws

production-validate:
	PYTHONPATH=. $(PYTHON) scripts/validate_production_readiness.py

release-package:
	$(PYTHON) scripts/build_release_package.py

db-upgrade:
	PYTHONPATH=src $(PYTHON) scripts/manage_database.py upgrade

db-validate:
	PYTHONPATH=src $(PYTHON) scripts/manage_database.py validate

dev:
	$(PYTHON) scripts/launch_ai_os.py

.PHONY: dev-api-only
dev-api-only:
	PYTHONPATH=src $(PYTHON) -m uvicorn aeai_os.api.app:create_app --factory --reload --reload-dir src --host 0.0.0.0 --port 8000

up:
	docker compose up --build

down:
	docker compose down --remove-orphans
