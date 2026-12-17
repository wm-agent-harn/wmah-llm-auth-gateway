# IBM Plex Sans KR — provenance

The developer console (`GET /console`) renders in this font. Its CSP allows nothing off-host
(`default-src 'none'`), so the gateway serves the files itself from routes under `/console`
rather than linking a CDN.

| Item | Value |
|---|---|
| Upstream | https://github.com/IBM/plex, packaged by Fontsource from https://github.com/google/fonts |
| Package | npm `@fontsource/ibm-plex-sans-kr` **5.3.0** (`npm pack @fontsource/ibm-plex-sans-kr@5.3.0`, tarball sha256 `eba19ac984a2b36b4a6d685ae3710d26117e275e3e7e3e0d509acbbd60a079fc`) |
| Retrieved | 2026-12-16 |
| File | `files/ibm-plex-sans-kr-korean-400-normal.woff2`, sha256 `e314e0181981858de181984148755444b0bc032874a1096d107a777ad105de5c`, 517,652 bytes |
| File | `files/ibm-plex-sans-kr-korean-600-normal.woff2`, sha256 `e4a83c9c3f101504f9697239fb62b8d29155f6ea151430b32d5d77b6ad0d98ba`, 557,972 bytes |
| File | `files/ibm-plex-sans-kr-latin-400-normal.woff2`, sha256 `071c7c06a3fe2346fd2f4034c762cd0dc79a5021da100ef14401fc07814b279e`, 15,112 bytes |
| File | `files/ibm-plex-sans-kr-latin-600-normal.woff2`, sha256 `b1d9cc1fdc311431a624220aa1d3be36193a2c5165bc658d8467180d2a051455`, 16,592 bytes |
| Licence | SIL Open Font License 1.1 — full text in `IBMPlexSansKR.LICENSE.txt` (copied unmodified from the package's `LICENSE`, sha256 `ac79862d95040358b197a7326fb0f94cbe1104fbdd3a65c735e29a7cfd3eabcb`) |
| Reserved Font Name | "Plex". The package's licence copy leaves the reservation out; upstream's states it (https://github.com/IBM/plex/blob/master/LICENSE.txt: `Copyright © 2017 IBM Corp. with Reserved Font Name "Plex"`) |

## Why these files, as they are

OFL 1.1 condition 3 keeps a Reserved Font Name off any modified version, and a subset, a merge
or a conversion is one. So the files are the package's own, names included: not cut down to
the glyphs the console uses, and not joined into one file per weight.

The two `korean` files hold all 11,172 Hangul syllables and the compatibility jamo; the two
`latin` files hold ASCII and common punctuation. The `korean` files hold the same Latin glyphs
again, and the `unicode-range` of each `@font-face` in `page.py` decides which file draws
what. A character neither file has — `→`, `「`, `」`, a hanja — falls back to the system font for
that glyph alone.

## Reproduce

```bash
npm pack @fontsource/ibm-plex-sans-kr@5.3.0
sha256sum fontsource-ibm-plex-sans-kr-5.3.0.tgz
tar -xzf fontsource-ibm-plex-sans-kr-5.3.0.tgz
cp package/files/ibm-plex-sans-kr-{korean,latin}-{400,600}-normal.woff2 .
cp package/LICENSE IBMPlexSansKR.LICENSE.txt
sha256sum ibm-plex-sans-kr-*.woff2 IBMPlexSansKR.LICENSE.txt
```

Changing a file means a new version row here, new hashes, and a new route path
(`CONSOLE_FONT_BASE_PATH` in `page.py` carries the version, so a browser holding an old file
under an immutable cache header cannot keep using it).
