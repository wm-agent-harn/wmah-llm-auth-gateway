# `common_passwords.txt` — source, licence, and how to reproduce it

## Immediate source

| | |
|---|---|
| Repository | [danielmiessler/SecLists](https://github.com/danielmiessler/SecLists) |
| File | `Passwords/Common-Credentials/100k-most-used-passwords-NCSC.txt` |
| Raw URL | `https://raw.githubusercontent.com/danielmiessler/SecLists/master/Passwords/Common-Credentials/100k-most-used-passwords-NCSC.txt` |
| Retrieved | 2026-08-20 (99,840 lines, ordered most-common first) |
| Licence | MIT — full notice reproduced below |

SecLists is MIT licensed, and the MIT grant explicitly covers copying, modifying and
redistributing the files in that repository provided this notice travels with them. That
grant is the basis on which `common_passwords.txt` is redistributed here.

## Upstream provenance (reported, not independently verified)

The SecLists filename attributes the list to the UK National Cyber Security Centre, which
published a top-100,000 list drawn from Have I Been Pwned in 2019. The original NCSC URL
(`https://www.ncsc.gov.uk/static-assets/documents/PwnedPasswordsTop100k.txt`) now returns
404 and the accompanying blog post redirects to a "Page removed" placeholder, so that
upstream provenance could not be confirmed against a primary source. Nothing in this
repository depends on it: the redistribution right rests on the SecLists MIT grant above.

## Selection rule

`common_passwords.txt` is not the whole 99,840-line source. It is the mechanical selection

    keep line N  if  N <= 3000  or  len(line) >= 12

then NFKC-normalised, casefolded, de-duplicated and sorted. The two arms exist for the two
ways the checker consults the list (see `llm_auth_gateway/passwords.py`):

| Arm | Entries | Consulted by |
|---|---|---|
| `len >= 12` — every policy-matching entry in the top 100,000 | 1,190 | direct match against the candidate |
| `rank <= 3000` — the "top 3000" ASVS 5.0 §6.2.4 names, mostly shorter than the 12-character minimum | 2,970 | match against *reduced* forms of the candidate |
| total after de-duplication | **4,160** | |

The counts above are pinned by `tests/unit/test_common_password_list.py`, so an edit that
silently truncates or re-scopes the file fails the suite.

### Exclusions

Two classes are dropped from the selection above. Both are records the password control gains
nothing from — no candidate this checker will ever see is compared against them usefully —
while bundling them would copy apparent personal data into this repository:

| Class | Rule (applied to the whole line, after normalisation) | Removed |
|---|---|---|
| e-mail address | `^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$` | 5 |
| host or IP paired with a credential | `^(?:\d{1,3}(?:\.\d{1,3}){3}\|[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+):\S+$` | 2 |

Both rules are line-shape rules, so re-running them on a fresh download reproduces the same
selection without a judgement call.

**Bare site names are deliberately kept.** `000webhost.com` and its like match neither rule
and stay in the list: they are password *material* people actually choose, not identifiers of
anyone, so removing them would shrink the control's coverage while protecting no one. This is
a narrower exclusion than "URLs and host-labelled values" would give, and the narrowing is the
point — the test is whether a line identifies a person or exposes a credential, not whether it
contains a dot.

Reproduce with:

```bash
curl -sSL -o ncsc-100k.txt \
  https://raw.githubusercontent.com/danielmiessler/SecLists/master/Passwords/Common-Credentials/100k-most-used-passwords-NCSC.txt
python3 - <<'PY'
import unicodedata, pathlib
raw = pathlib.Path("ncsc-100k.txt").read_text(encoding="utf-8", errors="replace").splitlines()
entries = set()
for rank, line in enumerate(raw, start=1):
    word = line.strip()
    if word and (rank <= 3000 or len(word) >= 12):
        key = unicodedata.normalize("NFKC", word).casefold()
        if key:
            entries.add(key)
pathlib.Path("common_passwords.txt").write_text("\n".join(sorted(entries)) + "\n", encoding="utf-8")
PY
```

The retrieval step is a one-off performed by hand. The gateway itself never fetches this
list, or anything else, over the network — see `tests/security/test_password_check_is_offline.py`.

## MIT License (SecLists)

```
MIT License

Copyright (c) 2018 Daniel Miessler

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
