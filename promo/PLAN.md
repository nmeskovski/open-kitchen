# Promo video plan

Status: waiting for approval. Only the laptop test shot in [`film/`](film) exists so far.

## Goal

A 45-second video for LinkedIn that anyone understands with the sound off. One message: **your AI agents stop being invisible, and stop repeating mistakes.**

## Story

One continuous camera move. Every scene is the real interface in dark mode, with the sample data from the live preview.

| Time | What you see | Text on screen |
| --- | --- | --- |
| 0 to 5 s | A laptop opens in the dark. Its screen lights up with the board, and the camera glides into it. | Your AI agents work alone. |
| 5 to 10 s | The board fills the frame. Cards settle into their columns. | Now see them all. |
| 10 to 19 s | Glide to the glowing card: "Where should the Apple Pay button go?" A cursor picks an answer. The card turns green and drifts to Done. | They ask. Anyone answers. |
| 19 to 24 s | Drift to another card. An agent has deleted a whole folder, and its quality ring turns red. | Mistakes happen. |
| 24 to 32 s | Grok's fix unfolds from that card: what went wrong, the new rule, the approve button. A click. | Grok writes the fix. You approve. |
| 32 to 38 s | Another agent tries the same command. A green "Prevented" badge settles on its card. | Blocked next time. |
| 38 to 45 s | Pull back out of the screen to the laptop on the desk. Name, "Open source", and the GitHub address. | Imploa Factory |

## How it should feel

- **No cuts.** Each scene grows out of the one before it. The camera slows down and speeds up but never jumps.
- **Soft edges.** Slow ease-in and ease-out, rounded corners, soft shadows, real motion blur. No flashes, no shakes, no whip pans.
- **Live elements.** Cards that move are rebuilt in code from the real interface, so they stay sharp at any zoom.
- **One thing at a time.** One sentence on screen, at least 2 seconds each, large enough to read on a phone.
- **Sound.** Calm music with a few quiet interface sounds. No voiceover.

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
| Motion blur | FFmpeg | The tool's own blur option hangs on this 3D scene. Rendering four times slower and blending frames works. |
| Music | The tool's library, starting with `calm-tech` | Read its licence again before publishing. |

Rejected: screen recorders (every change means recording again), AI video generators (they invent interfaces), and Remotion (its licence changes with company size).

## Steps

1. Approve this story and the laptop test shot.
2. Capture the six screens and rebuild the moving cards.
3. Build the 16:9 version without sound and review it.
4. Add music and sounds, then your round of frame comments.
5. Reframe for 4:5, render both, and check every second for jumps and unreadable text.
6. Publish the repo and the preview, then post.

## Claims to keep true

- Blocking works for Claude Code only, and only for commands that match a rule. That is why the text says "Blocked next time" and not "never again".
- The data on screen is invented. The LinkedIn post should say "sample data".
