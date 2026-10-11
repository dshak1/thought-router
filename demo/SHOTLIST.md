# Thought router demo: shot list

Target: 75 to 90 seconds, no voiceover needed (captions only). Story: a thought on the phone reaches
the computer without a server, gets an opinion back, and can start work on another machine.

## Before recording (5 minutes)

- Use made-up demo thoughts only. Nothing real, nothing from work.
- Phone: open the app from the home screen. Check the token is saved. Never show the Setup section
  or the setup link (the token is in the link).
- Telegram: open a chat that holds only demo messages. Hide the bot token screen.
- Recording the Mac screen: close every other window. Hide the dock and menu bar clock if you like.
- If a terminal appears, use a fresh one with a plain prompt. Do not show the PC's hostname.
- Do a dry run once. Delete the demo thoughts afterwards (inbox repo, `thought-inbox` list).

## Shots

| # | Time | What is on screen | What happens | Caption |
|---|------|-------------------|--------------|---------|
| 1 | 0:00 to 0:06 | Phone, app open, the warning line visible | Hold on the page. Show "Personal thoughts only. No work-confidential content." | A thought, from my phone. |
| 2 | 0:06 to 0:16 | Phone | Type or dictate: "idea: a friend that argues with my ideas and finds me openings". Tap Send. The item shows SAVED ON PHONE, then RECEIVED. | Saved on the phone first. Then it reaches the private inbox. |
| 3 | 0:16 to 0:26 | Phone, airplane mode on | Turn airplane mode on, send a second thought. It stays SAVED ON PHONE. Turn it off. It flips to RECEIVED. | No signal, nothing lost. |
| 4 | 0:26 to 0:38 | Computer terminal | Run `thought-pull` then `thought-inbox -n 2`. Both thoughts listed. Phone flips to PULLED. | The computer pulls. No server, no tunnel, nothing listening. |
| 5 | 0:38 to 0:52 | Telegram | A reply arrives from Jiga on the first thought. Hold on it. | A friend with opinions answers back. |
| 6 | 0:52 to 1:08 | Phone, Scan notes | Film a slow scroll over a notebook page (3 pages max). Upload. Then cut to the transcribed note open in a text editor. | Handwritten notes become text in my knowledge base. |
| 7 | 1:08 to 1:22 | Terminal on the PC, then Mac screen | `handoff send --need screen-studio ...`. Cut to the Mac. Screen Studio opens by itself. | And it can start work on my Mac. |
| 8 | 1:22 to 1:28 | Phone | Back to the page with the three states. | Capture anywhere. Pull when I am ready. |

## Retakes to plan for

- Shot 2: do it three times. The RECEIVED flip takes a couple of seconds, so keep the cursor still.
- Shot 6: film the notebook page flat, well lit, 3 to 4 seconds per page. Scanning thresholds were
  tuned on synthetic pages, so check the transcript before you rely on it.
- Shot 7: the Mac claims a task within about two minutes. Record shot 7 as a screen recording of the
  Mac and speed up the wait, or send the task a few minutes ahead.

## After recording

- Check every frame for a token, a real thought, a work window or the PC hostname before posting.
- If something sensitive shows, re-record that shot. Do not blur and hope.
