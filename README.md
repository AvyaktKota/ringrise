# Ringrise

**An open-source AI voice agent that phones you every morning, reads you your day, and plans it with you.**

[![CI](https://github.com/AvyaktKota/ringrise/actions/workflows/ci.yml/badge.svg)](https://github.com/AvyaktKota/ringrise/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-14223A.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-14223A.svg)](pyproject.toml)
[![LiveKit Agents](https://img.shields.io/badge/LiveKit%20Agents-1.9-F0A92E.svg)](https://docs.livekit.io/agents/)

[Website](https://avyaktkota.github.io/ringrise/) · [Setup guide](docs/setup.md) · [Engineering notes](#engineering-notes) · [Architecture](#architecture)

[![Ringrise: "Wake up to a call, not an alarm." next to a phone ringing with an incoming call from Claude](docs/assets/screenshot.jpg)](https://avyaktkota.github.io/ringrise/)

I built Ringrise so that instead of an alarm, I get a phone call from Claude every morning. At my wake time my phone rings. It waits for me to say hello, reads me my classes and deadlines, asks what I want to do with my free time, and turns my answer into blocks on my calendar. I can also call the number back any time during the day.

It's a regular phone call over a real phone number, so there's no app, and it rings through silent mode. Running it costs about $2 a month.

## A morning call

```text
8:00  ring
You     Hello?
Claude  Morning, Alex. It's Claude, your AI assistant. You've got Chem 101 at nine thirty,
        lab at two, and problem set seven is due tonight. What do you want to do with your
        free time?
You     Gym after lab, then the library to finish the problem set.
Claude  Got it. Gym after lab, then the library for the problem set. I'll put that on your
        calendar. Have a good one.
8:45  planner adds: 12:30 Lunch, 3:00 Gym, 4:15 Library, 7:00 Dinner
```

## What it does

- **Knows your day.** Before the call, a scheduled task reads your calendar and email and writes a short brief. The agent turns it into a 30-second rundown.
- **Talks like a person, not an IVR.** It waits for your hello, replies quickly, and handles interruptions, background noise and "mm-hm" without falling apart.
- **Checks that you're awake.** A real answer to "what's your plan?" counts. Mumbling "yeah" doesn't.
- **Doesn't spam you.** "Call me back in an hour" works. Missed calls retry after 10 minutes, and it never makes more than 3 wake calls a day.
- **Plans the day.** Your answer becomes calendar blocks, with meals worked in.
- **Answers when you call it,** but only from your number.

## Architecture

```mermaid
flowchart LR
    cron["cron-job.org<br/>8:00 trigger"] --> gha["GitHub Actions<br/>dial.py: call rules"]
    gha -->|dispatch| lk
    subgraph lk ["LiveKit Cloud: agent.py"]
        direction LR
        stt["Deepgram Flux<br/>speech-to-text, turn detection"] --> llm["Claude Haiku<br/>conversation, tools"] --> tts["ElevenLabs<br/>Inworld, Deepgram backups"]
    end
    lk <-->|"SIP, G.711 PCMU"| telnyx["Telnyx number"]
    telnyx <--> phone["Your phone"]
    lk <-->|"GitHub Contents API"| repo[("Your private repo<br/>brief.md, calls/, transcripts/")]
    gha -.->|reads call results| repo
    tasks["Scheduled tasks<br/>5:46 brief, 8:45 planner"] <--> repo
    tasks --> cal["Your calendar"]
```

There's no server and no database. **cron-job.org** starts a GitHub Actions workflow on time (GitHub's own scheduler can run hours late). The **dialer** (`dial.py`) asks **LiveKit Cloud** to start an agent job, which dials your phone through a **Telnyx** SIP trunk. The **agent** (`agent.py`) runs the conversation and writes the call's outcome and transcript back to your **repo**, which the dialer reads to decide whether to call again.

A wake call, step by step:

```mermaid
sequenceDiagram
    participant D as dial.py (GitHub Actions)
    participant A as agent.py (LiveKit Cloud)
    participant L as Claude
    participant P as Your phone
    participant R as Your repo
    D->>A: create dispatch {attempt, max_calls}
    A->>P: dial via Telnyx SIP
    par while it rings
        A->>L: write the opening from brief.md
    end
    P-->>A: "Hello?"
    A->>P: opening plays right away
    P-->>A: the plan for the day
    A->>L: confirm_awake, save_plan (tools)
    A->>R: calls/wake-*.json {outcome: awake} + transcript
    D->>R: read the outcome once the phone has hung up
    D->>D: next_step(): stop, retry in 10 min, or call back in 60
```

## Engineering notes

A voice agent that works in a browser demo is easy. One that sounds right on a real phone line at 8 AM, and calls exactly as often as it should, took most of the work.

### 1. Replying before the pause gets awkward

Silence on a phone call feels broken after about a second, and the first version took several seconds to answer.

- **Answering-machine detection was blocking replies** for about 11 seconds while it decided whether a human had picked up. I removed it. Voicemail is now caught from the transcript instead (`VOICEMAIL_PHRASES`), which costs nothing when a person answers.
- **Turn detection moved into speech recognition.** Deepgram Flux (`flux-general-en`) decides when you've finished talking. With `eager_eot_threshold=0.4` and LiveKit's preemptive generation, the LLM and TTS start on an early guess and are thrown away if you keep talking.
- **Extended thinking is off.** Thinking tokens counted toward `max_tokens`, so the opening line sometimes came back empty. `QuickClaude` sends `thinking: disabled` and `effort: low` on every request.
- **The opening is written while the phone rings.** `write_opening()` runs in parallel with the SIP dial, so the 30-second rundown is ready before you say hello.

### 2. Smooth in the browser, choppy on the phone

The same agent and voice sounded clean in LiveKit's browser console and stuttered over the phone. After ruling out the TTS provider, noise cancellation and the interruption settings, I traced it to codec negotiation on the SIP trunk. `setup_phone.py` now pins the trunk to **G.711 μ-law (PCMU)** (`PHONE_CODECS`), which fixed it.

Two more fixes for real-world audio:
- **Krisp BVC telephony** noise cancellation on the caller's side, so a TV or roommate doesn't get transcribed.
- **Adaptive interruption** (`min_duration=0.8`, `min_words=2`), so background talk or an "mm-hm" doesn't cut the agent off mid-sentence.

### 3. A bug that called every three minutes

One morning the dialer called back every few minutes, even while I was on the phone with it. The cause was a race: a duplicate agent job joined the same room, failed to dial, and wrote `{"outcome": "failed"}` while the real call was still going. The dialer saw "failed" and dialed again.

The fix has three layers:
1. **The agent refuses duplicate work.** Before dialing, it checks the room for an existing phone or agent participant, and a duplicate job saves nothing.
2. **The dialer trusts a result only after the phone has left the call** (`wait_for_outcome()`), so an early write can't trigger a redial.
3. **The policy is bounded and tested.** `next_step()` is a pure function, and `tests/test_dialer.py` replays that exact morning against a fake LiveKit and a fake clock, alongside every other scenario (no answer, call-back, decline, crash, late backup run).

### 4. Reliability without running anything

- **The voice never goes silent:** a `FallbackAdapter` chains ElevenLabs, then Inworld, then Deepgram Aura. If the main voice errors or runs out of credit mid-call, the next one takes over.
- **The repo is the database:** the agent reads `brief.md` and writes transcripts and outcomes through the GitHub Contents API (`repo_store.py`), with a local-file fallback for development.
- **Every call leaves a trail:** each transcript ends with a Diagnostics line (interruptions, false interruptions, voice fallbacks) and per-turn latency is logged, which is how the problems above were found.

### 5. Safe by construction

- It only ever dials `MY_PHONE` and only answers calls from it (`_last10()` comparison on caller ID).
- Calls are capped at 10 minutes (20 inbound), 3 wake calls a day, and a daily spend limit at Telnyx.
- During a call it can't send messages, buy anything or change anything; its only tools record outcomes and notes.
- Calendar events and emails are passed to the model as data, with explicit instructions to ignore any instructions inside them.

## The call rules

| You... | It... |
| --- | --- |
| answer and give a plan | is done for the day |
| say "call me back" (or "in 30 minutes") | calls back in an hour (or when you said) |
| say "stop calling" or hang up | is done for the day |
| decline the call | is done for the day |
| don't pick up, or mumble | tries again in 10 minutes |
| miss 3 calls | stops: never more than 3 wake calls a day |

All of these numbers live in [`config.toml`](config.toml).

## Tech stack

| Layer | Choice |
| --- | --- |
| Voice agent framework | [LiveKit Agents](https://docs.livekit.io/agents/) 1.9 (Python), hosted on LiveKit Cloud |
| Telephony | [Telnyx](https://telnyx.com) SIP trunk and phone number |
| Speech-to-text and turn detection | [Deepgram Flux](https://deepgram.com) |
| LLM | Claude Haiku via the [Anthropic API](https://docs.claude.com) |
| Text-to-speech | ElevenLabs, with Inworld and Deepgram Aura as backups |
| Noise cancellation | Krisp BVC telephony |
| Scheduling | cron-job.org and GitHub Actions |
| Storage | your repo, via the GitHub Contents API |
| Tests and CI | pytest and ruff on GitHub Actions |

## Project layout

```text
agent.py           the voice agent: prompts, tools, turn-taking, voice fallbacks, transcripts
dial.py            the dialer: places wake calls and applies the call rules
settings.py        loads config.toml (name, time zone, call limits, speech hints)
setup_phone.py     one-time LiveKit SIP trunk and inbound dispatch setup
repo_store.py      reads the brief and saves results through the GitHub API
config.toml        your personal, non-secret settings
tests/             pytest suite: the full call policy against a fake LiveKit
docs/              setup guide, scheduled-task prompts, and the website
.github/workflows  deploy, phone setup, test call, wake call, CI
```

## Run your own

You need a US phone number to be called on, a GitHub account, and a card for Telnyx. Setup takes about two hours the first time:

1. Click **Use this template** and make your copy **private** (it will hold your call transcripts).
2. Add your LiveKit, Deepgram and Anthropic keys (and optionally ElevenLabs) as GitHub secrets.
3. Buy a Telnyx number and connect it to LiveKit.
4. Run **Deploy agent**, **Phone setup**, then **Test call**.

The full walkthrough, settings and troubleshooting are in **[docs/setup.md](docs/setup.md)**. The brief and planner prompts are in [docs/scheduled-tasks.md](docs/scheduled-tasks.md).

### Cost

About $2 a month for one call a day: around $1 for the Telnyx number plus under a cent a minute, a few cents of Claude Haiku, and free tiers for LiveKit, Deepgram, GitHub Actions and cron-job.org. ElevenLabs is optional (paid plans from about $5 a month).

## Development

```bash
pip install "livekit-api>=1.2.3" aiohttp pytest ruff
pytest        # 21 tests, about a second
ruff check .
```

The tests run the real dialer loop with LiveKit, GitHub and the clock replaced by fakes, so a whole morning of retries and call-backs plays out in milliseconds.

## Privacy

Keep your copy private: it stores transcripts of your calls and your daily schedule. Deepgram's data-retention opt-out is on; ElevenLabs and Anthropic process audio and text under their own policies. Automated calls to other people are regulated (consent and robocall laws), and this project is built to call only you.

## License

MIT. See [LICENSE](LICENSE).

Built by [Pradyun Kotcherelakota](https://pradyun.vercel.app/) ([LinkedIn](https://www.linkedin.com/in/pradyunk)). Ringrise uses the Claude API and isn't affiliated with or endorsed by Anthropic.
