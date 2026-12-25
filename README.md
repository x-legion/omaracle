# Omaracle

Hold a key and talk. An ASCII orb on the edge of your [Omarchy](https://omarchy.org) desktop listens, gets it done with
your default agent and answers out loud.

![The orb listens, works and answers](preview.gif)

## Install

```sh
omarchy plugin add https://github.com/SimonSchubert/omaracle.git --enable
```

The plugin is this repo, cloned to `~/.config/omarchy/plugins/io.github.simonschubert.omaracle`. `omarchy plugin update`
takes new versions, which run once you restart the shell with `omarchy restart shell`.

Then choose a shortcut: click the new icon in the bar, point at the orb, open "settings", click "choose keys" and press
them. A modifier by itself, such as Right Super, is held to talk and stays a normal modifier. Other keys can be tapped or
held.

It is saved where Omarchy keeps your own keys, `~/.config/hypr/bindings.lua`, so it shows up under Super + K, and you can
just as well write it there yourself, as one of these:

```lua
o.bind_hold("SUPER + Super_R", "Omaracle", "omarchy-shell omaracle hold", nil, "omarchy-shell omaracle release", { ignore_mods = true, non_consuming = true })
o.bind_hold("SUPER + ALT + A", "Omaracle", "omarchy-shell omaracle press", nil, "omarchy-shell omaracle release")
```

The settings refuse keys that already do something and say what. If Superwhisper uses Right Super itself, free it with
`superwhisper shortcuts set hold none`.

### Spoken replies

Optional, and offline once installed:

```sh
~/.config/omarchy/plugins/io.github.simonschubert.omaracle/setup-speech.sh
```

This is a personal fork: it puts Phonon 13.3m (English only, about 90 MB with its voices) and the `ptts` Python package
in `~/.local/share/omaracle`, in a virtual environment of its own, the model from Hugging Face (sign in with
`hf auth login` first; the model is gated on its non-commercial license). Versions, sizes and SHA-256 checksums of all of it are fixed
in [`requirements.txt`](requirements.txt) and the script, which needs no administrator rights and changes nothing else. Run it again when Omaracle
says that replies can't be read aloud anymore, which happens when a system update brings a new Python version.

### What it needs

- Omarchy 4 (tested with 4.6) with a dictation app chosen under Setup › Defaults › Dictation or in Omaracle's settings: Superwhisper, Voxtype or Hex
- A default agent, signed in and chosen with `omarchy default agent` or in Omaracle's settings. See [Agents](#agents)
- `python3`, `pw-record` (PipeWire) and `ffmpeg`, which come with Omarchy, and `uv` for the spoken replies

## Languages

Omaracle follows the language chosen under Setup › Region › Language, in all of Omarchy's languages. In this personal
fork the voice is Phonon, which speaks English only: the on-screen text is translated, but anything read aloud is read
in English, and only an English yes allows something. Answer its questions with yes or no in the
language they are asked in, or with the buttons. Corrections are welcome: the texts are in `i18n`, the yes and no in `words.py`.

## Agents

| Agent | |
|---|---|
| Claude Code, Grok | everything here, tested with the real thing |
| Codex, Pi, OpenCode, Kilo | the same, tested with the real programs but a scripted model. They don't speak up by themselves when something in the background is done; ask them |
| Local model | in Pi, once the model runs. Not tested yet |
| Copilot, Cursor, Kimi, Qwen, Oh My Pi, MiniMax, Devin, Antigravity, Hermes | should work, as they speak the same protocol as Grok (ACP), but not tested yet. They ask by rules of their own, whatever the settings say |
| Amp, Crush, DeepSeek Harness, Freebuff, Muse, OpenClaw, Ori | open in a terminal with what you said, each time as a new conversation |

An agent that isn't installed, or a local model that isn't running, also opens in a terminal, where Omarchy sets it up.
`omarchy agent` asks for no permission there, so with "before every change" Omaracle says so instead of opening it.

## Use

With one of the shortcuts above:

| | |
|---|---|
| Hold Right Super | listens until you let go, then sends. A tap or a shortcut with it does nothing |
| Tap Super + Alt + A | listens, and sends when you stop talking; held, when you let go |
| Click the orb | talk, or send what you said; right-click cancels |
| Drag the orb | it docks to the nearest edge of the screen; dropped on the × it closes and stops what it's doing |
| Scroll on the orb | makes it bigger or smaller |
| Point at the orb | what you asked, the last answer, and buttons |
| Click the bar icon | shows the orb and listens; again hides it, and a task goes on. Right-click only shows or hides it |
| Talk while it works | say "stop", or add something |
| Leave it working | something long goes on in the background, and it tells you when it's done |
| Talk when it asks | say yes or no, or what to do instead. "Allow" is for that one request |

`omarchy-shell omaracle say "<text>"` asks without speaking (like all arguments, other programs can see the text while it runs). It never
answers a question the agent asked, and does nothing while the screen is locked; `cancel`, `fresh` (new conversation), `mute`, `settings` and
`status` work too.

## Settings

Point at the orb and choose "settings": the shortcut, the agent and the dictation app (voice input), whether replies are read aloud, whether they also show as text, the voice and
its speed, the size of the orb, after how many idle seconds the orb hides itself (never by default), whether the agent asks never, only when unsure or before every change, and the folder it starts in. Permission answers can be hands-free, and the microphone can open by itself after a question or stay live while the orb is open; both are off until turned on here, and both stop at once when the screen locks, when muted, or when the orb closes. A new folder
or another agent starts a new conversation.

They are saved in `~/.config/omaracle/settings.json`, the size and place of the orb in
`~/.local/state/omaracle-place.json`. The agent and the dictation app follow Omarchy's
defaults until you choose "custom", which offers the installed ones that Omaracle can use. Omarchy's own defaults stay as they are.

## What it does with your voice and your computer

- It records only while the orb listens, five minutes by the clock at most, and never behind a locked screen.
- The recording is a temporary file only you can read, for the dictation app, deleted as soon as it has the text.
- Locking the screen, "cancel" or a new request deletes it at once, stops the dictation app's work on it and throws its
  text away. Locking also silences replies.
- Voxtype and Hex transcribe on your computer, and stopping them ends them. Superwhisper uses its cloud if that is its mode,
  and keeps these in its history like any dictation. Omaracle asks it to cancel, but what it already sent to its cloud can't
  be called back.
- What you said goes to your agent, as if you had typed it there. It isn't passed in arguments, where other users of the
  computer could read it.
- The agent can run commands and change files. Claude, Grok and Codex decide by themselves what is safe, as with
  `omarchy agent`; what Claude and Grok won't decide they ask you, while Codex has it reviewed by another model. Pi, OpenCode
  and Kilo mostly just do it. "Before every change" in the settings has all of these ask you first. If you change that while
  one of them works, it counts from your next request; with Claude, at once.
- Only a plain yes in the language of the question allows something, not thanks or a yes in another language, only this once, and only what was already asked when you began to talk. What is too long
  to show is refused.
- "Never" in the settings, which asks you to confirm it, allows everything any agent asks from then on, until you change
  it back: also deleting files, and what is too long to show. Questions already open stay open.
- Omaracle itself sends nothing anywhere. Only `setup-speech.sh` downloads something.
- It starts with your first request, not with the shell. Turned off or removed, it ends within seconds, together with the agent.

## Remove

Remove the shortcut in the settings, or take its line out of `~/.config/hypr/bindings.lua`. Then:

```sh
omarchy plugin remove io.github.simonschubert.omaracle
```

That unloads it from the shell, ends the agent it started and deletes the clone. The voice, the settings and the orb's place
stay; delete them too to leave nothing behind:

```sh
rm -rf ~/.local/share/omaracle ~/.config/omaracle ~/.local/state/omaracle-{place,session}.json
```

## How it works

- `voice.py` records with `pw-record`, notices when you stop, and has the dictation app turn it into text.
- `agents.py` talks with the agent in the background: Claude Code's stream-json, Codex's app server, Pi's RPC mode, and ACP
  for the others. `pi-ask.ts` has Pi ask before a change, and the hook in `grok-ask` Grok, also when its own settings or Claude's allow everything. The agent ends after 10 minutes without use, but not while
  something it started still runs.
  If nothing comes from it for a while, Omaracle says so, and ends it only when it doesn't react to "stop" either.
  What you say within the next 12 hours continues the conversation, also after a restart of the shell.
- `speaker.py` reads replies aloud in a process of its own, which ends after 5 minutes of silence. Superwhisper tells the
  language you spoke; with the others replies are read in the system's language.
- `shortcuts.py` changes Omaracle's line in `bindings.lua` and nothing else there. If Hyprland doesn't accept the result, it
  puts the old file back.
- The orb (`OrbArt.js`) is a port of the one in [Omalauncher](https://github.com/SimonSchubert/omalauncher), the Android
  launcher.

## Development

```sh
python3 test/test_voice.py                                # the voice agent, the agents' messages, shortcuts and speech
test/evals/links.py                                       # the installed Codex, Pi, OpenCode and Kilo, with a scripted model
test/evals/run.py                                         # conversations with the real Claude in a sandbox; costs tokens
~/.local/share/omaracle/venv/bin/python test/evals/hearing.py   # whether the end of speech is noticed
```

A change to a QML file or to `voice.py` runs after `omarchy restart shell`.

## License

[MIT](LICENSE). The optional downloads have their own: `ptts` is under its own license, and the Phonon 13.3m model is
CC BY-NC 4.0 (non-commercial) [on its page](https://huggingface.co/gradium/phonon-13.3m-en); the voice embeddings are
Apache 2.0. This fork is for personal, non-commercial use.
