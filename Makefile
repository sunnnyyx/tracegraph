PYTHON ?= python3
VENV := .venv
PY := $(VENV)/bin/python

.PHONY: demo
demo: $(VENV)/.runtime-installed
	$(PY) -m app quickstart

$(VENV)/.runtime-installed: requirements.txt
	$(PYTHON) -m venv $(VENV)
	$(PY) -m pip install -r requirements.txt
	touch $@
