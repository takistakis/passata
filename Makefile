PREFIX = /usr/local

install:
	uv tool install --reinstall .

uninstall:
	uv tool uninstall passata

install-completion:
	install -d $(PREFIX)/share/zsh/site-functions
	install -C -m 644 _passata $(PREFIX)/share/zsh/site-functions/

uninstall-completion:
	rm -f $(PREFIX)/share/zsh/site-functions/_passata

fmt:
	uv run ruff format
	uv run ruff check --fix

test:
	uv run ruff format --check
	uv run ruff check
	uv run coverage run -m pytest
	uv run coverage report
	uv run coverage html
	uv run mypy

update:
	uvx uv-upsync
	uv lock --upgrade
	uv sync

.PHONY: install uninstall install-completion uninstall-completion fmt test update
