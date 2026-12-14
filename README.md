# codex-after55

Choose between context compaction and a single keepalive ping for idle Codex chats on macOS. By default, you get compaction after **55 minutes of inactivity** with at least **100,000 input tokens** in the last model request.

You may wait longer if Desktop holds a writer lock. You may see no compaction at all if you keep a chat open. I chose 55 minutes as a starting point. I haven't verified a cache expiration time or measured savings.

## Requirements

Use Python 3.11 or newer from a permanent installation and sign in to Codex in ChatGPT for macOS. Check these paths before installing.

| Component | Expected path |
| --- | --- |
| Bundled CLI | `/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex` |
| Thread database | `~/.codex/state_5.sqlite` |
| Session logs | `~/.codex/sessions/` |
| Writer locks | `~/.codex/thread-writer-locks/` |

I tested the app-server handshake on macOS and simulated both actions in tests. I haven't verified either action on a live thread. OpenAI may change these internal formats. Use the default Codex home.

## Install

Run these commands as your login user without sudo.

```sh
git clone https://github.com/jmbarrancoml/codex-after55.git
cd codex-after55
python3 -m unittest -v
python3 install.py
```

## Configuration

Create `~/.codex/after55.toml` with your preferred settings. You can copy [the default configuration](after55.example.toml) or use this example for a ping.

```toml
mode = "keepalive"
idle_minutes = 55
min_tokens = 100000
```

Choose `"compact"` to summarize context or `"keepalive"` to request one short response through the experimental `thread/sample` API. Use positive integers for both thresholds. You can change the file between runs without restarting the agent. Remove the file to restore defaults. Invalid options stop the run.

In keepalive mode you pay for a model request under your plan, potentially including the entire uncached context. You have no guarantee of extending cache retention. Check the log for cached and total input token counts when available. If your client lacks sampling support, you get an error and keep your context. You get one attempt per turn across both modes, even if you switch modes.

Check the current settings and connection without sending a ping or compacting a chat.

```sh
python3 ~/.codex/idle_compaction.py --probe
```

## Status

Inspect the job and its log with

```sh
launchctl print "gui/$(id -u)/com.local.codex-idle-compaction"
tail -n 20 ~/Library/Logs/codex-idle-compaction.log
```

Expect a short run every minute. Between runs you may see `state = not running`. Check `last exit code` for zero. Expect an empty log until an attempt or error.

## Scope and privacy

You opt in to your chosen action across local, unarchived threads with source `vscode`, which may include editor chats. On first setup you include threads updated within the configured idle interval and future updates. You can preview eligible IDs with `python3 idle_compaction.py`. A preview initializes the same local tracking database.

For each eligible chat, you authorize a local Codex app-server process to resume the thread and request `thread/compact/start` or `thread/sample` under your account. You may send conversation context to your model provider and consume quota. With compaction you may lose details from active context or invalidate cached input. You keep your existing Codex token limits.

Check `~/.codex/idle-compaction.sqlite` for turn IDs and the log for timestamps, thread IDs and outcomes. Treat both files as private.

## Uninstall or upgrade

From the checkout, run

```sh
python3 install.py uninstall
```

You remove the launch agent and `~/.codex/idle_compaction.py`. You keep the log and tracking database. To upgrade, pull the new version after uninstalling and run the install command again.

## License

You may use and redistribute this project under the [MIT license](LICENSE).
