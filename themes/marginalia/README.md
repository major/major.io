# Marginalia

A local Hugo theme for major.io. Warm parchment and graphite, restrained green links, serif prose, system sans navigation, and monospace code. No external font requests or frameworks. The system color scheme works without JavaScript. With JavaScript, the header's Color theme select offers System, Light, and Dark. Manual choices persist; choosing System clears the override.

## Preview and verify

From the repository root, use the Hugo version in `.hugo-version`. If you previously built the site with another theme, use a fresh output directory for comparisons so stale files do not hide missing paths. The smoke check expects the current build in `public/`.

```sh
hugo server --disableFastRender
HUGO_ENVIRONMENT=production HUGO_ENV=production hugo --gc --minify
python3 scripts/check-marginalia.py
```

Review the homepage, pagination, a long technical article, a post containing tables or images, tags, archives, CV, RSS, and old aliases. Test keyboard navigation, browser dark preference, manual switching, persistence after reload, System reset, and disabled JavaScript. At a narrow viewport, verify the header does not change height when switching themes. Compare generated paths and RSS contents against a clean pre-change build. Test the cold-cache homepage with browser Network tools; the smoke test measures local referenced assets, not a full browser waterfall. Image-heavy articles may exceed 100 KB; legacy raw HTML can still request external resources. YouTube shortcodes show a local placeholder that loads the privacy-enhanced player only when activated. The separate watch link works without JavaScript and remains available in full-content RSS and when embeds are blocked.

Marginalia self-hosts regular Latin Source Serif 4 and a regular Latin Iosevka subset (both 400 normal), with `font-display: swap`, CSS-relative URLs, and no preload. The [Source Serif 4 WOFF2](static/fonts/source-serif-4-latin-400-normal.woff2) and [license](static/fonts/source-serif-4-LICENSE.txt) are unchanged files from [`@fontsource/source-serif-4@5.3.1`](https://www.npmjs.com/package/@fontsource/source-serif-4/v/5.3.1). The [Iosevka WOFF2](static/fonts/iosevka-latin-400-normal.woff2) is a subset of Iosevka v22.1.2 from [`@fontsource/iosevka@5.3.0`](https://www.npmjs.com/package/@fontsource/iosevka/v/5.3.0), with its [SIL Open Font License 1.1](static/fonts/iosevka-LICENSE.txt) alongside it.

To regenerate the 15,936-byte Iosevka subset, run this in a scratch directory with `npm` and `pyftsubset` (with WOFF2 support):

```sh
npm pack @fontsource/iosevka@5.3.0
tar -xzf fontsource-iosevka-5.3.0.tgz package/files/iosevka-latin-400-normal.woff2 package/LICENSE
pyftsubset package/files/iosevka-latin-400-normal.woff2 \
  --unicodes='U+0020-00FF,U+2010-2027,U+2030,U+2032-2033,U+20AC,U+2190-2193,U+2212' \
  --flavor=woff2 --no-hinting --output-file=iosevka-latin-400-normal.woff2
```

Copy the output to `static/fonts/` in the theme and `package/LICENSE` to `static/fonts/iosevka-LICENSE.txt`. The smoke check permits only these two stylesheet URLs, counts each font once in the homepage budget of less than 100,000 bytes, and caps combined font bytes at 40,000. Existing unused assets are retained for rollback, not loaded by Marginalia.
