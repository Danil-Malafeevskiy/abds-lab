.DEFAULT_GOAL := run

COMPOSE = docker compose --env-file .env.local
CLI = $(COMPOSE) exec -T app python -m app.cli

.PHONY: prepare run rund services stop clean schema kafka-schema gen load setup teardown streamer-start streamer-stop test

# Bind mounts must be writable by the non-root users of the official images.
prepare:
	ln -sfn .env.local .env
	mkdir -p data/lab2
	@. ./.env.local && docker run --rm --entrypoint sh -v "$(CURDIR)/volume/lab2:/data" "$$CH_SERVER_IMAGE" -ec '\
		mkdir -p /data/kafka /data/prometheus /data/grafana && \
		chown 1000:1000 /data/kafka && chown 65534:65534 /data/prometheus && chown 472:0 /data/grafana'

run: prepare
	$(COMPOSE) up -d --build --wait --wait-timeout 240

rund: prepare
	$(COMPOSE) up --build

services:
	$(COMPOSE) --profile stream ps -a

stop:
	$(COMPOSE) --profile stream down

clean: teardown
	$(MAKE) stop

schema:
	$(CLI) schema

kafka-schema:
	$(CLI) kafka-schema

gen:
	python3 -m app.cli gen

load:
	$(CLI) load

setup:
	$(MAKE) schema
	$(MAKE) kafka-schema
	$(MAKE) gen
	$(MAKE) load

streamer-start:
	$(COMPOSE) up -d --no-deps streamer

streamer-stop:
	$(COMPOSE) stop streamer
	$(CLI) drain

test:
	python3 -m unittest discover -s tests -v

teardown:
	$(COMPOSE) stop streamer
	$(CLI) teardown
	$(COMPOSE) exec -T energosbyt_keeper1 sh -s < scripts/cleanup-keeper.sh
