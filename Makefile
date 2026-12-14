IX ?= $(if $(wildcard ../ix/logos),$(abspath ../ix),$(CURDIR)/build/ix)
IX_URL ?= https://github.com/new-human-shell/ix.git
IX_BRANCH ?= master
XP_SOURCE ?= $(IX)/mnt
ISO ?= $(CURDIR)/build/ix.iso
IMAGE ?= xp-media-builder
DOCKER ?= docker
XP_JOBS ?= 4

ifeq ($(origin XP_SOURCE),file)
stage := prepare
endif

.PHONY: help prepare gui tui image iso
help:
	@printf '%s\n' 'make iso      Build the graphical and text installer at build/ix.iso' \
	    'make gui      Open the graphical installer on this system' \
	    'make tui      Open the text installer on this system' \
	    'make prepare  Stage all twelve ix packages using IX=../ix'

prepare:
	@test -d "$(IX)" || git clone --depth 1 --branch "$(IX_BRANCH)" "$(IX_URL)" "$(IX)"
	$(MAKE) -C "$(IX)" conveniences

gui tui: $(stage)
	./bin/xp $@ "$(XP_SOURCE)"

image:
	$(DOCKER) build -f live/Dockerfile -t "$(IMAGE)" live

iso: image $(stage)
	@set -eu; \
	    mkdir -p "$(dir $(ISO))"; \
	    out=$$(mktemp -d "$(dir $(ISO))/.xp.XXXXXX"); \
	    trap 'rmdir "$$out" 2>/dev/null || :' EXIT; \
	    $(DOCKER) run --rm --network none \
	        --mount "type=bind,src=$$(realpath "$(XP_SOURCE)"),dst=/input/ix,readonly" \
	        --mount "type=bind,src=$(CURDIR),dst=/input/xp,readonly" \
	        --mount "type=bind,src=$$(realpath "$$out"),dst=/out" \
	        -e "XP_UID=$$(id -u)" -e "XP_GID=$$(id -g)" -e "XP_JOBS=$(XP_JOBS)" "$(IMAGE)"; \
	    mv -T "$$out/ix.iso" "$(ISO)"; \
	    printf 'Built %s\n' "$(ISO)"
