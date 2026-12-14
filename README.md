# codex-after55

Use this experimental macOS LaunchAgent to request context compaction after **55 minutes of inactivity** in Codex chats with at least **100,000 input tokens** in the last model request.

You may wait longer if Desktop holds a writer lock. You may see no compaction at all if you keep a chat open. I chose 55 minutes as a starting point. I haven't verified a cache expiration time or measured savings.

## Requirements

Use Python 3.11 or newer from a permanent installation and sign in to Codex in ChatGPT for macOS. Check these paths before installing.

| Component | Expected path |
| --- | --- |
| Bundled CLI | `/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex` |
| Thread database | `~/.codex/state_5.sqlite` |
| Session logs | `~/.codex/sessions/` |
| Writer locks | `~/.codex/thread-writer-locks/` |

I tested the app-server handshake on macOS and simulated the compaction request in tests. I haven't confirmed a complete automatic compaction on a live thread. OpenAI may change these internal formats. Use the default Codex home.

## Install

Run these commands as your login user without sudo.

```sh
git clone https://github.com/jmbarrancoml/codex-after55.git
cd codex-after55
python3 -m unittest -v
python3 install.py
```

You can delete the checkout after installation or keep it for uninstalling. You can inspect the job and its log with

```sh
launchctl print "gui/$(id -u)/com.local.codex-idle-compaction"
tail -n 20 ~/Library/Logs/codex-idle-compaction.log
```

Expect a short run every minute. Between runs you may see `state = not running`. Check `last exit code` for zero. Expect an empty log until an attempt or error.

## Scope and privacy

You opt in to automatic compaction across local, unarchived threads with source `vscode`, which may include editor chats. On first setup you include threads updated within the previous 55 minutes and future updates. You can preview eligible IDs with `python3 idle_compaction.py`. A preview initializes the same local tracking database.

For each eligible chat, you authorize a local Codex app-server process to resume the thread and request `thread/compact/start` under your account. This may send conversation context to your model provider and consume quota. You may lose details from active context or invalidate cached input. You keep your existing Codex token limits.

You get at most one recorded attempt per completed composer turn, including failed requests after registration. Check `~/.codex/idle-compaction.sqlite` for turn IDs and the log for timestamps, thread IDs and outcomes. Treat both files as private.

## Uninstall or upgrade

From the checkout, run

```sh
python3 install.py uninstall
```

You remove the launch agent and `~/.codex/idle_compaction.py`. You keep the log and tracking database. To upgrade, pull the new version after uninstalling and run the install command again.

## License

You may use and redistribute this project under the [MIT license](LICENSE).
