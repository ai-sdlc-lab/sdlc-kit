# @@IF:deploy@@
# Local AWS commands: export AWS_PROFILE=sdlc-lab-admin (aws login). CI injects role credentials.
# @@END:deploy@@
PY ?= $(if $(wildcard .venv/bin/python),$(CURDIR)/.venv/bin/python,python3.14)  # make venv once
RUFF ?= $(if $(wildcard .venv/bin/ruff),$(CURDIR)/.venv/bin/ruff,ruff)  # sessions have no ruff on PATH (lab-admin #49)
# macOS only (the Claude sandbox; CI on Linux is unchanged): pip caches in the temp folder, since the
# sandbox can't write to ~/Library/Caches; trusted CAs from macOS, since the sandbox inherits the
# Read(**/*.pem) deny, which hides pip's own bundle in .venv.
ifeq ($(shell uname),Darwin)
export PIP_CACHE_DIR ?= $(or $(TMPDIR),/tmp)/pip
export PIP_TOOLS_CACHE_DIR ?= $(or $(TMPDIR),/tmp)/pip-tools
export PIP_CERT ?= /etc/ssl/cert.pem
export PIP_USE_DEPRECATED ?= legacy-certs
endif
# @@IF:deploy@@
TF := terraform -chdir=infra
# @@END:deploy@@
BUILD_INFO ?= build/lambda/app/build_info.json

.PHONY: venv lock fmt test test-files ci-test test-api test-process test-web lint build-info
# @@IF:deploy@@
.PHONY: build plan apply destroy
# @@END:deploy@@
# @@IF:run_local@@
.PHONY: run-api
# @@END:run_local@@

venv:
	python3.14 -m venv .venv
	.venv/bin/pip install -q --require-hashes -r api/requirements.txt -r api/requirements-dev.txt
	.venv/bin/pip install -q --require-hashes -r tests/process/requirements.txt

# New or changed Python dependency: edit api/requirements*.in, then this (hashed lockfiles + local venv).
lock:
	cd api && $(PY) -m piptools compile -q --allow-unsafe --generate-hashes --strip-extras \
		--output-file=requirements.txt requirements.in
	cd api && $(PY) -m piptools compile -q --allow-unsafe --generate-hashes --strip-extras \
		--output-file=requirements-dev.txt requirements-dev.in
	$(MAKE) venv

test: test-api test-process test-web

# Tests never talk to AWS: without this, boto3 looks for credentials at the EC2 metadata address, which the sandbox
# blocks, and every test run waits on it (techmerio #115: 90-115 s per run in the sandbox, 11 s outside).
export AWS_EC2_METADATA_DISABLED := true

test-api:
	cd api && $(PY) -m pytest -q

# Only the named test files (the code author runs its own tests; the full suite runs once before the review):
#   make test-files FILES="api/tests/test_a.py tests/process/test_b.py"
test-files:
	$(if $(filter api/%,$(FILES)),cd api && $(PY) -m pytest -q -- $(patsubst api/%,%,$(filter api/%,$(FILES))))
	$(if $(filter tests/%,$(FILES)),$(PY) -I -B -m pytest -q -p no:cacheprovider -- $(filter tests/%,$(FILES)))

# Frontend tests: built-in node:test, no dependency; Node >= 22.18 (type stripping).
test-web:
	npm --prefix web test

# SDLC workflow tests: hook, settings, agents, workflows, scripts. Needs .appsec-baseline/ (scripts/appsec_checkout.py).
test-process:
	$(PY) -I -B -m pytest -q -p no:cacheprovider tests/process

# CI job `tests (workflow + app)`: every suite runs even if one fails; one junit.xml for the named-test check.
# Frontend tests use built-in node:test, no npm ci (no dependency needed).
ci-test:
	python3 -I -m pip install --quiet --require-hashes -r tests/process/requirements.txt
	python3 -I -m pip install --quiet --require-hashes -r api/requirements.txt -r api/requirements-dev.txt
	rc=0; \
	python3 -I -B -m pytest -q -p no:cacheprovider --junitxml=junit-workflow.xml tests/process || rc=1; \
	(cd api && python3 -B -m pytest -q -p no:cacheprovider --junitxml=../junit-app.xml) || rc=1; \
	npm --prefix web test || rc=1; \
	python3 -I -B scripts/junit_merge.py junit.xml junit-workflow.xml junit-app.xml web/junit-web.xml || rc=1; \
	exit $$rc

# Formatting the SDLC workflow runs at the code stage (it doesn't run lint: CI does, tflint isn't local).
fmt:
	cd api && $(RUFF) format . && $(RUFF) check --fix .
# @@IF:deploy@@
	terraform fmt -recursive infra
# @@END:deploy@@

lint:
	cd api && $(RUFF) check . && $(RUFF) format --check .
	cd web && npm run typecheck
# @@IF:deploy@@
	terraform fmt -check -recursive infra
	tflint --chdir=infra

build:
	cd web && npm ci && npm run build
	rm -rf build && mkdir -p build/lambda
	$(PY) -m pip install -q --target build/lambda --platform manylinux2014_aarch64 \
		--implementation cp --python-version 3.14 --only-binary=:all: --require-hashes -r api/requirements.txt
	cp -R api/app build/lambda/app
	$(MAKE) build-info
	cp -R web/dist build/lambda/web
	cd build/lambda && find . -name '__pycache__' -prune -exec rm -rf {} + && zip -qr ../lambda.zip .
# @@END:deploy@@

# The git SHA the Lambda log events carry as `version`. Needs only git.
build-info:
	mkdir -p $(dir $(BUILD_INFO))
	printf '{"sha": "%s"}\n' "$$(git rev-parse HEAD)" > $(BUILD_INFO)

# @@IF:deploy@@
plan:
	$(TF) init -input=false
	$(TF) plan -out=tfplan

apply:
	$(TF) apply tfplan
	rm -f infra/tfplan

destroy:
	$(TF) init -input=false
	$(TF) destroy
# @@END:deploy@@
# @@IF:run_local@@

# Local run: this, then `npm --prefix web run dev` (proxies /api here) → http://localhost:5173
run-api:
	cd api && uvicorn app.main:app --port 8080
# @@END:run_local@@
