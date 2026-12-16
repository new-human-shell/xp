IX ?= $(if $(wildcard ../ix/logos),$(abspath ../ix),$(CURDIR)/build/ix)
IX_URL ?= https://github.com/new-human-shell/ix.git
IX_BRANCH ?= master
XP_SOURCE ?= $(IX)/mnt
ISO ?= $(CURDIR)/build/ix.iso
IMAGE ?= xp-media-builder
DOCKER ?= docker
XP_JOBS ?= 4

# ix replaces mnt during staging. Lock its parent so a second xp invocation
# cannot remove the source while the installer or media builder is reading it.
read_stage = flock --shared "$$(dirname -- "$(XP_SOURCE)")"

ifeq ($(origin XP_SOURCE),file)
stage := prepare
endif

.PHONY: help prepare installer gui tui image iso clean
help:
	@printf '%s\n' 'make iso      Build the graphical and text installer at build/ix.iso' \
	    'make installer  Launch xp on this system (UI=gui or UI=tui to choose)' \
	    'make gui      Open the graphical installer on this system' \
	    'make tui      Open the text installer on this system' \
	    'make prepare  Stage all twelve ix packages using IX=../ix' \
	    'make clean    Remove the ISO and Python caches, keeping ix and the builder'

clean:
	rm -f -- "$(ISO)"
	@for cache in bin/__pycache__ libexec/__pycache__ gui/jobs/*/__pycache__ tests/__pycache__; do \
	    if test -w "$$cache"; then rm -rf -- "$$cache" || exit 1; fi; \
	done
	@rmdir build 2>/dev/null || :

prepare:
	@test -d "$(IX)" || git clone --depth 1 --branch "$(IX_BRANCH)" "$(IX_URL)" "$(IX)"
	flock --exclusive "$(IX)" $(MAKE) -C "$(IX)" conveniences XP="$(CURDIR)"

installer: $(stage)
	@ui=$${UI:-}; \
	    if [ -z "$$ui" ]; then \
	        ui=tui; \
	        if [ -n "$$DISPLAY$$WAYLAND_DISPLAY" ] && command -v zenity >/dev/null; then ui=gui; fi; \
	    fi; \
	    case $$ui in gui|tui) exec $(read_stage) ./bin/xp "$$ui" "$(XP_SOURCE)" ;; \
	        *) echo 'xp: choose UI=gui or UI=tui' >&2; exit 2 ;; esac

gui tui: $(stage)
	$(read_stage) ./bin/xp $@ "$(XP_SOURCE)"

image:
	$(DOCKER) build -f live/Dockerfile -t "$(IMAGE)" live

iso: image $(stage)
	@set -eu; \
	    exec 9<"$$(dirname -- "$(XP_SOURCE)")"; flock --shared 9; \
	    ./libexec/xp-deploy --check-source "$(XP_SOURCE)"; \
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
