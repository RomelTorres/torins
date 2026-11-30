# Logo

`torins.png` is the master: the mark (a house with a speech bubble) and the word "Torins".
Everything else here and the app's icons are made from it:

    uv run --project packages/core python logo/make_assets.py

| File | Use |
|---|---|
| `torins-lockup.png` | mark and word, transparent (README, docs) |
| `torins-mark.png` | the mark alone, transparent, 1024 px |
| `apps/desktop/resources/icon.png` | app icon: the mark on a white rounded square |
| `apps/desktop/src/renderer/src/assets/mark.png` | the mark in the title bar and on Home (on a light tile in the dark theme) |

A vector version (SVG) of the mark would make sharper small icons and the packaged icon sets
(`.ico`, `.icns`) of M8; until then they come from the PNG.
