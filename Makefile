.DEFAULT_GOAL := help

.PHONY: homebrew
homebrew: ## Install Homebrew
	sh ./bin/homebrew.sh

.PHONY: font
font: ## Install Fonts
	sh ./bin/homebrew/font.sh

.PHONY: cli
cli: font ## Install CLI Tools
	sh ./bin/homebrew/cli.sh
	sh ./bin/zsh_plugin.sh

.PHONY: app
app: ## Install Apps
	sh ./bin/homebrew/app.sh
	sh ./bin/vim_plugin.sh

.PHONY: main_machine
main_machine: ## Install Option Apps
	sh ./bin/homebrew/main_machine.sh

.PHONY: link
link: ## Set symlinks for configuration file
	sh ./bin/link.sh

.PHONY: unlink
unlink: ## Remove symlinks for configuration file
	sh ./bin/link.sh unlink

.PHONY: nvim_link
nvim_link: ## Create symlink for Neovim config
	ln -sfn $(PWD)/.config/nvim ~/.config/nvim

.PHONY: nvim_unlink
nvim_unlink: ## Remove Neovim config symlink
	rm -rf ~/.config/nvim

.PHONY: nvim_plugin
nvim_plugin: ## Install Neovim plugins
	nvim --headless "+Lazy! sync" +qa

.PHONY: nvim_test
nvim_test: ## Test Neovim configuration
	nvim --headless "+checkhealth" +qa

.PHONY: claude_code
claude_code: ## Install Claude Code CLI
	sh ./bin/claude_code.sh

.PHONY: mise
mise: ## Install all tools defined in mise config
	mise install
	mise exec -- sh ./bin/languages/golang.sh

.PHONY: mise_langs
mise_langs: ## Install languages
	mise install node pnpm ruby python go golangci-lint rust
	mise exec -- sh ./bin/languages/golang.sh

.PHONY: mise_infra
mise_infra: ## Install infra tools
	mise install aws-cli gcloud aws-sam terraform tflint

.PHONY: mise_develop
mise_develop: ## Install tools for develop machine
	mise install node ruby python aws-cli gcloud

.PHONY: mise_upgrade
mise_upgrade: ## Upgrade mise tools to latest
	mise upgrade

.PHONY: mac
mac: ## Apply Macbook Setting
	sh ./bin/mac.sh

.PHONY: omarchy
omarchy: ## Setup for Linux (omarchy / Arch) machine
	sh ./bin/omarchy.sh
	sh ./bin/zsh_plugin.sh
	$(MAKE) link
	$(MAKE) omarchy_superwhisper_remove
	$(MAKE) omarchy_hex
	$(MAKE) omarchy_rex

.PHONY: omarchy_superwhisper_remove
omarchy_superwhisper_remove: ## Remove Superwhisper (package, panel, config, models)
	sh ./bin/omarchy/superwhisper_remove.sh

.PHONY: omarchy_plugins
omarchy_plugins: ## Install/enable Omarchy shell plugins
	sh ./bin/omarchy/plugins.sh

.PHONY: omarchy_hex
omarchy_hex: ## Install Hex voice dictation and select it as the dictation backend
	sh ./bin/omarchy/hex.sh

.PHONY: herdr_slack_notify
herdr_slack_notify: ## Install and start Herdr -> Slack notifier (systemd user service)
	systemctl --user daemon-reload
	systemctl --user enable herdr-slack-notify.service
	systemctl --user restart herdr-slack-notify.service

.PHONY: herdr_slack_notify_uninstall
herdr_slack_notify_uninstall: ## Disable Herdr -> Slack notifier (systemd user service)
	systemctl --user disable --now herdr-slack-notify.service || true
	systemctl --user daemon-reload

.PHONY: omarchy_rex
omarchy_rex: ## Install Rex and enable its personal server for remote SSH use
	sh ./bin/omarchy/rex.sh

.PHONY: hex_sync
hex_sync: ## Sync Hex vocabulary and replacements from hex/*.json
	sh ./bin/hex_sync.sh sync

.PHONY: hex_check
hex_check: ## Show diff between hex/*.json and the running Hex
	sh ./bin/hex_sync.sh check

.PHONY: hex_export
hex_export: ## Export Hex vocabulary and replacements to hex/*.json
	sh ./bin/hex_sync.sh export

.PHONY: skills
skills: ## Sync user-scope agent skills from .config/skills/skills.json
	sh ./bin/skills.sh --file ./.config/skills/skills.json

.PHONY: skills_check
skills_check: ## Show drift of user-scope agent skills
	sh ./bin/skills.sh --check --file ./.config/skills/skills.json

.PHONY: agent_hooks
agent_hooks: ## Install AI agent hooks (notification sound / Codex guards)
	sh ./bin/agent_hooks.sh

.PHONY: agent_hooks_uninstall
agent_hooks_uninstall: ## Uninstall AI agent hooks
	sh ./bin/agent_hooks.sh uninstall

.PHONY: setup_develop
setup_develop: homebrew cli app link mise_develop mac ## *setup develop machine

.PHONY: setup
setup: homebrew cli app main_machine link mise mac ## *setup main machine

help: ## HELP
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-16s\033[0m %s\n", $$1, $$2}'
