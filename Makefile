PREFIX = /usr/local

install:
	install -d $(PREFIX)/bin
	install -C -m 755 passata.py $(PREFIX)/bin/passata
	install -d $(PREFIX)/share/passata
	install -C -m 644 wordlists/*.txt $(PREFIX)/share/passata/
	install -d $(PREFIX)/share/zsh/site-functions
	install -C -m 644 _passata $(PREFIX)/share/zsh/site-functions/

uninstall:
	rm -f $(PREFIX)/bin/passata
	rm -rf $(PREFIX)/share/passata
	rm -f $(PREFIX)/share/zsh/site-functions/_passata

test:
	uv run ruff format *.py tests
	uv run ruff check --fix *.py tests
	uv run coverage run -m pytest
	uv run coverage report
	uv run coverage html
	uv run mypy passata.py tests/ --disallow-untyped-defs

update:
	uvx uv-upsync
	uv lock --upgrade
	uv sync

.PHONY: install uninstall test update
