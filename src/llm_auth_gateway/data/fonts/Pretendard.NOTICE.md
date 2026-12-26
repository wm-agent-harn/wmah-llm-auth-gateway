# Pretendard — provenance

The developer console (`GET /console`) renders in this font, the admin app's. Its CSP allows
nothing off-host (`default-src 'none'`), so the gateway serves the files itself from routes
under `/console` rather than linking a CDN.

| Item | Value |
|---|---|
| Upstream | https://github.com/orioncactus/pretendard (`packages/pretendard`) |
| Package | npm `pretendard` **1.3.9** (`npm pack pretendard@1.3.9`, tarball sha256 `0ffc240cee83be02520fb4ac1b2a0a51052b9d13506ade0ba90c591dbbb3bd53`) |
| Retrieved | 2026-12-26 |
| File | `dist/web/static/woff2-subset/Pretendard-Regular.subset.woff2`, sha256 `01dd73155fdfab7ce9b25224523e85a96927e21aef97f21957d41f1bfa7e3878`, 267,096 bytes |
| File | `dist/web/static/woff2-subset/Pretendard-SemiBold.subset.woff2`, sha256 `4247dc5e260b92640c2cbd0e75091154647b71e1d5884116655e2903468c54cc`, 268,752 bytes |
| Licence | SIL Open Font License 1.1 — full text in `Pretendard.LICENSE.txt` (copied unmodified from the package's `dist/LICENSE.txt`, sha256 `b04538c9abec39a3db75108cf0af0fd9c77032fe8aa2cf38345b4d250e98e38e`) |
| Reserved Font Name | "Pretendard" |

## Why these files, as they are

OFL 1.1 condition 3 keeps a Reserved Font Name off any modified version, and a subset made here
would be one. So the files are the package's own, names included; the subset is upstream's.

Each file holds ASCII, Latin-1 but for `µ`, the no-break space and the soft hyphen, common
punctuation and symbols (`→`, `「`, `」` among them) and 2,780 Hangul syllables: the 2,350 of
KS X 1001 and 430 more. The full files hold all 11,172 at
766 kB and 786 kB. What the subset leaves out can only come from a label or a project name
someone typed, and that glyph alone falls back to the system font, as a hanja does.

Not `pretendard-std`, whose variable file the console shipped before: it holds no Hangul at
all, so every Korean word on the page was drawn in the system font.
`admin-ui/console-e2e/font.spec.ts` asks the browser which font drew the Korean.

## Reproduce

```bash
npm pack pretendard@1.3.9
sha256sum pretendard-1.3.9.tgz
tar -xzf pretendard-1.3.9.tgz
cp package/dist/web/static/woff2-subset/Pretendard-{Regular,SemiBold}.subset.woff2 .
cp package/dist/LICENSE.txt Pretendard.LICENSE.txt
sha256sum Pretendard-*.subset.woff2 Pretendard.LICENSE.txt
```

Changing a file means a new version row here, new hashes, and a new route path
(`CONSOLE_FONT_BASE_PATH` in `page.py` carries the version, so a browser holding an old file
under an immutable cache header cannot keep using it).
