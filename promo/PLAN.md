# Promo video plan

Status: both versions are rendered. Open: your comments, then publishing.

## Goal

A 40-second video for LinkedIn that anyone understands with the sound off. One message: **your AI agents stop being invisible, and stop repeating mistakes.**

## Story

One continuous camera move, with no cuts. Every scene is the real interface in dark mode, with the sample data from the live preview.

| Time | What you see | Text on screen |
| --- | --- | --- |
| 0 to 4 s | A MacBook. An agent has run `rm -rf shared/backups` and reports that all is clean. | Your AI agent just deleted the backups. And nobody saw it. |
| 4 to 10 s | The screen turns into the board and the camera glides into it. | See every agent. Live. |
| 10 to 17 s | "Where should the Apple Pay button go?" A cursor answers. The card moves to In progress, then Done. | One gets stuck? Anyone can answer. |
| 17 to 20 s | Two cards lift off the board. Both agents deleted a whole folder. | The same mistake keeps coming back? |
| 20 to 26 s | The card grows into Grok's fix. A click approves it. | Grok writes the fix. You approve it. |
| 26 to 31 s | Another agent types `rm -rf data/orders`. It is struck out, and the card shows "Prevented". | Next time, it's blocked. |
| 31 to 40 s | Back out of the screen to the MacBook, with the name and one address. | Imploa Factory. Try it. |

## How it should feel

- **No cuts.** Each scene grows out of the one before it. The camera slows down and speeds up but never jumps.
- **Soft edges.** Slow ease-in and ease-out, rounded corners, soft shadows. No motion blur: it made the interface look soft. No flashes, no shakes, no whip pans.
- **Live elements.** Cards that move are rebuilt in code from the real interface, so they stay sharp at any zoom.
- **One thing at a time.** One sentence on screen, at least 2 seconds each, large enough to read on a phone.
- **Sound.** Music that starts quiet and builds, with a few interface sounds. Scenes start on its bars. No voiceover.

## Formats

| Use | Size |
| --- | --- |
| LinkedIn feed | 1080 x 1350 (4:5), 60 fps |
| README and YouTube | 1920 x 1080 (16:9), 60 fps |

The 4:5 version gets its own framing for every scene, not a crop. Finished videos go to GitHub Releases, not into git.

## Tools

| Need | Choice | Why |
| --- | --- | --- |
| Build and edit the film | [huashu-motion](https://github.com/alchaincyf/huashu-motion) 0.6.1, MIT | The film is one HTML file. Click a frame, type a change, and the agent edits that spot. |
| 3D laptop | Three.js, included | The laptop is drawn in code, with no purchased model and no logo. |
| Music | "Showreel Music Promo Advertising Opener" by Monume | A quiet start, a lift at 6 seconds and a big drop at 24 seconds, which match the story. |

Rejected: screen recorders (every change means recording again), AI video generators (they invent interfaces), and Remotion (its licence changes with company size).

## Next

1. Watch both videos with sound and comment.
2. Make the repo public and check the live preview.
3. Attach the videos to a GitHub Release, then post.

## Claims to keep true

- Blocking works for Claude Code only, and only for commands that match a rule. That is why the text says "Next time, it's blocked" over a matching command, and not "never again".
- The data on screen is invented. The LinkedIn post should say "sample data".
