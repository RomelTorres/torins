# A website for Torins (GitHub Pages)

The README is the front door for people already on GitHub. The site is for everyone else: someone
who searched "3D model of my house from floor plan" and has never opened a terminal. It shows
what Torins does in ten seconds, gets them the right installer in one click, and teaches the rest
in guides.

Address: `https://romeltorres.github.io/torins/` first; a short domain later if wanted (a CNAME
file, nothing else changes).

## What is on it

**Home** (one long page)

1. Hero: the tagline, a muted autoplaying video of the sample house (orbit, then a walk inside),
   and one big **Download for your system** button. The button reads the visitor's OS and points
   at the right asset of the latest release (GitHub's releases API, fetched in the browser; the
   static links in the page are the fallback when that fails).
2. Three steps: drop in the plans, your agent builds it, walk, light, change. Each with a short
   looping clip.
3. Features, one row each, picture or clip beside a few lines: change it by asking, it asks
   before it guesses, sliders, walk through, photo mode and Blender stills, roofs and stairs,
   history and restore, export, three languages.
4. "Bring your own agent": Claude Code, OpenCode with local models, Codex, Gemini CLI, and any
   MCP app (Claude Desktop, Cursor, VS Code), with logos only where their licences allow it, or
   plain names.
5. Privacy in three lines: everything stays on your computer; what your agent sends to its
   provider; the material downloads.
6. FAQ: Do I need to pay? Which agent is best? Does it work offline with a local model? How
   exact is the model? Can I use it for a building permit (no)? Mac Intel? Is it open source?
7. Footer: GitHub, releases, licence, credits (Poly Haven, ambientCG, SOMA's inspiration).

**Guides** (one page each, screenshots from the sample house only)

- Build a house from architect plans (with dimensions).
- Build from an estate agent's plan without measurements.
- Photos only: check and refine the model against pictures of the house.
- Use a local model: OpenCode + Qwen, what to expect, how long it takes.
- Change things: selecting, Send to assistant, mark-up, measure, sliders, history.
- Photo mode, Blender bakes and stills.
- Use Torins from Claude Desktop, Cursor or VS Code.
- Share a house; export to Blender, PDF drawings.

**Reference** (generated, so it never drifts from the code)

- The agent tools: names, what they do, parameters, from `tool_specs()` (the same text agents
  read).
- The house model: every field of `house.json`, from `packages/schema/generated/house.schema.json`.
- Keyboard shortcuts, from the app's help table.

**Changelog**: the release notes, fetched at build time from the GitHub releases.

## How it is built

- **Astro with Starlight** in `site/`. Starlight gives the guides and reference a sidebar,
  search (Pagefind, offline, no service), dark mode, and translations (`en`, `de`, `es`, the
  languages the app speaks) with no extra work. The home page is a custom Astro page in the
  app's colours and fonts (the tokens from `apps/desktop/src/renderer/src/styles/tokens.css`).
  MIT licensed, static output, no server.
- **Generated pages**: `scripts/site_data.py` writes `site/src/content/docs/reference/tools.md`
  and `house-model.md`. CI runs it and fails when the committed files differ, as it does for the
  TypeScript schema types.
- **Media**: the README's GIFs are 1-6.5 MB each. The site uses MP4/WebM made from the same
  `test/record.mjs` frames (`scripts/make_videos.py`, ffmpeg): a few hundred KB each, sharper,
  with a poster frame. Recording stays one command, so the pictures are redone with each UI
  change.
- **Deploy**: `.github/workflows/pages.yml` builds on pushes to `main` that touch `site/`,
  `docs/media/`, the schema or the tools, and publishes with `actions/upload-pages-artifact` and
  `actions/deploy-pages`. One-time setting: Settings > Pages > Source: GitHub Actions.
- **No tracking.** No analytics, cookies or third-party fonts (fonts are self-hosted). GitHub's
  release download counts show what is used.
- **SEO and sharing**: a title and description per page, an Open Graph picture (the sample house
  at dusk), a sitemap, and alt text on every picture.

## Rules

- Only the sample and showcase houses appear on the site. Nobody's real house, plans or photos.
- Every claim on the site is something the current release does; plans go to the roadmap.
- The site and README say the same thing: the README stays the short version and links to the
  site for the guides.

## Steps

1. **Skeleton and home page.** `site/` with Starlight, the custom home page, the download
   button, deploy workflow. The README gets a "Website" link. About a day.
2. **Media.** Video versions of orbit, walk, photo, agent, ask and adjust; an Open Graph
   image. Half a day.
3. **Guides** in English: the eight above, from the sample house. One to two days.
4. **Reference** generated from the code, with the CI check. Half a day.
5. **German and Spanish**: home page and guides (reference stays English: it is the agents'
   text). A day, then each new guide in three languages.
6. Later: a short domain; a gallery of houses people choose to share (with their consent and a
   way to take them down); a video walkthrough with voice.

## Decisions for you

- **Address**: `romeltorres.github.io/torins` is fine to start. Do you want a domain (e.g.
  `torins.app`)? It costs about 10-20 a year.
- **Astro + Starlight or plain HTML?** Starlight is recommended: search, translations and a
  sidebar come free, and it is still a static site. Plain HTML is enough only for a single page.
- **Your name on the site**: the README links your GitHub account through the repository URL.
  The site can stay anonymous ("Torins contributors") or name you; your choice.
