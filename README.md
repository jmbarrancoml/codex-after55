# codex-after55

Choose compaction, a single keepalive ping, a local checkpoint or hybrid mode for idle Codex chats on macOS. By default, you get compaction after **55 minutes of inactivity** with at least **100,000 input tokens** in the last model request.

You may wait longer if Desktop holds a writer lock. You may see no compaction at all if you keep a chat open. I chose 55 minutes as a starting point. I haven't verified a cache expiration time or measured savings.

## Requirements

Use Python 3.11 or newer from a permanent installation and sign in to Codex in ChatGPT for macOS. Check these paths before installing.

| Component | Expected path |
| --- | --- |
| Bundled CLI | `/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex` |
| Thread database | `~/.codex/state_5.sqlite` |
| Session logs | `~/.codex/sessions/` |
| Writer locks | `~/.codex/thread-writer-locks/` |

I verified four automatic compactions across three live chats and tested checkpoint retrieval against a historical session. I tested keepalive with a simulated response. OpenAI may change these internal formats. Use the default Codex home.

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

Choose `"compact"` to summarize context, `"checkpoint"` to save a local handoff or `"keepalive"` to request one short response through the experimental `thread/sample` API. Use positive integers for both thresholds. You can change the file between runs without restarting the agent. Remove the file to restore defaults. Invalid options stop the run.

In keepalive mode you pay for a model request under your plan, potentially including the entire uncached context. You have no guarantee of extending cache retention. Check the log for cached and total input token counts when available. If your client lacks sampling support, you get an error and keep your context. You get one attempt per turn across all modes, even if you switch modes.

## Hybrid mode

Set `mode = "hybrid"` to save a local checkpoint before requesting compaction. You get a checkpoint even while Desktop holds the writer lock. You may wait past the idle threshold for compaction. Codex exposes no cache status check here, so you may pay for uncached input.

After successful compaction, you get a historical reference in the same thread through the experimental `thread/inject_items` API. It can appear as a user message. You get the latest recorded AGENTS.md block if the replacement history lacks one, plus the first and latest requests if missing. Review old constraints before acting on them. You may send this text to your provider on the next turn.

Check the log for `restored` or `already present`. If the reference exceeds 64 KiB, the history is unavailable or the API fails, use the local checkpoint below. You keep one snapshot per thread. I verified that a local test endpoint received a reference after a server restart. I simulated the full hybrid sequence in tests.

## Local checkpoints

Set `mode = "checkpoint"` to save the latest eligible handoff per thread in `~/.codex/idle-compaction.sqlite`. You can keep Desktop open. In this mode you read local session records without calling a model or modifying the source chat. Thanks to [hooosberg](https://github.com/openai/codex/issues/40924#issuecomment-7707439912) for the suggestion.

List saved thread IDs and local save times, then replace `THREAD_ID` with an ID from the list.

```sh
python3 ~/.codex/idle_compaction.py --checkpoint
python3 ~/.codex/idle_compaction.py --checkpoint THREAD_ID
```

Review the JSON and paste the relevant parts into a new chat to continue with less history. You keep the original context until you switch chats. Check for secrets or outdated instructions before sharing. You retain the database after uninstalling.

You get the working directory, recorded AGENTS.md instructions, first and latest requests, last answer, patch paths and unfinished steps from the latest explicit plan. Treat paths as leads because you may see failed patches or miss shell edits. Check the last answer for pending tests if the author skipped the plan.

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

In compact, hybrid and keepalive modes, you authorize a local Codex app-server process to resume each eligible thread and request `thread/compact/start` or `thread/sample` under your account. You may send conversation context to your model provider and consume quota. With compaction you may lose details from active context or invalidate cached input. You keep your existing Codex token limits.

Check `~/.codex/idle-compaction.sqlite` for turn IDs and the log for timestamps, thread IDs and outcomes. Treat both files as private.

## Uninstall or upgrade

From the checkout, run

```sh
python3 install.py uninstall
```

You remove the launch agent and `~/.codex/idle_compaction.py`. You keep the log and tracking database. To upgrade, pull the new version after uninstalling and run the install command again.

## License

You may use and redistribute this project under the [MIT license](LICENSE).
