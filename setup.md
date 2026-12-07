# Setup guide

This walks through running your own Ringrise. Plan on about two hours the first time. You need a US phone number to be
called on, a GitHub account, and a card for Telnyx.

## 1. Make your own private copy

Click **Use this template** at the top of the [repo](https://github.com/AvyaktKota/ringrise) (or fork it) and make the new repo **private**.
Your copy will hold transcripts of your calls and your daily schedule.

Edit `config.toml`: your name, time zone, and the words you'll say on calls
(names of places, classes, your workplace).

## 2. Accounts and keys

Put every key in your copy's **Settings > Secrets and variables > Actions >
New repository secret**. Never in code, chat or a doc.

| Account | What to do | Secrets |
| --- | --- | --- |
| [LiveKit Cloud](https://cloud.livekit.io) | Create a project. Settings > API keys > create a key. Note the **SIP URI** on the Settings page too. | `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` |
| [Deepgram](https://console.deepgram.com) | Create an API key. | `DEEPGRAM_API_KEY` |
| [Anthropic Console](https://console.anthropic.com) | Create an API key and set a low monthly spend limit. | `ANTHROPIC_API_KEY` |
| [ElevenLabs](https://elevenlabs.io) (optional) | Create a key restricted to Text to Speech, with a credit limit. | `ELEVEN_API_KEY` |
| GitHub | [New fine-grained token](https://github.com/settings/personal-access-tokens/new): only your copy, **Contents: Read and write**. The agent uses it to read the brief and save transcripts. | `REPO_TOKEN` |
| You | Your phone number, the only number it will ever call or answer. | `MY_PHONE` (like `+15551234567`) |

## 3. Telnyx phone number

1. Sign up at [telnyx.com](https://telnyx.com) and upgrade the account level
   until you can buy numbers and add billing (LiveKit needs a paid-level account).
2. Buy a local US number. Save it as the secret `AGENT_NUMBER`.
3. **Outbound Voice Profile:** destinations US only, and a small daily spend
   limit (a few cents is plenty).
4. **SIP connection** (Real-Time Communications > Voice > SIP Trunking > Add):
   - Type **FQDN**, pointing at your LiveKit SIP URI host (the part after
     `sip:`), port 5060.
   - Outbound authentication: **Credentials**. Pick a username and a long
     password and save them as `TELNYX_SIP_USER` and `TELNYX_SIP_PASSWORD`.
   - Outbound tab: choose your Outbound Voice Profile.
   - Inbound: **Destination number format +E.164** and **Origination number
     format +E.164**. Codecs: G.711U and G.722 on, G.729 off.
5. My Numbers: assign your number to this connection.

## 4. Deploy and wire the phone

In your copy's **Actions** tab, run these workflows in order:

1. **Deploy agent.** The first run creates the agent on LiveKit Cloud and
   commits `livekit.toml`. Re-run it whenever you change `config.toml`, a key
   or a voice setting.
2. **Phone setup (one time).** Creates the LiveKit trunks for calls in both
   directions.
3. **Practice call (browser).** Optional: talk to it in LiveKit's Agent
   Console (cloud.livekit.io > your project > Agents > Console) before using
   the phone.
4. **Test call (phone).** It rings you within a minute or two.

On your phone, save the Telnyx number as a contact (we name it after the assistant, **Claude** by default). On
iPhone, turn on **Emergency Bypass** for it (contact > Edit > Ringtone) so it
rings through silent mode and Sleep focus.

## 5. Ring on time every morning

GitHub's own scheduler can run hours late, so [cron-job.org](https://cron-job.org)
starts the call:

1. Make another fine-grained token: only your copy, **Actions: Read and
   write**. This one goes into cron-job.org, not GitHub secrets.
2. Create a cron job:
   - URL: `https://api.github.com/repos/<you>/<your-copy>/actions/workflows/wake-call.yml/dispatches`
   - Schedule: every day at your wake time, in your time zone
   - Advanced: method **POST**; headers `Authorization: Bearer <token>`,
     `Accept: application/vnd.github+json`, `X-GitHub-Api-Version: 2022-11-28`,
     `Content-Type: application/json`; body `{"ref":"main"}`
   - Save. Don't press "Test run" unless you want a call right now.
3. Optional: edit the backup `cron:` line in `.github/workflows/wake-call.yml`
   (it's in UTC) to about 15 minutes after your wake time. It only calls if
   the main call didn't happen, and never after `backup_latest_hour`.

## 6. The brief and the planner

Set up the two scheduled tasks in [docs/scheduled-tasks.md](scheduled-tasks.md).
Without the brief, the call still works; it just says it doesn't have your
schedule.

## Calling it

Call the Telnyx number from your phone any time. It only picks up for
`MY_PHONE`. Ask about your day, think something through, or ask for a
reminder; requests are written down for the planner, never acted on during
the call.

## Settings

`config.toml` holds your name, time zone, call rules, speech hints, and what the assistant calls itself (`[assistant]`).
Repo **variables** (Settings > Secrets and variables > Actions > Variables)
change the rest; run **Deploy agent** afterwards.

| Variable | Default | What it does |
| --- | --- | --- |
| `CALLS_ENABLED` | `true` | `false` stops all calls (the off switch) |
| `ELEVEN_VOICE` | Brian | ElevenLabs voice ID. **Deploy agent > Run workflow** also takes one. |
| `ELEVEN_MODEL` | `eleven_v4_turbo` | `eleven_flash_v2_5` uses half the credits |
| `TTS_VOICE` | `Grayson` | backup voice (Inworld, via LiveKit's free credits) |
| `INTERRUPTIONS` | `on` | `off` = the agent never stops talking when it hears sound |
| `NOISE_CANCELLATION` | `on` | background-voice filter on your side of the call |
| `CALL_HOURS` | `0-24` | hours it may dial, e.g. `6-23` |
| `PHONE_CODECS` | `PCMU` | audio format offered to Telnyx (run Phone setup after changing) |

## Troubleshooting

These all happened while building it.

| Symptom | Fix |
| --- | --- |
| Choppy, stuttering audio on the phone (smooth in the browser) | Keep `PHONE_CODECS` at `PCMU` and re-run Phone setup. |
| Calling the number says "cannot be completed as dialed"; Telnyx shows `404 No trunk found` | Set both Inbound number formats to **+E.164** in Telnyx. |
| Telnyx `407` in the call log | Normal: it's the password challenge before the call connects. |
| Your ElevenLabs voice never plays | Free plans can't use Voice Library voices through the API. Use a default voice, a Voice Design voice, or a paid plan. The transcript's Diagnostics line says "voice backups used" when it fell back. |
| It keeps mishearing a place or name | Add it to `keyterms` in `config.toml`, and to `hints` with what it got heard as. |
| Background noise cuts the agent off | Keep `NOISE_CANCELLATION` on; the interruption model already ignores short sounds. |
| Long pause before it answers | Check the "replied in" times in the transcript; the agent already turns extended thinking off. |

Every transcript ends up in `transcripts/` with a Diagnostics line
(interruptions, voice fallbacks), and every wake call's result in `calls/`.
