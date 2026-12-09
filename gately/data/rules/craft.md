# The quality bar (every project, whatever its look)

This is craft, not style. Each project has its own look (see its identity); these hold for all of them.

## Hierarchy and legibility
- One obvious next step per screen, in a stable place. Secondary actions are fewer and quieter.
- Clear hierarchy from size, weight and space. Text contrast at least 4.5:1; nothing under 12 px on screen.
- No monospace font where people read, unless the taste settings or this project's look allow it (gately's design
  check follows the taste settings, and the look's Type section can allow it).
- Side-by-side cards, tiles and options are the same width and height whatever their text. Check on a screenshot.
- Uncluttered: nothing that needs a sentence to explain itself. Prefer showing to telling.
- Changing one control must not move the rest of the layout.
- Works at phone width (375 px) without sideways scrolling; touch targets at least 44 px.

## No AI tells
- No default-looking UI: the stock purple-to-blue gradient, glassy blur panels, glowing edges, gradient text,
  emoji used as icons, generic hero with three feature cards, everything in one safe blue.
- No filler copy, no fake stats, no lorem ipsum, no placeholder avatars.
- Make one specific move a person would remember, rather than a look that reads as AI-made (the Taste section
  below lists what the owner counts as that).
- Fonts are bundled (`@font-face` with files in the project) or deliberate system choices; never a named web font
  the visitor will not have.

## States and behaviour
- Every interactive element has hover, visible keyboard focus and pressed states, and a disabled state if it can
  be disabled.
- Think through every state and transition: empty, loading, error, long text, the end of a process, the app in the
  background, after sleep, reset from every state, and how the user is told something happened.
- Motion has a purpose, runs evenly, and respects reduced-motion settings.

## Copy
- Plain, concrete words. The Taste section below says which marks, words and lines the owner wants avoided.
- Kind: no guilt, no fake urgency.

## Process
- Look at the result on screenshots at desktop and phone width before calling it done.
- For a big visual change, show before and after side by side.
