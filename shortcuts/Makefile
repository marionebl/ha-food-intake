# Install order: the config and the helpers first, then the core, then the entry shortcuts.
SRC = assistant-config.cherri assistant-say.cherri assistant-listen.cherri \
      health-sync.cherri assistant.cherri log-food.cherri shopping-list.cherri \
      inventory.cherri log-weight.cherri food-budget.cherri food-snap.cherri \
      talk-to-claude.cherri

# Compile and sign. Signing needs macOS.
all:
	@for f in $(SRC); do cherri $$f || exit 1; done

# Compile only, no signing. Works on any OS.
check:
	@for f in $(SRC); do cherri $$f --skip-sign || exit 1; done

clean:
	rm -f *.shortcut *.plist *_processed.cherri

.PHONY: all check clean
