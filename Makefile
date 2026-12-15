.PHONY: lint test run-dev run-lan build-image

lint:
	ruff check backend/src backend/tests

test:
	cd backend && pytest

run-dev:
	cd backend && uvicorn frogger_backend.app:app --host 127.0.0.1 --port 8420 --reload --reload-dir ../backend/src --reload-dir ../ui/stitch_export

run-lan:
	cd backend && FROGGER_ALLOW_LAN=1 uvicorn frogger_backend.app:app --host 0.0.0.0 --port 8420

build-image:
	sudo ./os/image-builder/build-nvme-image.sh $(BASE_IMG) build/frogger-1-nvme.img 32
