# Welcome-screen comic assets (G11)

Drop Alyssa-themed comic images **into this folder**. The G11 welcome/splash page
(`/welcome`) **auto-discovers every image here at runtime** and plays them as a
**randomized, looping carousel** — so you can add or remove comics anytime with
**no code change**. Just drop files in.

## What to put here
- **Formats:** `.png`, `.jpg`, `.jpeg`, `.webp` (any of these).
- **Filenames:** anything — order is randomized each visit. (Optional: if you ever
  want a *fixed* order instead of random, we can switch to sorting by a numeric
  prefix like `01-...`, `02-...`; not needed for random play.)
- **Aspect ratios:** mixed is fine. The page fits each image whole (never crops) —
  wide 4-panel strips (~16:9) and tall single panels (~9:16) both work, on desktop
  and mobile.
- **Size:** full-resolution illustrations are fine; the page loads them efficiently
  and never blocks the "Enter Nest" button.

## Behavior (how the page uses these)
- Randomized order each visit, gentle auto-advance + manual prev/next; respects
  `prefers-reduced-motion` (no forced motion for users who disable it).
- **Empty folder = graceful fallback:** if there are no images here, the welcome
  page shows a simple branded greeting — never a broken image.

## Notes
- These are personal, Alyssa-focused delight assets — kept local, not redistributed
  (consistent with the project's honesty/privacy posture).
- English-only for any text committed here (I8); the images themselves are yours.
