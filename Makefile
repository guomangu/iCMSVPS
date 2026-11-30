# Makefile — commandes dev/test unifiées (aucune dépendance supplémentaire).
# Usage : make check   (tout : lint + format + tests + shellcheck + php-lint + shell tests)

SHELL := /bin/bash
SH_SCRIPTS := $(shell find bootstrap scripts control-plane/privileged-helpers templates tests -name '*.sh' -not -path './.git/*' 2>/dev/null)
PHP_FILES := $(shell find fossbilling/extensions -name '*.php' 2>/dev/null)
PY_DIRS := control-plane mcp-server tests

.PHONY: lint format test shellcheck php-lint shell-tests check

lint:
	ruff check $(PY_DIRS)

format:
	ruff format --check $(PY_DIRS)

test:
	python3 -m pytest tests/unit -q

shellcheck:
	@command -v shellcheck >/dev/null 2>&1 || { echo "shellcheck requis (apt install shellcheck)"; exit 1; }
	shellcheck -x -S warning $(SH_SCRIPTS)

php-lint:
	@command -v php >/dev/null 2>&1 || { echo "php-cli requis (apt install php-cli)"; exit 1; }
	@for f in $(PHP_FILES); do php -l "$$f" || exit 1; done

shell-tests:
	bash tests/shell/test_cms_tenant_admin.sh

check: lint format test shellcheck php-lint shell-tests
	@echo "make check : tous les contrôles sont au vert."
