# Pretendard Std Variable — provenance

The developer console (`GET /console`) renders in this font. Its CSP allows nothing off-host
(`default-src 'none'`), so the gateway serves the file itself from a route under `/console`
rather than linking a CDN.

| Item | Value |
|---|---|
| Upstream | https://github.com/orioncactus/pretendard (`packages/pretendard-std`) |
| Package | npm `pretendard-std` **1.3.9** (`npm pack pretendard-std@1.3.9`, tarball sha256 `42a968fbb196cc2004f858fb924c11f41811d853c1bd29c44c84093b03223d59`) |
| Retrieved | 2026-12-03 |
| File | `dist/web/variable/woff2/PretendardStdVariable.woff2` → `PretendardStdVariable.woff2`, sha256 `64a2b7110454edf0e5f555785273b5817d7e3a0a107a55acf8e4150e09a31557`, 291,680 bytes |
| Licence | SIL Open Font License 1.1, Reserved Font Name "Pretendard Std" — full text in `PretendardStd.LICENSE.txt` (copied unmodified from `dist/LICENSE.txt`, sha256 `3ed95fe0a137e4d22253be16e3aafb3524fb89ed9e9c827a1d749d3691b4511f`) |

## Why the Std cut

`Pretendard Std` covers Latin and the 2,350 Hangul syllables of KS X 1001 in one 292 KB
file; the full `PretendardVariable.woff2` is 2.06 MB. A syllable outside KS X 1001 — possible
only in a label or project name someone typed — falls back to the system font for that glyph
alone. The admin app (`admin-ui/`) is bundled by Vite and uses the full family's dynamic
subset instead; the two surfaces do not share this file.

## Reproduce

```bash
npm pack pretendard-std@1.3.9
sha256sum pretendard-std-1.3.9.tgz
tar -xzf pretendard-std-1.3.9.tgz
cp package/dist/web/variable/woff2/PretendardStdVariable.woff2 .
cp package/dist/LICENSE.txt PretendardStd.LICENSE.txt
sha256sum PretendardStdVariable.woff2 PretendardStd.LICENSE.txt
```

The file is redistributed unmodified. Changing it means a new version row here, new
hashes, and a new route path (`CONSOLE_FONT_PATH` in `page.py` carries the version, so a
browser holding the old file under an immutable cache header cannot keep using it).
