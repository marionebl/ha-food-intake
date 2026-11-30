# Entry shortcuts. Each one includes core.cherri.
SRC = log-food.cherri shopping-list.cherri inventory.cherri log-weight.cherri \
      food-budget.cherri snack-idea.cherri food-snap.cherri talk-to-claude.cherri

# Compile and sign. Signing needs macOS.
all:
	@for f in $(SRC); do cherri $$f || exit 1; done

# Compile only, no signing. Works on any OS.
check:
	@for f in $(SRC); do cherri $$f --skip-sign || exit 1; done

clean:
	rm -f *.shortcut *.plist *_processed.cherri

.PHONY: all check clean
