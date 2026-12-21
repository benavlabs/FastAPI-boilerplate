---
name: "MIST BLITZ — Engineering Portal"
description: "Minimal dark-mode design system for MIST BLITZ authentication and workspace pages, using a 4-color palette and vanilla CSS."
---

## Palette (4 Colors)

All borders, muted text, and hover states are derived from opacity variants of `--text` and `--accent`.

```css
:root {
  --bg: #0E0E10;      /* Canvas and inputs */
  --surface: #1B1B1D; /* Cards and sidebar */
  --text: #F2F2F2;    /* Primary text (opacity used for muted/borders) */
  --accent: #E10600;  /* MIST BLITZ racing red */
}
```

## Typography

- **Display / Wordmark:** `Viga` (fallback: `sans-serif`)
- **UI & Forms:** `Instrument Sans` (fallback: `system-ui, sans-serif`)
- **Labels / Codes:** `Red Hat Mono` (fallback: `monospace`)

## Layout

- **Auth pages (`login.html`, `signup.html`, `forgot-password.html`):** Centered card fitting inside a single viewport (`100dvh`, no scrolling on standard screens). Max width `380px` (login, forgot-password) / `440px` (signup).
- **Workspace (`workspace.html`):** Full-viewport flex shell (`height: 100dvh`) with a collapsible `230px` sidebar, `48px` top bar, and centered empty canvas.

## Files & Components

CSS variables and shared base styles live in `frontend/static/common.css`; page-specific rules live alongside them:

- `frontend/static/common.css` — palette variables, reset, `.card`, `.field`, `.input`, `.select`, `.btn-primary`, `.btn-icon`, `.text-link`, `.notice`
- `frontend/static/login.css` — password field header & toggle icon rules
- `frontend/static/signup.css` — 2-column form grid and `440px` width
- `frontend/static/forgot-password.css` — recovery hint styling
- `frontend/static/workspace.css` — sidebar, top bar, and empty workspace canvas

## How to Reuse `common.css`

### 1. Load order in every HTML page

Always link `common.css` **first**, then the page-specific stylesheet so it can read the variables and override rules cleanly:

```html
<head>
  <link rel="stylesheet" href="static/common.css">
  <link rel="stylesheet" href="static/your-page.css">
  <script type="module" src="js/your-page.js"></script>
</head>
```

Keep the three Google Fonts `<link>` tags from existing pages so `--font-display`, `--font-body`, and `--font-mono` render properly.

### 2. Always use variables instead of raw values

Do not hardcode colors, font names, or border radii in page-specific CSS files. Use the tokens from `common.css`:

| Variable | Purpose |
| --- | --- |
| `--bg` | Page background, input backgrounds |
| `--surface` | Cards, sidebars, elevated panels |
| `--text` | Primary text |
| `--accent` | Primary buttons, focus borders, brand highlight |
| `--text-muted` | Descriptions, labels, secondary text |
| `--text-subtle` | Placeholders, hints, section labels |
| `--border` | 1px dividers and outlines |
| `--hover` | Subtle hover/active background fill |
| `--font-display` | Wordmark / display headings (`Viga`) |
| `--font-body` | UI & form copy (`Instrument Sans`) |
| `--font-mono` | Roles, tags, codes (`Red Hat Mono`) |
| `--radius-sm` | Inputs, buttons, small boxes (`4px`) |
| `--radius-md` | Cards, panels (`6px`) |

Changing the 4 base colors in `common.css` updates the entire app automatically.

### 3. Reuse built-in component classes

Drop these classes directly into your HTML before writing new CSS:

- **Brand:** `<h1 class="brand">MIST <span>BLITZ</span></h1>` (the `<span>` gets `--accent`)
- **Centered form page:** `<body class="auth-page">` > `<main class="auth-container">` > `<section class="card">`
- **Card sections:** `.card-header` (with `<h2>` and optional `<p>`), `.card-footer`
- **Form fields:** `.auth-form` wrapping `<label class="field">` with `<span class="field-label">` and `.input` or `.select`
- **Buttons & links:** `.btn-primary`, `.btn-icon`, `.text-link`
- **Status / error banner:** `<p id="form-status" class="notice" role="status" hidden></p>` (add `.error` for accent border; works with `showStatus()` from `js/common.js`)
- **Visibility:** add/remove the HTML `hidden` attribute (handled globally by `[hidden] { display: none !important; }`)

### 4. Minimal new-page CSS pattern

Only write CSS unique to that page in `static/<page>.css` (for example, overriding `.auth-container` width or adding a page grid):

```css
/* Styles specific to your-page.html */

.auth-container {
  max-width: 480px;
}

.summary-box {
  padding: 12px;
  background-color: var(--bg);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  color: var(--text-muted);
}
```

**Rule of thumb:** if you copy a CSS rule into a second page's stylesheet, move it into `common.css` instead.

## API Integration

Forms do not use native HTML `action` submissions. Shared JS helpers (`showStatus`, `bindPasswordToggles`) are exported from `frontend/js/common.js` and imported via ES modules by each page script (`login.js`, `signup.js`, `forgot-password.js`, `workspace.js`). Because ES modules are used, serve `frontend/` over HTTP rather than opening files directly via `file://`.
