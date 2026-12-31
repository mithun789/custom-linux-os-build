# Translations

Orchard's own windows (Welcome and Control Centre for now) use gettext with the domain `orchard`.

| File | What it is |
|---|---|
| `orchard.pot` | every English text, made from the source by `update.sh` |
| `si.po` | Sinhala |
| `ta.po` | Tamil |

`si.po` and `ta.po` are **drafts**: every entry is marked `#, fuzzy`, and fuzzy entries are not used, so
the windows stay English until a speaker of the language has checked them.

## Check a translation

1. Open `si.po` (or `ta.po`) in any text editor, or in Poedit.
2. For each entry, read the English `msgid` and the translation in `msgstr`. Fix the `msgstr` if needed.
   Keep names such as Orchard Agent, Spotlight and Launchpad, keys such as `Super+S`, and `{}` as they are.
3. When it reads right, delete the `#, fuzzy` line above it. Only those entries are used.
4. Run `python3 orchard-os/packaging/po.py check orchard-os/po/orchard.pot orchard-os/po/si.po`.

To try it on Orchard OS before a release: `python3 orchard-os/packaging/po.py compile si.po orchard.mo`,
copy `orchard.mo` to `/usr/share/locale/si/LC_MESSAGES/`, and run `LANGUAGE=si orchard-welcome`.

## Add a language

Copy `orchard.pot` to `LANG.po` (for example `hi.po`), set `"Language: hi\n"` and
`"Content-Type: text/plain; charset=UTF-8\n"` in its header, and translate. The packages pick up every
`.po` file here.

## After changing texts in the source

Run `orchard-os/po/update.sh` (needs gettext). It remakes `orchard.pot` and adds the new texts to every
`.po` file. `test_packaging.py` fails if `orchard.pot` is out of date.
