test:
	python3 -W ignore -m unittest discover -s tests -p 'test_*.py'
	python3 tests/run_parallel.py plugin/skills/ship-rail test_publish_gate test_install_sign_hook test_global_sign_hook test_sole_author
	python3 -c "import json; [json.load(open(p)) for p in ('plugin/hooks/hooks.json','plugin/.claude-plugin/plugin.json','plugin/.codex-plugin/plugin.json','plugin/.antigravity-plugin/plugin.json')]"

# CI machines run as a generic user (GitHub: runner), which is no owner name
OWNER_USER ?= $(shell [ -n "$$CI" ] && echo no-owner-user-on-ci || id -un)
OWNER_WORKSPACE ?=
OWNER_WORDS ?= $(shell python3 plugin/skills/ship-rail/kit_settings.py get private_words 2>/dev/null)

.PHONY: steps-test
# the shipped engine and skills carry no owner's private words, names or paths
steps-test:
	@python3 plugin/skills/ship-rail/kit_settings.py get private_words >/dev/null || { echo 'steps-test: cannot read the settings file, so the private-word scan cannot run' >&2; exit 1; }
	@$(if $(OWNER_WORDS),words=$$(grep -rInEi '(^|[^a-z])($(OWNER_WORDS))s?([^a-z]|$$)' plugin/ajeg plugin/bin plugin/skills/seven-steps plugin/package.json --exclude-dir=__pycache__); status=$$?; if [ $$status -gt 1 ]; then exit $$status; fi; if [ -n "$$words" ]; then printf '%s\n' "$$words"; exit 1; fi,true)
	@matches=$$(grep -rInE 'House|$(OWNER_USER)$(if $(OWNER_WORKSPACE),|$(OWNER_WORKSPACE))|Solance|~/.claude/scripts/|[Kk]eychain|DECISIONS[.]md|MAP[.]md' plugin/ajeg plugin/bin plugin/skills/seven-steps plugin/package.json --exclude-dir=__pycache__); status=$$?; if [ $$status -gt 1 ]; then exit $$status; fi; matches=$$(printf '%s\n' "$$matches" | grep -vE '^plugin/[^:]+:[12]:(//|#) (build-kit|ajeg) — Copyright \(c\) 2026 House of Solance[.] PolyForm Noncommercial 1[.]0[.]0[.] Required Notice: Copyright \(c\) 2026 House of Solance \(https://github[.]com/SolanceLab\)$$'); status=$$?; if [ $$status -gt 1 ]; then exit $$status; fi; if [ -n "$$matches" ]; then printf '%s\n' "$$matches"; exit 1; fi
