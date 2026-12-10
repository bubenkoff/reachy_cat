---
name: laser-always-on-in-play
description: During a game the laser stays lit the whole time; game starts when a cat is seen, ends after it's gone long
metadata:
  type: feedback
---

The user decided (2026-12-09) that during play the laser is on the whole time: the game starts as soon as a cat is seen and ends when no cat has been seen for a long time (15 s). Nothing else switches the laser off mid-game: no near-the-cat beam check, no hiding/blinking, no wait for the head to settle or be on aim. Only the beam pointing at the floor stays enforced (head tilted down, so it never goes level into the room; see [[laser-test-safety]]).

**Why:** a blinking or briefly-lit dot doesn't catch a cat's interest; the cat needs time to notice it. The user explicitly rejected the cat-eye protection.

**How to apply:** don't add new mid-game laser switch-off conditions; fix lag or detection problems in other ways (slower dot, better tracking). Check the `play:` journal lines show "laser on".
