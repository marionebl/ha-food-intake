# Entry shortcuts. Each one includes core.cherri.
SRC = log-food.cherri shopping-list.cherri inventory.cherri log-weight.cherri \
      food-budget.cherri snack-idea.cherri food-snap.cherri talk-to-claude.cherri \
      alias-i-used.cherri alias-i-bought.cherri alias-i-brought.cherri alias-we-need.cherri \
      alias-im-hungry.cherri alias-what-to-eat.cherri alias-what-to-snack.cherri alias-any-snack-ideas.cherri \
      report-late.cherri report-ahead.cherri report-not-going.cherri \
      gute-nacht.cherri alias-bettzeit.cherri sync-workouts.cherri rpc-timeout-test.cherri diag-a.cherri diag-b.cherri diag-c.cherri diag-d.cherri diag-e.cherri diag-c1.cherri diag-c2.cherri diag-c3.cherri diag-c4.cherri diag-v1.cherri

# Compile and sign. Signing needs macOS.
all:
	@for f in $(SRC); do cherri $$f || exit 1; done

# Compile only, no signing. Works on any OS.
check:
	@for f in $(SRC); do cherri $$f --skip-sign || exit 1; done

clean:
	rm -f *.shortcut *.plist *_processed.cherri

.PHONY: all check clean
